"""Servidor HTTP: API de reservas, panel, simulador de chat y archivos estáticos.

Solo usa la librería estándar (http.server). Incluye: validación de entradas, límite de
solicitudes por IP, CORS restringido, cabeceras de seguridad y registros sin datos sensibles.
"""
from __future__ import annotations

import gzip
import hmac
import json
import logging
import mimetypes
import re
import threading
import time
from collections import defaultdict, deque
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .booking import BookingError
from .config import ROOT
from .messaging import mask_phone
from .timeutil import fmt_hora, to_iso
from .tokens import TokenError, sign, verify

log = logging.getLogger("cobre.http")
WEB = ROOT / "web"
MAX_BODY = 16 * 1024


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class RateLimiter:
    """Ventana deslizante por IP y por grupo de rutas."""

    def __init__(self):
        self._hits: dict[tuple[str, str], deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, ip: str, group: str, limit: int, window: float = 60.0) -> bool:
        now = time.monotonic()
        with self._lock:
            q = self._hits[(ip, group)]
            while q and q[0] <= now - window:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True


LIMITS = {"reservar": 10, "chat": 60, "login": 5, "api": 240}

CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")


class Router:
    def __init__(self):
        self.routes: list[tuple[str, re.Pattern, callable]] = []

    def add(self, method: str, pattern: str, fn):
        self.routes.append((method, re.compile("^" + pattern + "$"), fn))

    def match(self, method: str, path: str):
        allowed = False
        for m, rx, fn in self.routes:
            mt = rx.match(path)
            if mt:
                if m == method:
                    return fn, mt.groupdict()
                allowed = True
        if allowed:
            raise ApiError(405, "metodo_no_permitido", "Método no permitido.")
        return None, None


