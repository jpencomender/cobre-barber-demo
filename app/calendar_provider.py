"""Acceso al calendario detrás de una interfaz (sección 6.2 del brief).

- FakeCalendar: en memoria, para la demo y las pruebas.
- GoogleCalendar: API real de Google Calendar, solo si hay credenciales en el entorno.
"""
from __future__ import annotations

import itertools
import threading
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from .timeutil import parse_iso, to_iso

Interval = tuple[datetime, datetime]


class CalendarError(Exception):
    pass


class CalendarProvider(Protocol):
    name: str

    def free_busy(self, calendar_id: str, start: datetime, end: datetime) -> list[Interval]: ...

    def create_event(self, calendar_id: str, start: datetime, end: datetime, title: str,
                     description: str, booking_id: int) -> str: ...

    def update_event(self, calendar_id: str, event_id: str, start: datetime, end: datetime) -> None: ...

    def delete_event(self, calendar_id: str, event_id: str) -> None: ...


@dataclass
class FakeEvent:
    id: str
    start: datetime
    end: datetime
    title: str
    description: str = ""
    booking_id: int | None = None
    extended: dict = field(default_factory=dict)


class FakeCalendar:
    """Calendario en memoria. `add_manual_event` simula un evento creado a mano por el barbero."""

    name = "fake"

    def __init__(self) -> None:
        self._events: dict[str, dict[str, FakeEvent]] = {}
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self.fail_next_create = False  # para pruebas de errores

    def _cal(self, calendar_id: str) -> dict[str, FakeEvent]:
        return self._events.setdefault(calendar_id, {})

    def free_busy(self, calendar_id, start, end):
        with self._lock:
            return sorted(
                (e.start, e.end) for e in self._cal(calendar_id).values()
                if e.start < end and start < e.end
            )

    def create_event(self, calendar_id, start, end, title, description, booking_id):
        with self._lock:
            if self.fail_next_create:
                self.fail_next_create = False
                raise CalendarError("Fallo simulado del calendario")
            eid = f"fake-{next(self._ids)}"
            self._cal(calendar_id)[eid] = FakeEvent(
                eid, start, end, title, description, booking_id,
                {"private": {"booking_id": str(booking_id)}},
            )
            return eid

    def add_manual_event(self, calendar_id, start, end, title="Evento manual"):
        with self._lock:
            eid = f"manual-{next(self._ids)}"
            self._cal(calendar_id)[eid] = FakeEvent(eid, start, end, title)
            return eid

    def update_event(self, calendar_id, event_id, start, end):
        with self._lock:
            ev = self._cal(calendar_id).get(event_id)
            if ev is None:
                raise CalendarError("Evento no encontrado")
            ev.start, ev.end = start, end

    def delete_event(self, calendar_id, event_id):
        with self._lock:
            self._cal(calendar_id).pop(event_id, None)

    def events(self, calendar_id) -> list[FakeEvent]:
        with self._lock:
            return sorted(self._cal(calendar_id).values(), key=lambda e: e.start)


class GoogleCalendar:
    """Proveedor real. Requiere `pip install -r requirements.txt` y una cuenta de servicio
    con acceso al calendario (compartido con permiso "Hacer cambios en eventos").

    Alcances mínimos: eventos y consulta free/busy.
    """

    name = "google"
    SCOPES = [
        "https://www.googleapis.com/auth/calendar.events",
        "https://www.googleapis.com/auth/calendar.freebusy",
    ]

    def __init__(self, credentials_file: str = "", service=None, time_zone: str = "America/Lima",
                 credentials_json: str = ""):
        self.time_zone = time_zone
        if service is not None:
            self._service = service
            return
        try:
            from google.oauth2 import service_account  # type: ignore
            from googleapiclient.discovery import build  # type: ignore
        except ImportError as exc:  # pragma: no cover - depende del entorno
            raise CalendarError(
                "Faltan las librerías de Google. Ejecuta: pip install -r requirements.txt"
            ) from exc
        if credentials_json:
            import json
            try:
                info = json.loads(credentials_json)
            except ValueError as exc:
                raise CalendarError("GOOGLE_SERVICE_ACCOUNT_JSON no es un JSON válido.") from exc
            try:
                creds = service_account.Credentials.from_service_account_info(info, scopes=self.SCOPES)
            except (ValueError, KeyError) as exc:  # incluye MalformedError de google-auth
                raise CalendarError("GOOGLE_SERVICE_ACCOUNT_JSON no es una clave de cuenta de servicio "
                                    "completa (descarga de nuevo el JSON de la cuenta).") from exc
        else:
            creds = service_account.Credentials.from_service_account_file(credentials_file, scopes=self.SCOPES)
        self._service = build("calendar", "v3", credentials=creds, cache_discovery=False)

    def free_busy(self, calendar_id, start, end):
        body = {"timeMin": to_iso(start), "timeMax": to_iso(end), "timeZone": self.time_zone,
                "items": [{"id": calendar_id}]}
        try:
            res = self._service.freebusy().query(body=body).execute()
        except Exception as exc:
            raise CalendarError(f"Error consultando free/busy: {exc.__class__.__name__}") from exc
        cal = res.get("calendars", {}).get(calendar_id, {})
        if cal.get("errors"):
            raise CalendarError("Google Calendar devolvió un error para el calendario configurado")
        return sorted((parse_iso(b["start"]), parse_iso(b["end"])) for b in cal.get("busy", []))

    def create_event(self, calendar_id, start, end, title, description, booking_id):
        body = {
            "summary": title,
            "description": description,
            "start": {"dateTime": to_iso(start), "timeZone": self.time_zone},
            "end": {"dateTime": to_iso(end), "timeZone": self.time_zone},
            "extendedProperties": {"private": {"booking_id": str(booking_id)}},
        }
        try:
            ev = self._service.events().insert(calendarId=calendar_id, body=body).execute()
        except Exception as exc:
            raise CalendarError(f"Error creando el evento: {exc.__class__.__name__}") from exc
        return ev["id"]

    def update_event(self, calendar_id, event_id, start, end):
        body = {"start": {"dateTime": to_iso(start), "timeZone": self.time_zone},
                "end": {"dateTime": to_iso(end), "timeZone": self.time_zone}}
        try:
            self._service.events().patch(calendarId=calendar_id, eventId=event_id, body=body).execute()
        except Exception as exc:
            raise CalendarError(f"Error actualizando el evento: {exc.__class__.__name__}") from exc

    def delete_event(self, calendar_id, event_id):
        try:
            self._service.events().delete(calendarId=calendar_id, eventId=event_id).execute()
        except Exception as exc:
            raise CalendarError(f"Error eliminando el evento: {exc.__class__.__name__}") from exc


def build_provider(settings) -> CalendarProvider:
    if settings.calendar_provider == "google":
        return GoogleCalendar(settings.google_credentials_file,
                              credentials_json=settings.google_credentials_json)
    return FakeCalendar()
