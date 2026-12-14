"""Arranque de la demo con un solo comando:  python run.py

Opciones:
  --reset     borra la base de datos de demo y la vuelve a crear con datos de ejemplo
  --port N    puerto (por defecto 8000 o la variable PORT)
"""
from __future__ import annotations

import argparse
import logging
import sys
import threading

from app.config import get_settings
from app.core import build_context, seed_demo, sync_fake_calendar
from app.server import make_server


def reminder_loop(ctx, stop: threading.Event) -> None:
    log = logging.getLogger("cobre.recordatorios")
    while not stop.wait(ctx.settings.reminders_interval_sec):
        try:
            sent = ctx.reminders.run()
            if sent:
                log.info("Recordatorios enviados: %d", len(sent))
        except Exception:  # el proceso programado no debe tumbar el servidor
            log.exception("Fallo al procesar recordatorios")
        finally:
            ctx.db.close_thread()  # Postgres (Neon) cierra conexiones inactivas: una nueva por vuelta


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Demo Cobre Barber Studio (negocio ficticio)")
    parser.add_argument("--reset", action="store_true", help="recrear la base de datos de demo")
    parser.add_argument("--port", type=int, default=None)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    settings = get_settings()
    if args.port:
        settings.port = args.port
        if "localhost:" in settings.base_url:
            settings.base_url = f"http://localhost:{args.port}"
    if args.reset and settings.database_url:
        # Una base Postgres guarda datos reales: --reset nunca la borra.
        print("  --reset ignorado: se usa DATABASE_URL (Postgres) y sus datos se conservan.")
    elif args.reset:
        for suffix in ("", "-wal", "-shm"):
            p = settings.db_path.with_name(settings.db_path.name + suffix)
            if p.exists():
                p.unlink()

    ctx = build_context(settings)
    sync_fake_calendar(ctx)
    if settings.demo_mode:
        seed_demo(ctx)

    stop = threading.Event()
    if ctx.reminders is not None:
        threading.Thread(target=reminder_loop, args=(ctx, stop), daemon=True).start()

    httpd = make_server(ctx)
    host, port = httpd.server_address[:2]
    print()
    print(f"  {settings.negocio['nombre']} — demo con datos ficticios")
    print(f"  Calendario: {ctx.calendar.name} | WhatsApp: {'activado' if settings.whatsapp_enabled else 'simulado'}"
          f" | Base de datos: {ctx.db.engine}")
    url = settings.base_url if "localhost" not in settings.base_url else f"http://localhost:{port}"
    print(f"  Sitio web:   {url}/")
    print(f"  Chat:        {url}/chat")
    if settings.admin_enabled:
        print(f"  Panel:       {url}/admin   (usuario: {settings.admin_user})")
    else:
        print("  Panel:       desactivado (define ADMIN_PASSWORD para usarlo)")
    print("  Ctrl+C para detener.\n")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
