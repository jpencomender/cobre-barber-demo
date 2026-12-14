"""Textos de mensajes (sección 8 del brief). Variables entre dobles llaves."""
from __future__ import annotations

import re

TEMPLATES = {
    "confirmacion_reserva": (
        "Hola {{nombre}}, tu cita en {{negocio}} está confirmada: {{servicio}}, {{fecha}} a las {{hora}}. "
        "Para cambiarla o cancelarla entra aquí: {{enlace}}"
    ),
    "recordatorio_24h": (
        "Hola {{nombre}}, te recordamos tu cita mañana {{fecha}} a las {{hora}} ({{servicio}}). "
        "Responde 1 para confirmar o 2 para reprogramar."
    ),
    "recordatorio_2h": (
        "Hola {{nombre}}, tu cita en {{negocio}} es hoy a las {{hora}}. Te esperamos en {{direccion}}."
    ),
    "recorte": (
        "Hola {{nombre}}, ya pasaron {{dias}} días desde tu último corte. ¿Te reservamos? "
        "Responde 1 y te mostramos los horarios libres. Para dejar de recibir estos mensajes, responde BAJA."
    ),
    "cancelacion": (
        "Listo {{nombre}}, tu cita del {{fecha}} a las {{hora}} fue cancelada. "
        "Cuando quieras reservar de nuevo, escribe \"reservar\"."
    ),
    # Interno: aviso al barbero cuando el bot deriva a una persona.
    "aviso_barbero": "Aviso del bot: el cliente {{celular}} pidió hablar con una persona ({{motivo}}).",
}

_VAR = re.compile(r"\{\{\s*(\w+)\s*\}\}")


def render(name: str, **variables) -> str:
    text = TEMPLATES[name]

    def repl(m: re.Match) -> str:
        key = m.group(1)
        if key not in variables:
            raise KeyError(f"Falta la variable '{key}' en la plantilla '{name}'")
        return str(variables[key])

    # "7:50 p. m." + "." de la frase: un solo punto final.
    return re.sub(r"\b([ap]\. m\.)\.", r"\1", _VAR.sub(repl, text))


def first_name(nombre: str) -> str:
    return (nombre or "").strip().split(" ")[0] or "cliente"
