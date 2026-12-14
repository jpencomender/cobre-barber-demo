"""Base de datos SQLite: esquema de la sección 6.3 del brief y datos de ejemplo."""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS clients (
    id INTEGER PRIMARY KEY,
    nombre TEXT NOT NULL,
    celular TEXT NOT NULL UNIQUE,
    email TEXT,
    consentimiento_contacto INTEGER NOT NULL DEFAULT 0,
    fecha_consentimiento TEXT,
    baja_recordatorios INTEGER NOT NULL DEFAULT 0,
    creado_en TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS services (
    id INTEGER PRIMARY KEY,
    nombre TEXT NOT NULL,
    descripcion TEXT NOT NULL DEFAULT '',
    duracion_min INTEGER NOT NULL,
    cupos INTEGER NOT NULL CHECK (cupos >= 1),
    precio INTEGER NOT NULL,
    activo INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS barbers (
    id INTEGER PRIMARY KEY,
    nombre TEXT NOT NULL,
    google_calendar_id TEXT NOT NULL,
    activo INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS appointments (
    id INTEGER PRIMARY KEY,
    client_id INTEGER NOT NULL REFERENCES clients(id),
    service_id INTEGER NOT NULL REFERENCES services(id),
    barber_id INTEGER NOT NULL REFERENCES barbers(id),
    inicio TEXT NOT NULL,
    fin TEXT NOT NULL,
    estado TEXT NOT NULL DEFAULT 'reservada'
        CHECK (estado IN ('reservada', 'cancelada', 'asistio', 'no_asistio')),
    canal TEXT NOT NULL CHECK (canal IN ('web', 'chat', 'manual')),
    google_event_id TEXT,
    token_gestion TEXT,
    creado_en TEXT NOT NULL,
    actualizado_en TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_appt_barber_inicio ON appointments (barber_id, inicio);
CREATE INDEX IF NOT EXISTS ix_appt_client ON appointments (client_id);
-- Última barrera contra la doble reserva: dos citas activas no pueden empezar a la misma hora.
CREATE UNIQUE INDEX IF NOT EXISTS ux_appt_slot ON appointments (barber_id, inicio) WHERE estado = 'reservada';
CREATE UNIQUE INDEX IF NOT EXISTS ux_appt_token ON appointments (token_gestion);

CREATE TABLE IF NOT EXISTS reminders_log (
    id INTEGER PRIMARY KEY,
    appointment_id INTEGER REFERENCES appointments(id),
    client_id INTEGER REFERENCES clients(id),
    tipo TEXT NOT NULL CHECK (tipo IN ('24h', '2h', 'recorte')),
    canal TEXT NOT NULL,
    estado TEXT NOT NULL CHECK (estado IN ('pendiente', 'enviado', 'fallido')),
    enviado_en TEXT NOT NULL,
    detalle TEXT
);
-- Garantiza "una sola vez por cita" (para el re-corte, appointment_id es la última visita).
CREATE UNIQUE INDEX IF NOT EXISTS ux_reminder_once ON reminders_log (appointment_id, tipo);

CREATE TABLE IF NOT EXISTS business_hours (
    dia_semana INTEGER PRIMARY KEY CHECK (dia_semana BETWEEN 0 AND 6),
    hora_inicio TEXT,
    hora_fin TEXT,
    cerrado INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS blocked_slots (
    id INTEGER PRIMARY KEY,
    barber_id INTEGER NOT NULL REFERENCES barbers(id),
    inicio TEXT NOT NULL,
    fin TEXT NOT NULL,
    motivo TEXT NOT NULL DEFAULT ''
);
-- Tablas de apoyo (no están en el brief): conversación del bot, bitácora de mensajes y derivaciones.
CREATE TABLE IF NOT EXISTS chat_sessions (
    celular TEXT PRIMARY KEY,
    estado TEXT NOT NULL,
    datos TEXT NOT NULL DEFAULT '{}',
    fallos INTEGER NOT NULL DEFAULT 0,
    ultimo_entrante_en TEXT,
    actualizado_en TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mensajes (
    id INTEGER PRIMARY KEY,
    direccion TEXT NOT NULL CHECK (direccion IN ('saliente', 'entrante')),
    canal TEXT NOT NULL,
    destino TEXT NOT NULL,
    plantilla TEXT,
    texto TEXT NOT NULL,
    creado_en TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS derivaciones (
    id INTEGER PRIMARY KEY,
    celular TEXT NOT NULL,
    motivo TEXT NOT NULL,
    atendida INTEGER NOT NULL DEFAULT 0,
    creado_en TEXT NOT NULL
);
"""


def connect(path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=10, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)


def seed_catalog(conn: sqlite3.Connection, negocio: dict) -> None:
    """Carga servicios, barberos y horario desde config/negocio.json (solo si están vacíos)."""
    if conn.execute("SELECT COUNT(*) FROM services").fetchone()[0] == 0:
        for s in negocio["servicios"]:
            conn.execute(
                "INSERT INTO services (nombre, descripcion, duracion_min, cupos, precio, activo) VALUES (?,?,?,?,?,1)",
                (s["nombre"], s.get("descripcion", ""), s["duracion_min"], s["cupos"], s["precio"]),
            )
    if conn.execute("SELECT COUNT(*) FROM barbers").fetchone()[0] == 0:
        for b in negocio["barberos"]:
            conn.execute(
                "INSERT INTO barbers (nombre, google_calendar_id, activo) VALUES (?,?,1)",
                (b["nombre"], b.get("google_calendar_id", "primary")),
            )
    if conn.execute("SELECT COUNT(*) FROM business_hours").fetchone()[0] == 0:
        for h in negocio["horario"]:
            conn.execute(
                "INSERT INTO business_hours (dia_semana, hora_inicio, hora_fin, cerrado) VALUES (?,?,?,?)",
                (h["dia_semana"], h.get("inicio"), h.get("fin"), 1 if h.get("cerrado") else 0),
            )


class Database:
    """Una conexión por hilo (el servidor atiende cada solicitud en un hilo)."""

    def __init__(self, path: Path | str, negocio: dict):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        c = self.conn()
        init_schema(c)
        seed_catalog(c, negocio)

    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = connect(self.path)
            self._local.conn = c
        return c

    def close_thread(self) -> None:
        c = getattr(self._local, "conn", None)
        if c is not None:
            c.close()
            self._local.conn = None

    @contextmanager
    def transaction(self):
        """Transacción de escritura exclusiva (BEGIN IMMEDIATE) para evitar dobles reservas."""
        c = self.conn()
        c.execute("BEGIN IMMEDIATE")
        try:
            yield c
        except BaseException:
            c.execute("ROLLBACK")
            raise
        else:
            c.execute("COMMIT")
