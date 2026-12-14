"""Cálculo de disponibilidad. Funciones puras: no saben nada de Google ni de la base de datos.

Modelo (secciones 3, 4 y 6.1 del brief):
- Los cupos empiezan en `hora_inicio` y se repiten cada (servicio + margen) = 50 min.
- `hora_fin` del horario es el inicio del último cupo del día (así el lunes 9:00–19:50
  da 14 cupos y martes a sábado 9:30–19:30 dan 13).
- Un cupo está libre si ningún intervalo ocupado se cruza con sus 45 min de servicio.
  Los 5 min de margen pueden estar ocupados sin bloquear el cupo.
- Un servicio de N cupos necesita N cupos consecutivos libres del mismo día.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Iterable, Sequence

from .timeutil import at

Interval = tuple[datetime, datetime]


@dataclass(frozen=True)
class DayHours:
    inicio: time | None
    fin: time | None
    cerrado: bool = False


@dataclass(frozen=True)
class Rules:
    servicio_min: int = 45
    margen_min: int = 5
    anticipacion_min_horas: float = 2
    anticipacion_max_dias: int = 30

    @property
    def paso(self) -> timedelta:
        return timedelta(minutes=self.servicio_min + self.margen_min)

    @property
    def servicio(self) -> timedelta:
        return timedelta(minutes=self.servicio_min)


def overlaps(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> bool:
    return a_start < b_end and b_start < a_end


def day_slots(day: date, hours: dict[int, DayHours], rules: Rules) -> list[datetime]:
    """Inicios de todos los cupos del día según el horario semanal."""
    h = hours.get(day.weekday())
    if h is None or h.cerrado or h.inicio is None or h.fin is None:
        return []
    t, last = at(day, h.inicio), at(day, h.fin)
    slots = []
    while t <= last:
        slots.append(t)
        t += rules.paso
    return slots


def slot_is_free(start: datetime, busy: Iterable[Interval], rules: Rules) -> bool:
    end = start + rules.servicio
    return not any(overlaps(start, end, b0, b1) for b0, b1 in busy)


def available_starts(
    day: date,
    cupos: int,
    hours: dict[int, DayHours],
    busy: Sequence[Interval],
    now: datetime,
    rules: Rules,
) -> list[datetime]:
    """Horas de inicio posibles para un servicio de `cupos` cupos en `day`."""
    slots = day_slots(day, hours, rules)
    free = [slot_is_free(s, busy, rules) for s in slots]
    earliest = now + timedelta(hours=rules.anticipacion_min_horas)
    latest = now + timedelta(days=rules.anticipacion_max_dias)
    result = []
    for i, start in enumerate(slots):
        if i + cupos > len(slots):
            break
        if start < earliest or start > latest:
            continue
        if all(free[i:i + cupos]):
            result.append(start)
    return result


def appointment_end(start: datetime, duracion_min: int) -> datetime:
    return start + timedelta(minutes=duracion_min)


def hours_from_rows(rows) -> dict[int, DayHours]:
    out: dict[int, DayHours] = {}
    for r in rows:
        out[r["dia_semana"]] = DayHours(
            inicio=time.fromisoformat(r["hora_inicio"]) if r["hora_inicio"] else None,
            fin=time.fromisoformat(r["hora_fin"]) if r["hora_fin"] else None,
            cerrado=bool(r["cerrado"]),
        )
    return out
