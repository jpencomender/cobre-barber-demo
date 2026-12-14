"""Zona horaria America/Lima y formato de fechas en español.

Lima no tiene horario de verano desde 1994, así que se usa un desfase fijo
UTC-05:00. Así el sistema no depende de la base tzdata (que Windows no trae).
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

LIMA = timezone(timedelta(hours=-5), "America/Lima")

DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
DIAS_CORTOS = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
MESES_CORTOS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


class Clock:
    """Reloj del sistema. Las pruebas usan FixedClock."""

    def now(self) -> datetime:
        return datetime.now(LIMA).replace(microsecond=0)


class FixedClock(Clock):
    def __init__(self, current: datetime):
        self.current = to_lima(current)

    def now(self) -> datetime:
        return self.current

    def advance(self, **kwargs) -> None:
        self.current = self.current + timedelta(**kwargs)


def to_lima(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=LIMA)
    return dt.astimezone(LIMA)


def parse_iso(value: str) -> datetime:
    """Convierte un texto ISO 8601 a datetime en Lima. Sin zona => hora de Lima."""
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("fecha inválida")
    v = value.strip().replace("Z", "+00:00")
    return to_lima(datetime.fromisoformat(v))


def parse_date(value: str) -> date:
    if not isinstance(value, str) or len(value) != 10:
        raise ValueError("fecha inválida")
    return date.fromisoformat(value)


def to_iso(dt: datetime) -> str:
    return to_lima(dt).isoformat(timespec="seconds")


def at(day: date, hhmm: str | time) -> datetime:
    t = hhmm if isinstance(hhmm, time) else time.fromisoformat(hhmm)
    return datetime.combine(day, t, LIMA)


def day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time(0, 0), LIMA)
    return start, start + timedelta(days=1)


def fmt_hora(dt: datetime) -> str:
    dt = to_lima(dt)
    h = dt.hour % 12 or 12
    sufijo = "a. m." if dt.hour < 12 else "p. m."
    return f"{h}:{dt.minute:02d} {sufijo}"


def fmt_fecha(d: date | datetime) -> str:
    if isinstance(d, datetime):
        d = to_lima(d).date()
    return f"{DIAS[d.weekday()]} {d.day} de {MESES[d.month - 1]}"


def fmt_fecha_corta(d: date) -> str:
    return f"{DIAS_CORTOS[d.weekday()]} {d.day} {MESES_CORTOS[d.month - 1]}"
