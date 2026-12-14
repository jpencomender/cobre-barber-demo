"""Arma todas las piezas del sistema a partir de la configuración."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from .booking import BookingService
from .calendar_provider import FakeCalendar, build_provider
from .db import Database
from .messaging import DemoMessenger
from .timeutil import Clock, at, parse_iso, to_iso


@dataclass
class AppContext:
    settings: Any
    clock: Clock
    db: Database
    calendar: Any
    messenger: Any
    booking: BookingService
    chat: Any = None
    reminders: Any = None
    whatsapp: Any = None


def build_context(settings, clock: Clock | None = None, calendar=None, messenger=None) -> AppContext:
    clock = clock or Clock()
    db = Database(settings.database_url or settings.db_path, settings.negocio)
    calendar = calendar or build_provider(settings)
    if messenger is None:
        if settings.whatsapp_enabled and settings.whatsapp_token and settings.whatsapp_phone_number_id:
            from .whatsapp import WhatsAppMessenger
            messenger = WhatsAppMessenger(db.conn, clock, settings, blocked=protected_numbers(settings))
        else:
            messenger = DemoMessenger(db.conn, clock)
    booking = BookingService(db, calendar, settings, clock, messenger)
    ctx = AppContext(settings, clock, db, calendar, messenger, booking)
    _attach_optional(ctx)
    return ctx


def _attach_optional(ctx: AppContext) -> None:
    """Módulos de fases posteriores (chatbot, recordatorios, WhatsApp)."""
    try:
        from .chatbot import ChatEngine
        ctx.chat = ChatEngine(ctx)
    except ImportError:
        pass
    try:
        from .reminders import ReminderService
        ctx.reminders = ReminderService(ctx)
    except ImportError:
        pass
    try:
        from .whatsapp import WhatsAppAdapter
        ctx.whatsapp = WhatsAppAdapter(ctx)
    except ImportError:
        pass


# ---------------------------------------------------------------- datos de ejemplo (todos inventados)

DEMO_CLIENTS = [
    # nombre, celular, días desde la última visita, baja
    ("Luis Prueba", "+51900000101", 27, 0),    # candidato a re-corte
    ("Carla Ejemplo", "+51900000102", 12, 0),  # tiene cita mañana (recordatorio 24 h)
    ("Diego Demo", "+51900000103", 30, 1),     # se dio de baja: no recibe re-corte
]


def seed_demo(ctx: AppContext) -> None:
    """Carga clientes y citas de ejemplo si la base está vacía."""
    conn = ctx.db.conn()
    if conn.execute("SELECT COUNT(*) FROM clients").fetchone()[0] > 0:
        return
    now = ctx.clock.now()
    barber = ctx.booking.get_barber()
    services = ctx.booking.list_services()
    corte = services[0]
    with ctx.db.transaction() as c:
        for nombre, cel, dias, baja in DEMO_CLIENTS:
            cid = c.execute(
                "INSERT INTO clients (nombre, celular, consentimiento_contacto, fecha_consentimiento, "
                "baja_recordatorios, creado_en) VALUES (?,?,1,?,?,?)",
                (nombre, cel, to_iso(now - timedelta(days=60)), baja, to_iso(now - timedelta(days=60))),
            ).lastrowid
            visita = at((now - timedelta(days=dias)).date(), "10:20")
            c.execute(
                "INSERT INTO appointments (client_id, service_id, barber_id, inicio, fin, estado, canal, "
                "creado_en, actualizado_en) VALUES (?,?,?,?,?,'asistio','web',?,?)",
                (cid, corte["id"], barber["id"], to_iso(visita), to_iso(visita + timedelta(minutes=45)),
                 to_iso(visita - timedelta(days=2)), to_iso(visita)),
            )
    # Una cita futura de Carla (mañana o el siguiente día abierto), creada con la lógica normal.
    for offset in range(1, 4):
        day = (now + timedelta(days=offset)).date()
        slots = ctx.booking.availability(corte["id"], day)
        if slots:
            d = ctx.booking.create_appointment(service_id=corte["id"], inicio=to_iso(slots[len(slots) // 2]),
                                               celular="+51900000102", consentimiento=True, canal="manual",
                                               notify=False)
            # Simula que se reservó hace 3 días, para que aplique el recordatorio de 24 h.
            conn.execute("UPDATE appointments SET creado_en = ? WHERE id = ?",
                         (to_iso(now - timedelta(days=3)), d["id"]))
            break


def sync_fake_calendar(ctx: AppContext) -> None:
    """El calendario Fake vive en memoria: al arrancar se reconstruye desde la base de datos
    y se agregan dos eventos "creados a mano" para mostrar que bloquean cupos (RF-10)."""
    if not isinstance(ctx.calendar, FakeCalendar):
        return
    conn = ctx.db.conn()
    barber = ctx.booking.get_barber()
    cal_id = barber["google_calendar_id"]
    rows = conn.execute(
        "SELECT a.id, a.inicio, a.fin, s.nombre AS servicio, c.nombre, c.celular FROM appointments a "
        "JOIN services s ON s.id = a.service_id JOIN clients c ON c.id = a.client_id "
        "WHERE a.estado = 'reservada'").fetchall()
    for r in rows:
        eid = ctx.calendar.create_event(cal_id, parse_iso(r["inicio"]), parse_iso(r["fin"]),
                                        f"{r['servicio']} - {r['nombre']}", f"Celular: {r['celular']}", r["id"])
        conn.execute("UPDATE appointments SET google_event_id = ? WHERE id = ?", (eid, r["id"]))
    today = ctx.clock.now().date()
    manual = [(1, "16:00", "17:00", "Cita tomada por teléfono (evento manual)"),
              (2, "11:00", "12:00", "Trámite personal (evento manual)")]
    for offset, h0, h1, title in manual:
        d = today + timedelta(days=offset)
        ctx.calendar.add_manual_event(cal_id, at(d, h0), at(d, h1), title)


def protected_numbers(settings) -> set[str]:
    """Números inventados (clientes de ejemplo y el del negocio ficticio): podrían pertenecer a
    personas reales, así que nunca reciben mensajes por WhatsApp real."""
    nums = {cel for _, cel, _, _ in DEMO_CLIENTS}
    if settings.negocio.get("ficticio"):
        nums.add("+" + str(settings.negocio.get("whatsapp_numero", "")).lstrip("+"))
    return nums
