"""Envío de mensajes. En modo demo nada sale del equipo: todo queda en la tabla `mensajes`."""
from __future__ import annotations

import logging
import re

from .templates import render
from .timeutil import to_iso

log = logging.getLogger("cobre.mensajes")


def mask_phone(text: str) -> str:
    """Enmascara celulares en textos de registro: +51900000101 -> +519*****101."""
    return re.sub(r"(\+?\d{3})\d{3,8}(\d{3})", lambda m: m.group(1) + "*****" + m.group(2), text or "")


class DemoMessenger:
    """Proveedor simulado: guarda el mensaje en la bitácora y lo muestra el simulador de chat."""

    canal = "demo"

    def __init__(self, conn_factory, clock):
        self.conn_factory = conn_factory
        self.clock = clock

    def send_template(self, celular: str, plantilla: str, variables: dict) -> str:
        texto = render(plantilla, **variables)
        self._store(celular, plantilla, texto)
        return texto

    def send_text(self, celular: str, texto: str) -> None:
        self._store(celular, None, texto)

    def _store(self, destino: str, plantilla: str | None, texto: str) -> None:
        conn = self.conn_factory()
        conn.execute(
            "INSERT INTO mensajes (direccion, canal, destino, plantilla, texto, creado_en) VALUES ('saliente',?,?,?,?,?)",
            (self.canal, destino, plantilla, texto, to_iso(self.clock.now())),
        )
        log.info("Mensaje %s a %s", plantilla or "texto", mask_phone(destino))