class App:
    def __init__(self, ctx):
        self.ctx = ctx
        self.booking = ctx.booking
        self.limiter = RateLimiter()
        self.router = Router()
        r = self.router
        r.add("GET", "/api/health", self.api_health)
        r.add("GET", "/api/config", self.api_config)
        r.add("GET", "/api/services", self.api_services)
        r.add("GET", "/api/availability", self.api_availability)
        r.add("GET", "/api/availability/days", self.api_days)
        r.add("POST", "/api/appointments", self.api_create)
        r.add("GET", r"/api/appointments/(?P<token>[A-Za-z0-9_\-.]{10,512})", self.api_get)
        r.add("POST", r"/api/appointments/(?P<token>[A-Za-z0-9_\-.]{10,512})/cancel", self.api_cancel)
        r.add("POST", r"/api/appointments/(?P<token>[A-Za-z0-9_\-.]{10,512})/reschedule", self.api_reschedule)
        r.add("POST", "/api/admin/login", self.admin_login)
        r.add("POST", "/api/admin/logout", self.admin_logout)
        r.add("GET", "/api/admin/me", self.admin_me)
        r.add("GET", "/api/admin/agenda", self.admin_agenda)
        r.add("POST", r"/api/admin/appointments/(?P<id>\d{1,9})/attendance", self.admin_attendance)
        r.add("POST", r"/api/admin/appointments/(?P<id>\d{1,9})/cancel", self.admin_cancel)
        r.add("POST", "/api/admin/blocks", self.admin_block)
        r.add("DELETE", r"/api/admin/blocks/(?P<id>\d{1,9})", self.admin_block_delete)
        r.add("POST", "/api/admin/demo/calendar-event", self.admin_demo_event)
        r.add("POST", "/api/admin/reminders/run", self.admin_reminders_run)
        r.add("GET", "/api/admin/bitacora", self.admin_log)
        r.add("POST", "/api/chat/message", self.chat_message)
        r.add("GET", "/api/chat/outbox", self.chat_outbox)
        r.add("GET", "/api/chat/demo-clients", self.chat_demo_clients)
        r.add("GET", "/webhook/whatsapp", self.wa_verify)
        r.add("POST", "/webhook/whatsapp", self.wa_receive)

    # ------------------------------------------------------------ públicos
    def api_health(self, req):
        """Para el chequeo de salud del hosting: responde si la base de datos contesta."""
        self.ctx.db.conn().execute("SELECT 1").fetchone()
        return 200, {"ok": True}

    def api_config(self, req):
        n = self.ctx.settings.negocio
        return 200, {
            "nombre": n["nombre"], "direccion": n["direccion"], "telefono": n["telefono"],
            "instagram": n["instagram"], "medios_pago": n["medios_pago"], "horario": n["horario"],
            "reglas": {"cancelacion_horas_antes": n["reglas"]["cancelacion_horas_antes"],
                       "anticipacion_min_horas": n["reglas"]["anticipacion_min_horas"],
                       "anticipacion_max_dias": n["reglas"]["anticipacion_max_dias"]},
            "modo_demo": self.ctx.settings.demo_mode,
            "proveedor_calendario": self.ctx.calendar.name,
        }

    def api_services(self, req):
        return 200, {"servicios": self.booking.list_services()}

    def api_availability(self, req):
        q = req.query
        day = q.get("date", "")
        slots = self.booking.availability(q.get("service_id"), day, q.get("barber_id"))
        return 200, {"fecha": day, "horarios": [{"inicio": to_iso(s), "hora": fmt_hora(s)} for s in slots]}

    def api_days(self, req):
        q = req.query
        try:
            days = int(q.get("days", "14"))
        except ValueError:
            raise ApiError(400, "datos_invalidos", "days debe ser un número.") from None
        return 200, {"dias": self.booking.available_days(q.get("service_id"), q.get("from") or None,
                                                         days, q.get("barber_id"))}

    def api_create(self, req):
        req.limit("reservar")
        b = req.json()
        detail = self.booking.create_appointment(
            service_id=b.get("service_id"), inicio=b.get("inicio"), nombre=b.get("nombre"),
            celular=b.get("celular"), email=b.get("email"), consentimiento=b.get("consentimiento"),
            canal="web", barber_id=b.get("barber_id"))
        out = self.booking.public_detail(detail)
        out.update({"token": detail["token"], "enlace_gestion": detail["enlace_gestion"],
                    "negocio": self.ctx.settings.negocio["nombre"],
                    "direccion": self.ctx.settings.negocio["direccion"]})
        return 201, out

    def api_get(self, req, token):
        return 200, self.booking.public_detail(self.booking.get_by_token(token))

    def api_cancel(self, req, token):
        req.limit("reservar")
        return 200, self.booking.public_detail(self.booking.cancel(token))

    def api_reschedule(self, req, token):
        req.limit("reservar")
        detail = self.booking.reschedule(token, req.json().get("inicio"))
        out = self.booking.public_detail(detail)
        out.update({"token": detail["token"], "enlace_gestion": detail["enlace_gestion"]})
        return 200, out

    # ------------------------------------------------------------ panel
    SESSION_COOKIE = "cobre_admin"
    SESSION_HOURS = 12

    def admin_login(self, req):
        req.limit("login")
        b = req.json()
        s = self.ctx.settings
        if not s.admin_enabled:
            raise ApiError(403, "panel_desactivado",
                           "El panel está desactivado: define ADMIN_PASSWORD en el servidor.")
        user_ok = hmac.compare_digest(str(b.get("usuario", "")).encode(), s.admin_user.encode())
        pass_ok = hmac.compare_digest(str(b.get("clave", "")).encode(), s.admin_password.encode())
        if not (user_ok and pass_ok):
            raise ApiError(401, "credenciales_invalidas", "Usuario o clave incorrectos.")
        exp = time.time() + self.SESSION_HOURS * 3600
        token = sign({"u": s.admin_user, "e": int(exp)}, s.secret, "admin")
        req.set_cookie(f"{self.SESSION_COOKIE}={token}; HttpOnly; SameSite=Strict; Path=/; "
                       f"Max-Age={self.SESSION_HOURS * 3600}{'; Secure' if s.secure else ''}")
        return 200, {"ok": True, "usuario": s.admin_user}

    def admin_logout(self, req):
        req.set_cookie(f"{self.SESSION_COOKIE}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"
                       f"{'; Secure' if self.ctx.settings.secure else ''}")
        return 200, {"ok": True}

    def require_admin(self, req):
        token = req.cookies().get(self.SESSION_COOKIE, "")
        try:
            verify(token, self.ctx.settings.secret, "admin", time.time())
        except TokenError:
            raise ApiError(401, "no_autenticado", "Inicia sesión en el panel.") from None

    def admin_me(self, req):
        self.require_admin(req)
        return 200, {"usuario": self.ctx.settings.admin_user, "proveedor_calendario": self.ctx.calendar.name,
                     "modo_demo": self.ctx.settings.demo_mode}

    def admin_agenda(self, req):
        self.require_admin(req)
        day = req.query.get("date") or self.ctx.clock.now().date().isoformat()
        return 200, self.booking.agenda(day, req.query.get("barber_id"))

    def admin_attendance(self, req, id):
        self.require_admin(req)
        d = self.booking.mark_attendance(id, req.json().get("asistio"))
        return 200, {"id": d["id"], "estado": d["estado"]}

    def admin_cancel(self, req, id):
        self.require_admin(req)
        d = self.booking.cancel_by_id(int(id), notify=True, enforce_window=False)
        return 200, {"id": d["id"], "estado": d["estado"]}

    def admin_block(self, req):
        self.require_admin(req)
        b = req.json()
        return 201, self.booking.create_block(b.get("inicio"), b.get("fin"), b.get("motivo", ""), b.get("barber_id"))

    def admin_block_delete(self, req, id):
        self.require_admin(req)
        self.booking.delete_block(id)
        return 200, {"ok": True}

    def admin_demo_event(self, req):
        """Solo en modo demo: simula un evento creado a mano en el calendario (RF-10 / CA-03)."""
        self.require_admin(req)
        if not hasattr(self.ctx.calendar, "add_manual_event"):
            raise ApiError(404, "no_disponible", "Solo disponible con el calendario de demo.")
        from .booking import as_datetime
        b = req.json()
        start, end = as_datetime(b.get("inicio"), "inicio"), as_datetime(b.get("fin"), "fin")
        if end <= start:
            raise ApiError(400, "datos_invalidos", "El evento debe terminar después de empezar.")
        title = str(b.get("titulo") or "Evento manual")[:80]
        eid = self.ctx.calendar.add_manual_event(self.booking.get_barber()["google_calendar_id"], start, end, title)
        return 201, {"id": eid}

    def admin_reminders_run(self, req):
        self.require_admin(req)
        if self.ctx.reminders is None:
            raise ApiError(404, "no_disponible", "Recordatorios no disponibles.")
        return 200, {"enviados": self.ctx.reminders.run()}

    def admin_log(self, req):
        self.require_admin(req)
        conn = self.ctx.db.conn()
        recordatorios = [dict(r) for r in conn.execute(
            "SELECT l.id, l.tipo, l.canal, l.estado, l.enviado_en, l.appointment_id, c.nombre AS cliente "
            "FROM reminders_log l LEFT JOIN clients c ON c.id = l.client_id ORDER BY l.id DESC LIMIT 50")]
        mensajes = [dict(r) for r in conn.execute(
            "SELECT id, canal, destino, plantilla, texto, creado_en FROM mensajes ORDER BY id DESC LIMIT 50")]
        for m in mensajes:
            m["destino"] = mask_phone(m["destino"])
        derivaciones = [dict(r) for r in conn.execute(
            "SELECT id, celular, motivo, creado_en FROM derivaciones ORDER BY id DESC LIMIT 20")]
        for d in derivaciones:
            d["celular"] = mask_phone(d["celular"])
        return 200, {"recordatorios": recordatorios, "mensajes": mensajes, "derivaciones": derivaciones}

    # ------------------------------------------------------------ chat (simulador)
    def require_demo(self):
        if not self.ctx.settings.demo_mode:
            raise ApiError(404, "no_disponible", "El simulador solo está disponible en modo demo.")

    def chat_message(self, req):
        self.require_demo()
        req.limit("chat")
        if self.ctx.chat is None:
            raise ApiError(404, "no_disponible", "Chatbot no disponible.")
        b = req.json()
        texto = b.get("texto")
        if not isinstance(texto, str) or not texto.strip() or len(texto) > 500:
            raise ApiError(400, "datos_invalidos", "Escribe un mensaje (máximo 500 caracteres).")
        replies = self.ctx.chat.handle(b.get("celular"), texto)
        return 200, {"respuestas": [r.to_dict() for r in replies]}

    def chat_outbox(self, req):
        """Mensajes salientes (confirmaciones, recordatorios) para mostrarlos en el simulador."""
        self.require_demo()
        from .booking import normalize_phone
        cel = normalize_phone(req.query.get("celular", ""))
        try:
            since = int(req.query.get("since_id", "0"))
        except ValueError:
            since = 0
        rows = self.ctx.db.conn().execute(
            "SELECT id, plantilla, texto, creado_en FROM mensajes WHERE destino = ? AND id > ? ORDER BY id",
            (cel, since)).fetchall()
        return 200, {"mensajes": [dict(r) for r in rows]}

    def chat_demo_clients(self, req):
        self.require_demo()
        from .core import DEMO_CLIENTS
        return 200, {"clientes": [{"nombre": n, "celular": c} for n, c, _, _ in DEMO_CLIENTS]}

    # ------------------------------------------------------------ WhatsApp (apagado por defecto)
    def wa_verify(self, req):
        if self.ctx.whatsapp is None or not self.ctx.settings.whatsapp_enabled:
            raise ApiError(404, "no_disponible", "No disponible.")
        status, body = self.ctx.whatsapp.verify_subscription(req.query)
        return status, ("text", body)

    def wa_receive(self, req):
        if self.ctx.whatsapp is None or not self.ctx.settings.whatsapp_enabled:
            raise ApiError(404, "no_disponible", "No disponible.")
        status = self.ctx.whatsapp.handle_webhook(req.raw_body(), req.headers.get("X-Hub-Signature-256", ""))
        return status, {"ok": status == 200}


