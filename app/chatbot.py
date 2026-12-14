"""Chatbot de reservas: flujo cerrado (máquina de estados), sin respuestas libres.

- Reconoce números de opción, el texto de la opción y algunas palabras clave.
- "menú" en cualquier momento vuelve al inicio; "persona"/"humano" deriva a una persona.
- Dos mensajes seguidos sin entender => deriva a una persona y avisa al barbero.
- Usa el mismo BookingService que la API web: no duplica reglas de negocio.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import timedelta

from .booking import BookingError, OutsideWindow, SlotUnavailable, normalize_phone, validate_name
from .pages import horario_resumen
from .templates import first_name, render
from .timeutil import fmt_fecha, fmt_hora, parse_iso, to_iso


@dataclass
class Reply:
    texto: str
    opciones: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"texto": self.texto, "opciones": self.opciones}

    def as_text(self) -> str:
        """Versión de texto plano (por ejemplo, para WhatsApp sin botones)."""
        if not self.opciones:
            return self.texto
        return self.texto + "\n" + "\n".join(f"{i}. {o}" for i, o in enumerate(self.opciones, 1))


def norm(text: str) -> str:
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    return " ".join(t.split())


MENU = ["Reservar cita", "Servicios y precios", "Horarios y ubicación", "Cambiar o cancelar", "Hablar con una persona"]
MENU_WORDS = {"menu", "inicio", "volver", "volver al menu", "hola", "buenas", "buenos dias", "buenas tardes",
              "buenas noches", "empezar", "ola", "hi"}
HUMAN_WORDS = ("persona", "humano", "asesor", "agente", "hablar con alguien", "barbero", "atencion al cliente")
YES = {"si", "sí", "ok", "dale", "confirmo", "confirmar", "listo", "claro", "de acuerdo", "va"}
NO = {"no", "nop", "mejor no"}
INTENTS = [  # el orden importa: "cambiar mi cita" es gestión, no una reserva nueva
    ("gestion", ("cambiar", "cancelar", "reprogramar", "mover", "anular")),
    ("reservar", ("reservar", "reserva", "cita", "turno", "agendar", "separar")),
    ("precios", ("precio", "precios", "servicio", "servicios", "cuanto", "costo", "cuesta", "tarifa")),
    ("horarios", ("horario", "horarios", "ubicacion", "direccion", "donde", "abren", "atienden", "llegar", "mapa")),
    ("pagos", ("pago", "pagos", "yape", "plin", "tarjeta", "efectivo")),
]
HOURS_PER_PAGE = 8
SESSION_TTL_HOURS = 24


def pick(t: str, options: list[str]) -> int | None:
    """Índice de la opción elegida: por texto exacto, por número o por coincidencia única."""
    normed = [norm(o) for o in options]
    if t in normed:
        return normed.index(t)
    if t.isdigit() and 1 <= int(t) <= len(options):
        return int(t) - 1
    if len(t) >= 3:
        hits = [i for i, o in enumerate(normed) if t in o]
        if len(hits) == 1:
            return hits[0]
    return None


def intent_of(t: str) -> str | None:
    words = set(t.split())
    for name, keys in INTENTS:
        if any(k in words for k in keys):
            return name
    return None


class ChatEngine:
    def __init__(self, ctx):
        self.ctx = ctx
        self.booking = ctx.booking

    @property
    def negocio(self) -> dict:
        return self.ctx.settings.negocio

    # ------------------------------------------------------------ sesión
    def _load(self, cel: str) -> dict:
        row = self.ctx.db.conn().execute("SELECT * FROM chat_sessions WHERE celular = ?", (cel,)).fetchone()
        now = self.ctx.clock.now()
        if row is None or parse_iso(row["actualizado_en"]) < now - timedelta(hours=SESSION_TTL_HOURS):
            return {"estado": "inicio", "datos": {}, "fallos": 0}
        return {"estado": row["estado"], "datos": json.loads(row["datos"]), "fallos": row["fallos"]}

    def _save(self, cel: str, s: dict, inbound: bool = True) -> None:
        now = to_iso(self.ctx.clock.now())
        self.ctx.db.conn().execute(
            "INSERT INTO chat_sessions (celular, estado, datos, fallos, ultimo_entrante_en, actualizado_en) "
            "VALUES (?,?,?,?,?,?) ON CONFLICT(celular) DO UPDATE SET estado = excluded.estado, datos = excluded.datos, "
            "fallos = excluded.fallos, actualizado_en = excluded.actualizado_en, "
            "ultimo_entrante_en = COALESCE(excluded.ultimo_entrante_en, chat_sessions.ultimo_entrante_en)",
            (cel, s["estado"], json.dumps(s["datos"], ensure_ascii=False), s["fallos"], now if inbound else None, now),
        )

    def set_state(self, celular: str, estado: str, datos: dict) -> None:
        """Lo usan los recordatorios para que el bot entienda "1" o "2" como respuesta."""
        self._save(normalize_phone(celular), {"estado": estado, "datos": datos, "fallos": 0}, inbound=False)

    # ------------------------------------------------------------ entrada principal
    def handle(self, celular, texto: str) -> list[Reply]:
        cel = normalize_phone(celular)
        s = self._load(cel)
        t = norm(texto)
        s["cel"] = cel
        s["_raw"] = (texto or "").strip()[:60]
        replies = self._route(s, t)
        if replies is None:
            s["fallos"] += 1
            if s["fallos"] >= 2:
                replies = self._handoff(s, "el bot no entendió dos mensajes seguidos")
            else:
                replies = [Reply("Perdona, no te entendí. Responde con el número de una opción o escribe *menú*.")]
                replies += self._prompt(s)
        elif s["estado"] != "humano":
            s["fallos"] = 0
        cel = s.pop("cel")
        s.pop("_raw", None)
        self._save(cel, s)
        return replies

    def _route(self, s: dict, t: str) -> list[Reply] | None:
        if t in ("baja", "stop") or t.startswith("baja "):
            return self._baja(s, True)
        if t == "alta":
            return self._baja(s, False)
        if t.startswith("menu") or t in ("volver", "volver al menu", "inicio"):
            return self._menu(s, saludo=s["estado"] in ("inicio", "humano"))
        if s["estado"] == "humano":  # conversación en manos del barbero: el bot solo recuerda cómo volver
            barbero = self.booking.get_barber()["nombre"]
            return [Reply(f"{barbero} ya fue avisado y te responderá por aquí. Si quieres volver al menú automático, escribe *menú*.")]
        if t in MENU_WORDS:
            return self._menu(s, saludo=True)
        if any(w in t for w in HUMAN_WORDS) and s["estado"] != "r_nombre":
            return self._handoff(s, "el cliente pidió hablar con una persona")
        handler = getattr(self, f"_on_{s['estado']}", None)
        if handler is None:
            return self._menu(s, saludo=True)
        return handler(s, t)

    # ------------------------------------------------------------ menú y respuestas fijas
    def _menu(self, s: dict, saludo: bool = False, texto: str | None = None) -> list[Reply]:
        s["estado"], s["datos"] = "menu", {}
        if texto is None:
            texto = (f"¡Hola! Soy el asistente de reservas de {self.negocio['nombre']}. ¿En qué te ayudo?"
                     if saludo else "¿En qué más te ayudo?")
        return [Reply(texto, list(MENU))]

    def _on_inicio(self, s, t):
        intent = intent_of(t)
        if intent:
            return self._do_intent(s, intent)
        return self._menu(s, saludo=True)

    def _on_menu(self, s, t):
        i = pick(t, MENU)
        if i is not None:
            return self._do_intent(s, ["reservar", "precios", "horarios", "gestion", "humano"][i])
        intent = intent_of(t)
        return self._do_intent(s, intent) if intent else None

    def _do_intent(self, s, intent):
        if intent == "reservar":
            return self._start_booking(s)
        if intent == "gestion":
            return self._start_manage(s)
        if intent == "humano":
            return self._handoff(s, "el cliente pidió hablar con una persona")
        if intent == "precios":
            lines = [f"• {x['nombre']} ({x['duracion_min']} min): S/ {x['precio']}" for x in self.booking.list_services()]
            texto = "Nuestros servicios:\n" + "\n".join(lines) + "\nPagas en el local con " + self._pagos() + "."
        elif intent == "horarios":
            texto = (f"Estamos en {self.negocio['direccion']}.\nHorario: {horario_resumen(self.negocio)}.\n"
                     "Atendemos con cita; reserva aquí mismo.")
        else:  # pagos
            texto = f"Aceptamos {self._pagos()}. El pago se hace en el local, después del servicio."
        return [Reply(texto)] + self._menu(s, texto="¿Te ayudo con algo más?")

    def _pagos(self) -> str:
        p = self.negocio["medios_pago"]
        return ", ".join(x.lower() for x in p[:-1]) + " y " + p[-1].lower()

    def _baja(self, s, baja: bool):
        conn = self.ctx.db.conn()
        conn.execute("UPDATE clients SET baja_recordatorios = ? WHERE celular = ?", (1 if baja else 0, s["cel"]))
        texto = ("Listo, ya no te enviaremos recordatorios ni mensajes de re-corte. Si cambias de opinión, escribe ALTA."
                 if baja else "Listo, volverás a recibir recordatorios de tus citas.")
        return [Reply(texto)] + self._menu(s, texto="¿Te ayudo con algo más?")

    def _handoff(self, s, motivo: str):
        conn = self.ctx.db.conn()
        conn.execute("INSERT INTO derivaciones (celular, motivo, creado_en) VALUES (?,?,?)",
                     (s["cel"], motivo, to_iso(self.ctx.clock.now())))
        barbero = self.booking.get_barber()["nombre"]
        try:
            self.ctx.messenger.send_template(normalize_phone(self.negocio["telefono"]), "aviso_barbero",
                                             {"celular": s["cel"], "motivo": motivo})
        except BookingError:
            pass
        s["estado"], s["datos"], s["fallos"] = "humano", {}, 0
        return [Reply(f"Te comunico con {barbero}. Ya le avisé y te responderá por aquí en cuanto pueda. "
                      "Si prefieres volver al menú automático, escribe *menú*.")]

    # ------------------------------------------------------------ reservar / reprogramar
    def _start_booking(self, s):
        servicios = self.booking.list_services()
        s["estado"] = "r_servicio"
        s["datos"] = {"modo": "reservar", "svc": [x["id"] for x in servicios],
                      "svc_labels": [f"{x['nombre']} · S/ {x['precio']}" for x in servicios]}
        return self._prompt(s)

    def _on_r_servicio(self, s, t):
        i = pick(t, s["datos"]["svc_labels"])
        if i is None:
            return None
        s["datos"]["service_id"] = s["datos"]["svc"][i]
        s["estado"] = "r_dia"
        return self._prompt(s)

    def _days(self, s):
        dias = self.booking.available_days(s["datos"]["service_id"], days=self.ctx.settings.reglas["anticipacion_max_dias"])
        return [d for d in dias if d["libres"]][:6]

    def _on_r_dia(self, s, t):
        i = pick(t, s["datos"].get("dia_labels", []))
        if i is None:
            return None
        s["datos"]["fecha"] = s["datos"]["dias"][i]
        s["datos"]["pagina"] = 0
        s["estado"] = "r_hora"
        return self._prompt(s)

    def _on_r_hora(self, s, t):
        d = s["datos"]
        i = pick(t, d.get("hora_labels", []))
        if i is None:
            return None
        label = d["hora_labels"][i]
        if label == "Ver más horarios":
            d["pagina"] = d.get("pagina", 0) + 1
            return self._prompt(s)
        if label == "Otro día":
            s["estado"] = "r_dia"
            return self._prompt(s)
        d["inicio"] = d["horas"][i]
        if d["modo"] == "reservar" and not self.booking.find_client(s["cel"]):
            s["estado"] = "r_nombre"
        else:
            s["estado"] = "r_confirmar"
        return self._prompt(s)

    def _on_r_nombre(self, s, t):
        try:
            s["datos"]["nombre"] = validate_name(s.get("_raw") or t.title())
        except BookingError:
            return None
        s["estado"] = "r_confirmar"
        return self._prompt(s)

    def _on_r_confirmar(self, s, t):
        d = s["datos"]
        opciones = d.get("conf_labels", [])
        i = pick(t, opciones)
        if i is None and t in YES:
            i = 0
        if i is None and t in NO:
            i = 2
        if i is None:
            return None
        if i == 1:
            s["estado"] = "r_hora"
            d["pagina"] = 0
            return self._prompt(s)
        if i == 2:
            return self._menu(s, texto="Listo, no hice ningún cambio. ¿Te ayudo con algo más?")
        try:
            if d["modo"] == "reservar":
                det = self.booking.create_appointment(service_id=d["service_id"], inicio=d["inicio"],
                                                      nombre=d.get("nombre"), celular=s["cel"], consentimiento=True,
                                                      canal="chat", notify=False)
            else:
                det = self.booking.reschedule_by_id(d["cita_id"], d["inicio"], notify=False)
        except SlotUnavailable:
            s["estado"] = "r_hora"
            d["pagina"] = 0
            return [Reply("Uy, ese horario se acaba de ocupar. Te muestro los que siguen libres:")] + self._prompt(s)
        except OutsideWindow as e:
            return [Reply(e.message)] + self._menu(s, texto="¿Te ayudo con algo más?")
        texto = render("confirmacion_reserva", **self.booking.confirmation_vars(det))
        if d["modo"] == "reprogramar":
            texto = "Cambio hecho. " + texto
        return [Reply(texto)] + self._menu(s, texto="¿Te ayudo con algo más?")

    # ------------------------------------------------------------ cambiar o cancelar
    def _start_manage(self, s):
        citas = self.booking.upcoming_for_phone(s["cel"])
        if not citas:
            return self._menu(s, texto="No encuentro citas futuras con este número. ¿Quieres reservar una?")
        s["estado"] = "g_lista"
        s["datos"] = {"citas": [c["id"] for c in citas],
                      "cita_labels": [f"{c['servicio']} · {c['fecha_texto']}, {c['hora_texto']}" for c in citas] + ["Volver al menú"]}
        return self._prompt(s)

    def _on_g_lista(self, s, t):
        d = s["datos"]
        i = pick(t, d["cita_labels"])
        if i is None:
            return None
        if i == len(d["citas"]):
            return self._menu(s)
        return self._select_appointment(s, d["citas"][i])

    def _select_appointment(self, s, cita_id):
        det = self.booking.get_detail(cita_id)
        s["datos"] = {"cita_id": cita_id, "service_id": det["service_id"], "modo": "reprogramar"}
        if det["estado"] != "reservada":
            return self._menu(s, texto="Esa cita ya no está activa. ¿Te ayudo con algo más?")
        if not det["puede_modificar"]:
            s["estado"] = "g_tarde"
            return self._prompt(s)
        s["estado"] = "g_accion"
        return self._prompt(s)

    def _on_g_accion(self, s, t):
        i = pick(t, ["Reprogramar", "Cancelar la cita", "Volver al menú"])
        if i is None:
            return None
        if i == 0:
            s["estado"] = "r_dia"
            return self._prompt(s)
        if i == 1:
            s["estado"] = "g_cancelar"
            return self._prompt(s)
        return self._menu(s)

    def _on_g_tarde(self, s, t):
        i = pick(t, ["Sí, hablar con una persona", "Volver al menú"])
        if i is None and t in YES:
            i = 0
        if i is None:
            return None
        return self._handoff(s, "quiere cambiar una cita fuera de plazo") if i == 0 else self._menu(s)

    def _on_g_cancelar(self, s, t):
        i = pick(t, ["Sí, cancelar", "No, mantenerla"])
        if i is None and t in YES:
            i = 0
        if i is None and t in NO:
            i = 1
        if i is None:
            return None
        if i == 1:
            return self._menu(s, texto="Perfecto, tu cita se mantiene. ¿Te ayudo con algo más?")
        try:
            det = self.booking.cancel_by_id(s["datos"]["cita_id"], notify=False)
        except OutsideWindow:
            s["estado"] = "g_tarde"
            return self._prompt(s)
        texto = render("cancelacion", nombre=det["nombre"], fecha=det["fecha_texto"], hora=det["hora_texto"])
        return [Reply(texto)] + self._menu(s, texto="¿Te ayudo con algo más?")

    # ------------------------------------------------------------ respuestas a recordatorios
    def _on_resp_24h(self, s, t):
        if t in ("1",) or t in YES:
            det = self.booking.get_detail(s["datos"]["cita_id"])
            return self._menu(s, texto=f"¡Gracias, {det['nombre']}! Tu cita queda confirmada. Te esperamos. ¿Algo más?")
        if t in ("2", "reprogramar", "cambiar"):
            return self._select_appointment(s, s["datos"]["cita_id"])
        return self._on_menu(s, t)

    def _on_resp_recorte(self, s, t):
        if t in ("1",) or t in YES:
            return self._start_booking(s)
        return self._on_menu(s, t)

    # ------------------------------------------------------------ textos de cada estado
    def _prompt(self, s) -> list[Reply]:
        d = s["datos"]
        e = s["estado"]
        if e == "menu" or e == "inicio":
            return [Reply("Elige una opción:", list(MENU))]
        if e == "r_servicio":
            return [Reply("¿Qué servicio quieres?", d["svc_labels"])]
        if e == "r_dia":
            dias = self._days(s)
            if not dias:
                return self._menu(s, texto="No tengo cupos libres en los próximos días. Escribe *persona* y te ayudamos.")
            d["dias"] = [x["fecha"] for x in dias]
            d["dia_labels"] = [f"{x['etiqueta']} ({x['libres']} libres)" for x in dias]
            return [Reply("¿Qué día te acomoda?", d["dia_labels"])]
        if e == "r_hora":
            slots = self.booking.availability(d["service_id"], d["fecha"])
            if not slots:
                s["estado"] = "r_dia"
                return [Reply("Ese día ya no tiene cupos.")] + self._prompt(s)
            page = d.get("pagina", 0)
            if page * HOURS_PER_PAGE >= len(slots):
                page = d["pagina"] = 0
            chunk = slots[page * HOURS_PER_PAGE:(page + 1) * HOURS_PER_PAGE]
            d["horas"] = [to_iso(x) for x in chunk]
            d["hora_labels"] = [fmt_hora(x) for x in chunk]
            if (page + 1) * HOURS_PER_PAGE < len(slots):
                d["hora_labels"].append("Ver más horarios")
            d["hora_labels"].append("Otro día")
            return [Reply("Estos son los horarios libres:", d["hora_labels"])]
        if e == "r_nombre":
            return [Reply("¿A nombre de quién hago la reserva? Escribe tu nombre.")]
        if e == "r_confirmar":
            svc = self.booking.get_service(d["service_id"])
            inicio = parse_iso(d["inicio"])
            cliente = self.booking.find_client(s["cel"])
            nombre = d.get("nombre") or (cliente["nombre"] if cliente else "")
            if d["modo"] == "reservar":
                texto = (f"Te confirmo: {svc['nombre']} (S/ {svc['precio']}), {fmt_fecha(inicio)} a las "
                         f"{fmt_hora(inicio)}, a nombre de {first_name(nombre)}.")
                if not cliente or not cliente["consentimiento_contacto"]:
                    texto += (" Al confirmar aceptas que te escribamos por WhatsApp sobre tu cita y recordatorios "
                              f"(puedes darte de baja con BAJA). Privacidad: {self.ctx.settings.base_url}/privacidad")
                d["conf_labels"] = ["Confirmar", "Elegir otra hora", "Cancelar"]
            else:
                texto = f"¿Cambio tu cita de {svc['nombre']} al {fmt_fecha(inicio)} a las {fmt_hora(inicio)}?"
                d["conf_labels"] = ["Sí, cambiar", "Elegir otra hora", "No cambiar"]
            return [Reply(texto, d["conf_labels"])]
        if e == "g_lista":
            return [Reply("Estas son tus próximas citas. ¿Cuál quieres cambiar o cancelar?", d["cita_labels"])]
        if e == "g_accion":
            det = self.booking.get_detail(d["cita_id"])
            return [Reply(f"Tu cita: {det['servicio']}, {det['fecha_texto']} a las {det['hora_texto']}. ¿Qué quieres hacer?",
                          ["Reprogramar", "Cancelar la cita", "Volver al menú"])]
        if e == "g_tarde":
            h = self.ctx.settings.reglas["cancelacion_horas_antes"]
            return [Reply(f"Faltan menos de {h} horas para tu cita, así que ya no puedo cambiarla por aquí. "
                          "¿Quieres que le avise al barbero?", ["Sí, hablar con una persona", "Volver al menú"])]
        if e == "g_cancelar":
            det = self.booking.get_detail(d["cita_id"])
            return [Reply(f"¿Seguro que quieres cancelar tu cita del {det['fecha_texto']} a las {det['hora_texto']}?",
                          ["Sí, cancelar", "No, mantenerla"])]
        return [Reply("Elige una opción:", list(MENU))]
