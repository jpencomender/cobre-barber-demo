"""Utilidades comunes de prueba: contexto aislado (base temporal, calendario Fake, reloj fijo)."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from app.calendar_provider import FakeCalendar
from app.config import Settings, load_business
from app.core import build_context
from app.server import make_server
from app.timeutil import LIMA, FixedClock

# Con TEST_DATABASE_URL=postgresql://… las mismas pruebas corren contra Postgres (cada Env
# empieza con el esquema vacío). Sin ella, usan SQLite en una carpeta temporal.
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "").strip()


def reset_postgres(url: str) -> None:
    import psycopg  # type: ignore
    with psycopg.connect(url, autocommit=True) as c:
        c.execute("DROP SCHEMA IF EXISTS public CASCADE")
        c.execute("CREATE SCHEMA public")


# Domingo 3 de enero de 2027, 20:00 en Lima. El lunes 4 es el primer día hábil.
SUNDAY_NIGHT = datetime(2027, 1, 3, 20, 0, tzinfo=LIMA)


def make_settings(tmp: Path, **overrides) -> Settings:
    s = Settings(negocio=load_business(), db_path=tmp / "test.db", secret="secreto-de-prueba",
                 base_url="http://localhost:8000", admin_user="marco", admin_password="demo1234")
    s.demo_mode = True
    if TEST_DATABASE_URL:
        reset_postgres(TEST_DATABASE_URL)
        s.database_url = TEST_DATABASE_URL
    for k, v in overrides.items():
        setattr(s, k, v)
    return s


class Env:
    def __init__(self, now: datetime = SUNDAY_NIGHT, **settings_overrides):
        self.tmp = Path(tempfile.mkdtemp(prefix="cobre-test-"))
        self.clock = FixedClock(now)
        self.calendar = FakeCalendar()
        self.settings = make_settings(self.tmp, **settings_overrides)
        self.ctx = build_context(self.settings, clock=self.clock, calendar=self.calendar)
        self.booking = self.ctx.booking
        self.cal_id = self.booking.get_barber()["google_calendar_id"]
        self.httpd = None

    def service_id(self, nombre: str) -> int:
        return next(s["id"] for s in self.booking.list_services() if s["nombre"] == nombre)

    def book(self, nombre_servicio="Corte clásico", inicio=None, celular="+51900000201", nombre="Ana Prueba", **kw):
        return self.booking.create_appointment(service_id=self.service_id(nombre_servicio), inicio=inicio,
                                               nombre=nombre, celular=celular, consentimiento=True, **kw)

    # ---- servidor HTTP real en un puerto libre
    def start_server(self) -> str:
        self.httpd = make_server(self.ctx, "127.0.0.1", 0)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        port = self.httpd.server_address[1]
        self.settings.base_url = f"http://127.0.0.1:{port}"
        return self.settings.base_url

    def close(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
        conn = getattr(self.ctx.db._local, "conn", None)
        if conn:
            conn.close()
        shutil.rmtree(self.tmp, ignore_errors=True)


def http(method: str, url: str, data=None, headers=None, opener=None):
    """Devuelve (status, json). No lanza excepción con códigos 4xx/5xx."""
    body = json.dumps(data).encode() if data is not None else None
    h = {"Content-Type": "application/json"} if data is not None else {}
    h.update(headers or {})
    req = urllib.request.Request(url, data=body, method=method, headers=h)
    try:
        resp = (opener or urllib.request.build_opener()).open(req, timeout=10)
        status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    try:
        return status, json.loads(raw.decode("utf-8") or "null")
    except ValueError:
        return status, raw.decode("utf-8", "replace")