# ---------------------------------------------------------------- páginas

PAGES = {"/": "index.html", "/chat": "chat.html", "/admin": "admin.html",
         "/gestionar": "gestionar.html", "/privacidad": "privacidad.html"}


def render_page(name: str, negocio: dict, settings) -> bytes:
    """Reemplaza {{marcadores}} del HTML con datos de config/negocio.json (escapados)."""
    text = (WEB / name).read_text(encoding="utf-8")
    from . import pages
    values = pages.page_values(negocio, settings)
    return re.sub(r"\{\{\s*([\w.]+)\s*\}\}", lambda m: values.get(m.group(1), m.group(0)), text).encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    server_version = "CobreDemo"
    sys_version = ""
    app: App = None  # se asigna en make_server
    protocol_version = "HTTP/1.1"

    # ---- utilidades de la solicitud
    def setup(self):
        super().setup()
        self._cookies_out: list[str] = []
        self._body: bytes | None = None

    def finish(self):
        try:
            super().finish()
        finally:
            self.app.ctx.db.close_thread()

    @property
    def ip(self) -> str:
        """IP del visitante. Detrás de N proxies de confianza (Render: 1) se toma la entrada que
        agregó el proxy más lejano en el que se confía, contando desde la derecha de
        X-Forwarded-For; las de la izquierda las escribe el cliente y se pueden falsificar."""
        hops = self.app.ctx.settings.proxy_hops
        if hops > 0:
            chain = [p.strip() for p in (self.headers.get("X-Forwarded-For") or "").split(",") if p.strip()]
            if len(chain) >= hops:
                return chain[-hops]
        return self.client_address[0]

    def limit(self, group: str) -> None:
        if not self.app.limiter.allow(self.ip, group, LIMITS[group]):
            raise ApiError(429, "demasiadas_solicitudes", "Demasiadas solicitudes. Espera un momento e intenta de nuevo.")

    def _read_chunked(self) -> bytes:
        data = bytearray()
        while True:
            line = self.rfile.readline(64)
            try:
                size = int(line.split(b";")[0].strip(), 16)
            except ValueError:
                self.close_connection = True
                raise ApiError(400, "datos_invalidos", "Cuerpo de la solicitud inválido.") from None
            if size == 0:
                while self.rfile.readline(1024) not in (b"\r\n", b"\n", b""):
                    pass
                return bytes(data)
            if len(data) + size > MAX_BODY:
                self.close_connection = True
                raise ApiError(413, "demasiado_grande", "La solicitud es demasiado grande.")
            data += self.rfile.read(size)
            self.rfile.readline(4)  # CRLF tras cada bloque

    def raw_body(self) -> bytes:
        if self._body is None and "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            self._body = b""
            self._body = self._read_chunked()
        if self._body is None:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                raise ApiError(400, "datos_invalidos", "Content-Length inválido.") from None
            if length > MAX_BODY or length < 0:
                self._body = b""
                self.close_connection = True
                raise ApiError(413, "demasiado_grande", "La solicitud es demasiado grande.")
            self._body = self.rfile.read(length) if length else b""
        return self._body

    def json(self) -> dict:
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            raise ApiError(415, "tipo_no_soportado", "Envía los datos como JSON.")
        try:
            data = json.loads(self.raw_body() or b"{}")
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "json_invalido", "El JSON no es válido.") from None
        if not isinstance(data, dict):
            raise ApiError(400, "json_invalido", "Se esperaba un objeto JSON.")
        return data

    def cookies(self) -> dict:
        out = {}
        for part in (self.headers.get("Cookie") or "").split(";"):
            if "=" in part:
                k, v = part.strip().split("=", 1)
                out[k] = v
        return out

    def set_cookie(self, value: str) -> None:
        self._cookies_out.append(value)

    # ---- CORS / origen
    def _origin_allowed(self, origin: str) -> bool:
        host = self.headers.get("Host", "")
        same = origin in (f"http://{host}", f"https://{host}")
        return same or origin in self.app.ctx.settings.allowed_origins

    # ---- respuesta
    def _common_headers(self, cache: str = "no-store"):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header("Cache-Control", cache)
        settings = self.app.ctx.settings
        if settings.secure:
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        if settings.noindex:
            self.send_header("X-Robots-Tag", "noindex, nofollow")
        origin = self.headers.get("Origin")
        if origin and origin in self.app.ctx.settings.allowed_origins:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        for c in self._cookies_out:
            self.send_header("Set-Cookie", c)

    def _send(self, status: int, body: bytes, ctype: str, cache: str = "no-store"):
        if len(body) > 1024 and "gzip" in (self.headers.get("Accept-Encoding") or "") \
                and (ctype.startswith("text/") or "json" in ctype or "javascript" in ctype or "svg" in ctype):
            body = gzip.compress(body, 6)
            gz = True
        else:
            gz = False
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if gz:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self._common_headers(cache)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, status: int, data) -> None:
        self._send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def log_message(self, fmt, *args):
        # Sin query string (puede llevar tokens) y con celulares enmascarados.
        msg = fmt % args
        msg = re.sub(r"\?[^ \"]*", "?…", msg)
        msg = re.sub(r"/api/appointments/[^/ \"]+", "/api/appointments/…", msg)
        log.info("%s %s", self.ip, mask_phone(msg))

    # ---- despacho
    def do_GET(self):
        self._dispatch("GET")

    def do_HEAD(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def do_OPTIONS(self):
        origin = self.headers.get("Origin", "")
        self.send_response(204)
        if origin in self.app.ctx.settings.allowed_origins:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Vary", "Origin")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _dispatch(self, method: str):
        # El mismo Handler atiende varias solicitudes de una conexión keep-alive: estado por solicitud.
        self._body = None
        self._cookies_out = []
        parts = urlsplit(self.path)
        path = parts.path
        self.query = {k: v[0] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}
        try:
            if path.startswith("/api/") or path.startswith("/webhook/"):
                self._api(method, path)
            else:
                self._static(path)
        except ApiError as e:
            self._send_json(e.status, {"error": {"code": e.code, "message": e.message}})
        except BookingError as e:
            self._send_json(e.status, {"error": {"code": e.code, "message": e.message}})
        except Exception:  # pragma: no cover
            log.exception("Error no controlado en %s", path)
            self._send_json(500, {"error": {"code": "error_interno", "message": "Ocurrió un error. Intenta de nuevo."}})
        finally:
            self._drain_body()

    def _drain_body(self):
        """Si se respondió sin leer el cuerpo (p. ej. un error temprano), se descarta para que no
        contamine la siguiente solicitud de la misma conexión keep-alive."""
        if self._body is not None:
            return
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            try:
                self.raw_body()
            except ApiError:
                self.close_connection = True
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if 0 < length <= MAX_BODY:
            self._body = self.rfile.read(length)
        elif length != 0:
            self.close_connection = True

    def _api(self, method: str, path: str):
        if method in ("POST", "DELETE") and not path.startswith("/webhook/"):
            origin = self.headers.get("Origin")
            if origin and not self._origin_allowed(origin):
                raise ApiError(403, "origen_no_permitido", "Origen no permitido.")
        self.limit("api")
        fn, params = self.app.router.match(method, path)
        if fn is None:
            raise ApiError(404, "no_encontrado", "Ruta no encontrada.")
        status, data = fn(self, **params)
        if isinstance(data, tuple) and data[0] == "text":
            self._send(status, data[1].encode("utf-8"), "text/plain; charset=utf-8")
        else:
            self._send_json(status, data)

    def _static(self, path: str):
        if path == "/robots.txt" and self.app.ctx.settings.noindex:
            return self._send(200, b"User-agent: *\nDisallow: /\n", "text/plain; charset=utf-8", "no-cache")
        if path in PAGES:
            name = PAGES[path]
            body = render_page(name, self.app.ctx.settings.negocio, self.app.ctx.settings)
            return self._send(200, body, "text/html; charset=utf-8", "no-cache")
        if path.endswith(".html") and path.lstrip("/") in PAGES.values():
            return self._redirect([k for k, v in PAGES.items() if v == path.lstrip("/")][0])
        if not path.startswith("/assets/") and path not in ("/robots.txt", "/favicon.svg"):
            raise ApiError(404, "no_encontrado", "Página no encontrada.")
        target = (WEB / path.lstrip("/")).resolve()
        if WEB.resolve() not in target.parents or not target.is_file():
            raise ApiError(404, "no_encontrado", "Archivo no encontrado.")
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "image/svg+xml"):
            ctype += "; charset=utf-8"
        if target.suffix == ".js":
            ctype = "text/javascript; charset=utf-8"
        self._send(200, target.read_bytes(), ctype, "public, max-age=3600")

    def _redirect(self, location: str):
        self.send_response(301)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()


def make_server(ctx, host: str | None = None, port: int | None = None) -> ThreadingHTTPServer:
    app = App(ctx)
    handler = type("BoundHandler", (Handler,), {"app": app})
    httpd = ThreadingHTTPServer((host or ctx.settings.host, ctx.settings.port if port is None else port), handler)
    httpd.daemon_threads = True
    return httpd
