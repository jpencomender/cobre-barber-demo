"""Base de datos: esquema de la sección 6.3 del brief y datos de ejemplo.

Dos motores con el mismo código de consultas:
- SQLite (por defecto, sin instalar nada): demo local y pruebas.
- Postgres (si se da una URL postgres://…, p. ej. Neon): datos que sobreviven a los reinicios del
  hosting. Un adaptador traduce lo poco que cambia entre ambos (marcadores ?, INSERT OR IGNORE,
  id autoincremental y BEGIN IMMEDIATE).
"""
from __future__ import annotations

import re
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


def is_postgres_url(target) -> bool:
    return isinstance(target, str) and target.startswith(("postgres://", "postgresql://"))


def _integrity_errors() -> tuple:
    errors = [sqlite3.IntegrityError]
    try:
        import psycopg  # type: ignore
        errors.append(psycopg.IntegrityError)
    except ImportError:
        pass
    return tuple(errors)


# Para reconocer "dos citas en el mismo horario" venga de SQLite o de Postgres.
INTEGRITY_ERRORS = _integrity_errors()

# Tablas cuya clave no es un id autoincremental (no llevan RETURNING id).
_NO_ID_TABLES = {"chat_sessions", "business_hours"}
_INSERT_RX = re.compile(r"^\s*INSERT\s+(?:OR\s+IGNORE\s+)?INTO\s+(\w+)", re.IGNORECASE)


class PgRow(tuple):
    """Fila que se usa como sqlite3.Row: por posición, por nombre de columna y con dict(fila)."""

    def __new__(cls, values, names):
        row = super().__new__(cls, values)
        row._names = names
        return row

    def __getitem__(self, key):
        if isinstance(key, str):
            return tuple.__getitem__(self, self._names.index(key))
        return tuple.__getitem__(self, key)

    def keys(self):
        return list(self._names)


def _pg_row_factory(cursor):
    names = [c.name for c in cursor.description] if cursor.description else []
    return lambda values: PgRow(values, names)


class PgCursor:
    def __init__(self, cur, lastrowid=None, prefetched=None):
        self._cur = cur
        self.lastrowid = lastrowid
        self._prefetched = prefetched
        self.rowcount = cur.rowcount

    def fetchone(self):
        if self._prefetched is not None:
            rows, self._prefetched = self._prefetched, []
            return rows[0] if rows else None
        return self._cur.fetchone()

    def fetchall(self):
        if self._prefetched is not None:
            rows, self._prefetched = self._prefetched, []
            return rows
        return self._cur.fetchall()

    def __iter__(self):
        return iter(self.fetchall())


class PgConnection:
    """Envuelve una conexión de psycopg con la interfaz de sqlite3 que usa la aplicación."""

    def __init__(self, url: str):
        import psycopg  # type: ignore  # solo se necesita con Postgres
        self._conn = psycopg.connect(url, autocommit=True, row_factory=_pg_row_factory,
                                     connect_timeout=15)

    @staticmethod
    def translate(sql: str) -> tuple[str, bool]:
        """Devuelve (sql para Postgres, si se añadió RETURNING id)."""
        out = sql.replace("%", "%%").replace("?", "%s")
        ignore = re.search(r"INSERT\s+OR\s+IGNORE\s+INTO", out, re.IGNORECASE)
        if ignore:
            out = re.sub(r"INSERT\s+OR\s+IGNORE\s+INTO", "INSERT INTO", out, flags=re.IGNORECASE)
            out = out.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
        m = _INSERT_RX.match(sql)
        returning = bool(m) and m.group(1).lower() not in _NO_ID_TABLES and "RETURNING" not in out.upper()
        if returning:
            out = out.rstrip().rstrip(";") + " RETURNING id"
        return out, returning

    def execute(self, sql: str, params=()):
        pg_sql, returning = self.translate(sql)
        cur = self._conn.cursor()
        cur.execute(pg_sql, tuple(params) if params else None)
        if returning:
            rows = cur.fetchall()
            return PgCursor(cur, rows[0][0] if rows else None, [])
        return PgCursor(cur)

    def executescript(self, script: str) -> None:
        for stmt in script.split(";"):
            if stmt.strip() and not all(l.strip().startswith("--") or not l.strip() for l in stmt.splitlines()):
                self._conn.execute(stmt)

    @property
    def closed(self) -> bool:
        return self._conn.closed or self._conn.broken

    def close(self) -> None:
        self._conn.close()


def pg_schema() -> str:
    """El mismo esquema con id autoincremental de Postgres."""
    return SCHEMA.replace("id INTEGER PRIMARY KEY,", "id BIGSERIAL PRIMARY KEY,")


def connect(path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=10, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


def init_schema(conn) -> None:
    if isinstance(conn, PgConnection):
        conn.executescript(pg_schema())
        return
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

    # Bloqueo de Postgres equivalente a BEGIN IMMEDIATE: una transacción de escritura a la vez.
    PG_LOCK_KEY = 6205001

    def __init__(self, target: Path | str, negocio: dict):
        self.url = str(target) if is_postgres_url(str(target)) else None
        self.path = None if self.url else Path(target)
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        c = self.conn()
        init_schema(c)
        seed_catalog(c, negocio)

    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is not None and self.url and c.closed:
            c = None  # Neon cierra conexiones inactivas: se abre otra
        if c is None:
            c = PgConnection(self.url) if self.url else connect(self.path)
            self._local.conn = c
        return c

    @property
    def engine(self) -> str:
        return "postgres" if self.url else "sqlite"

    def close_thread(self) -> None:
        c = getattr(self._local, "conn", None)
        if c is not None:
            c.close()
            self._local.conn = None

    @contextmanager
    def transaction(self):
        """Transacción de escritura exclusiva (BEGIN IMMEDIATE) para evitar dobles reservas."""
        c = self.conn()
        if self.url:
            c.execute("BEGIN")
            c.execute("SELECT pg_advisory_xact_lock(?)", (self.PG_LOCK_KEY,))
        else:
            c.execute("BEGIN IMMEDIATE")
        try:
            yield c
        except BaseException:
            c.execute("ROLLBACK")
            raise
        else:
            c.execute("COMMIT")
