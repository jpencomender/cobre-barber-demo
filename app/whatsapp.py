"""Adaptador opcional de WhatsApp Cloud API (apagado por defecto: WHATSAPP_ENABLED=false).

- Webhook: verificación de suscripción (hub.verify_token) y de firma X-Hub-Signature-256.
- Mensajes entrantes => mismo motor de conversación que el simulador.
- Salientes: dentro de la ventana de 24 h desde el último mensaje del cliente se puede enviar
  texto libre; fuera de ella solo plantillas aprobadas por Meta. Recordatorios y re-corte
  siempre van como plantilla (utilidad y marketing, respectivamente).

En la demo y en las pruebas nunca se llama a la API real: el transporte HTTP es inyectable.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import urllib.error
import urllib.request
from datetime import timedelta

from .messaging import mask_phone
from .templates import TEMPLATES, render
from .timeutil import parse_iso, to_iso

log = logging.getLogger("cobre.whatsapp")

# Plantillas a registrar en Meta: nombre, categoría y orden de las variables {{1}}, {{2}}…
META_TEMPLATES = {
    "confirmacion_reserva": ("utility", ["nombre", "negocio", "servicio", "fecha", "hora", "enlace"]),
    "recordatorio_24h": ("utility", ["nombre", "fecha", "hora", "servicio"]),
    "recordatorio_2h": ("utility", ["nombre", "negocio", "hora", "direccion"]),
    "cancelacion": ("utility", ["nombre", "fecha", "hora"]),
    "recorte": ("marketing", ["nombre", "dias"]),
}
ALWAYS_TEMPLATE = {"recordatorio_24h", "recordatorio_2h", "recorte"}
WINDOW = timedelta(hours=24)


def verify_signature(raw_body: bytes, header: str, app_secret: str) -> bool:
    if not app_secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(header[len("sha256="):], expected)


def http_transport(settings):
    """Transporte real (solo si WhatsApp está activado y configurado)."""
    url = (f"https://graph.facebook.com/{settings.whatsapp_api_version}/"
           f"{settings.whatsapp_phone_number_id}/messages")

    def send(payload: dict) -> dict:
        req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST", headers={
            "Authorization": f"Bearer {settings.whatsapp_token}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            detalle = exc.read()[:500].decode("utf-8", "replace")
            log.error("Meta rechazó el mensaje (%s): %s", exc.code, detalle)
            raise
    return send


def _param(plantilla: str, key: str, value) -> str:
    """Valor de una variable para Meta. Si en la plantilla la variable va seguida de un punto
    ("a las {{hora}}."), se quita el punto final de "a. m." / "p. m." para no duplicarlo."""
    text = str(value)
    if text.endswith((" a. m.", " p. m.")) and ("{{%s}}." % key) in TEMPLATES[plantilla]:
        return text[:-1]
    return text


class WhatsAppMessenger:
    canal = "whatsapp"

    def __init__(self, conn_factory, clock, settings, transport=None, blocked=None):
        self.conn_factory = conn_factory
        self.clock = clock
        self.settings = settings
        self.transport = transport or http_transport(settings)
        self.blocked = set(blocked or ())  # números inventados: solo bitácora, nunca envío real

    def _send(self, celular: str, payload: dict) -> None:
        if celular in self.blocked:
            log.warning("No se envía WhatsApp real a %s: es un número de ejemplo.", mask_phone(celular))
            return
        self.transport(payload)

    def _in_window(self, celular: str) -> bool:
        row = self.conn_factory().execute(
            "SELECT ultimo_entrante_en FROM chat_sessions WHERE celular = ?", (celular,)).fetchone()
        return bool(row and row["ultimo_entrante_en"]
                    and self.clock.now() - parse_iso(row["ultimo_entrante_en"]) < WINDOW)

    def send_template(self, celular: str, plantilla: str, variables: dict) -> str:
        texto = render(plantilla, **variables)
        if plantilla not in META_TEMPLATES:
            # Avisos internos (p. ej. al barbero) no se envían por la API en esta versión: solo bitácora.
            self._store(celular, plantilla, texto)
            return texto
        if plantilla in ALWAYS_TEMPLATE or not self._in_window(celular):
            _, order = META_TEMPLATES[plantilla]
            payload = {
                "messaging_product": "whatsapp", "to": celular.lstrip("+"), "type": "template",
                "template": {"name": plantilla, "language": {"code": "es"}, "components": [{
                    "type": "body",
                    # Meta arma el texto: "a las {{5}}." con "7:50 p. m." daría doble punto.
                    "parameters": [{"type": "text", "text": _param(plantilla, k, variables[k])} for k in order]}]},
            }
        else:
            payload = self._text_payload(celular, texto)
        self._send(celular, payload)
        self._store(celular, plantilla, texto)
        return texto

    def send_text(self, celular: str, texto: str) -> None:
        self._send(celular, self._text_payload(celular, texto))

    @staticmethod
    def _text_payload(celular: str, texto: str) -> dict:
        return {"messaging_product": "whatsapp", "to": celular.lstrip("+"), "type": "text",
                "text": {"body": texto[:4096], "preview_url": True}}

    def _store(self, destino, plantilla, texto):
        self.conn_factory().execute(
            "INSERT INTO mensajes (direccion, canal, destino, plantilla, texto, creado_en) VALUES ('saliente',?,?,?,?,?)",
            (self.canal, destino, plantilla, texto, to_iso(self.clock.now())))
        log.info("WhatsApp %s a %s", plantilla, mask_phone(destino))


class WhatsAppAdapter:
    def __init__(self, ctx):
        self.ctx = ctx

    def verify_subscription(self, query: dict) -> tuple[int, str]:
        token = self.ctx.settings.whatsapp_verify_token
        if (query.get("hub.mode") == "subscribe" and token
                and hmac.compare_digest(query.get("hub.verify_token", ""), token)):
            return 200, query.get("hub.challenge", "")
        return 403, "forbidden"

    def handle_webhook(self, raw_body: bytes, signature: str) -> int:
        if not verify_signature(raw_body, signature, self.ctx.settings.whatsapp_app_secret):
            log.warning("Webhook con firma inválida rechazado")
            return 403
        try:
            data = json.loads(raw_body)
        except ValueError:
            return 400
        for celular, texto in self.extract_messages(data):
            try:
                replies = self.ctx.chat.handle(celular, texto)
            except Exception:  # un mensaje problemático no debe frenar el webhook
                log.exception("No se pudo procesar el mensaje de %s", mask_phone(celular))
                continue
            for r in replies:  # respuesta inmediata: siempre dentro de la ventana de 24 h
                self.ctx.messenger.send_text(celular, r.as_text())
        return 200  # Meta reintenta si no recibe 200

    @staticmethod
    def extract_messages(data: dict) -> list[tuple[str, str]]:
        out = []
        for entry in data.get("entry", []) if isinstance(data, dict) else []:
            for change in entry.get("changes", []):
                for m in change.get("value", {}).get("messages", []) or []:
                    kind = m.get("type")
                    if kind == "text":
                        texto = m.get("text", {}).get("body", "")
                    elif kind == "button":
                        texto = m.get("button", {}).get("text", "")
                    elif kind == "interactive":
                        inter = m.get("interactive", {})
                        texto = (inter.get("button_reply") or inter.get("list_reply") or {}).get("title", "")
                    else:
                        texto = ""
                    if m.get("from") and texto:
                        out.append(("+" + str(m["from"]).lstrip("+"), texto[:500]))
        return out
