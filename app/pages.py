"""Valores que se insertan en las páginas HTML a partir de config/negocio.json (todo escapado)."""
from __future__ import annotations

import json
from datetime import date
from html import escape

DIAS_SCHEMA = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _hora(hhmm: str) -> str:
    h, m = (int(x) for x in hhmm.split(":"))
    return f"{h % 12 or 12}:{m:02d} {'a. m.' if h < 12 else 'p. m.'}"


def servicios_html(negocio: dict) -> str:
    out = []
    for s in negocio["servicios"]:
        out.append(
            f'<li class="service">'
            f'<div class="service__head"><h3>{escape(s["nombre"])}</h3>'
            f'<p class="service__price">S/ {int(s["precio"])}</p></div>'
            f'<p class="service__meta">{int(s["duracion_min"])} min</p>'
            f'<p>{escape(s.get("descripcion", ""))}</p>'
            f'<button type="button" class="btn btn--ghost" data-reservar data-service="{escape(s["nombre"])}">'
            f'Reservar<span class="sr-only"> {escape(s["nombre"])}</span></button>'
            f"</li>"
        )
    return "\n".join(out)


def resenas_html(negocio: dict) -> str:
    out = []
    for r in negocio["resenas_ejemplo"]:
        n = int(r["estrellas"])
        out.append(
            f'<li class="review"><p class="badge">Reseña de ejemplo</p>'
            f'<p class="review__stars" aria-label="{n} de 5 estrellas">{"★" * n}{"☆" * (5 - n)}</p>'
            f'<blockquote><p>{escape(r["texto"])}</p></blockquote>'
            f'<p class="review__author">— {escape(r["autor"])}</p></li>'
        )
    return "\n".join(out)


def faq_html(negocio: dict) -> str:
    return "\n".join(
        f"<details><summary>{escape(f['pregunta'])}</summary><p>{escape(f['respuesta'])}</p></details>"
        for f in negocio["preguntas_frecuentes"]
    )


def horario_html(negocio: dict) -> str:
    rows = []
    for h in negocio["horario"]:
        valor = "Cerrado" if h.get("cerrado") else f"{_hora(h['inicio'])} a {_hora(h['fin'])}"
        rows.append(f"<tr><th scope=\"row\">{escape(h['nombre'])}</th><td>{valor}</td></tr>")
    return "\n".join(rows)


def horario_resumen(negocio: dict) -> str:
    """Texto corto: 'Lunes 9:00 a. m. a 7:50 p. m.; martes a sábado ...; domingo cerrado'."""
    h = {x["dia_semana"]: x for x in negocio["horario"]}
    lun, mar = h[0], h[1]
    return (f"Lunes de {_hora(lun['inicio'])} a {_hora(lun['fin'])}; martes a sábado de "
            f"{_hora(mar['inicio'])} a {_hora(mar['fin'])}; domingo cerrado")


def jsonld(negocio: dict, settings) -> str:
    opening = []
    for h in negocio["horario"]:
        if not h.get("cerrado"):
            opening.append({"@type": "OpeningHoursSpecification", "dayOfWeek": DIAS_SCHEMA[h["dia_semana"]],
                            "opens": h["inicio"], "closes": h["fin"]})
    precios = [s["precio"] for s in negocio["servicios"]]
    data = {
        "@context": "https://schema.org",
        "@type": "BarberShop",
        "name": negocio["nombre"],
        "description": f"{negocio['eslogan']}. Negocio ficticio de demostración.",
        "url": settings.base_url + "/",
        "telephone": negocio["telefono"],
        "priceRange": f"S/ {min(precios)}–{max(precios)}",
        "currenciesAccepted": "PEN",
        "paymentAccepted": ", ".join(negocio["medios_pago"]),
        "address": {"@type": "PostalAddress", "streetAddress": negocio["direccion"].split(",")[0],
                    "addressLocality": negocio["distrito"], "addressRegion": negocio["ciudad"],
                    "addressCountry": negocio["pais"]},
        "openingHoursSpecification": opening,
        "image": settings.base_url + "/assets/img/og.png",
        "makesOffer": [{"@type": "Offer", "price": s["precio"], "priceCurrency": "PEN",
                        "itemOffered": {"@type": "Service", "name": s["nombre"]}} for s in negocio["servicios"]],
    }
    if not negocio.get("ficticio"):
        data["sameAs"] = [f"https://www.instagram.com/{negocio['instagram']}/"]
    # Evita cerrar la etiqueta <script> desde dentro del JSON.
    return (json.dumps(data, ensure_ascii=False)
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))


def page_values(negocio: dict, settings) -> dict[str, str]:
    demo = settings.demo_mode
    ficticio = bool(negocio.get("ficticio"))
    if demo:
        wa_href, wa_nota = "/chat", "Abre el simulador de chat (demo)"
    elif settings.whatsapp_public_number:
        wa_href, wa_nota = f"https://wa.me/{settings.whatsapp_public_number}", "Abre WhatsApp"
    elif not ficticio:
        wa_href, wa_nota = f"https://wa.me/{str(negocio['whatsapp_numero']).lstrip('+')}", "Abre WhatsApp"
    else:  # negocio inventado sin número de prueba configurado: no enlazar a un número que podría ser de alguien
        wa_href, wa_nota = "#servicios", "El chat de WhatsApp aún no está configurado"
    instagram = escape(negocio["instagram"])
    instagram_html = (f'<span>@{instagram} <small>(cuenta ficticia)</small></span>' if ficticio else
                      f'<a href="https://www.instagram.com/{instagram}/" rel="noopener">@{instagram}</a>')
    pagos = negocio["medios_pago"]
    return {
        "nombre": escape(negocio["nombre"]),
        "eslogan": escape(negocio["eslogan"]),
        "direccion": escape(negocio["direccion"]),
        "telefono": escape(negocio["telefono"]),
        "instagram_html": instagram_html,
        "wa_href": wa_href,
        "wa_nota": wa_nota,
        "celular_nota": ("<strong>Es una demo: usa un nombre y un número inventados (por ejemplo, 900 000 123).</strong>"
                         if demo else "Te escribiremos solo sobre tu cita."),
        "confirmacion_nota": " (en esta demo llega al simulador de chat, no a un WhatsApp real)" if demo else "",
        "medios_pago": escape(", ".join(pagos[:-1]) + " y " + pagos[-1].lower()),
        "servicios_html": servicios_html(negocio),
        "resenas_html": resenas_html(negocio),
        "faq_html": faq_html(negocio),
        "horario_html": horario_html(negocio),
        "horario_resumen": escape(horario_resumen(negocio)),
        "cancelacion_horas": str(int(negocio["reglas"]["cancelacion_horas_antes"])),
        "jsonld": jsonld(negocio, settings),
        "base_url": escape(settings.base_url),
        "anio": str(date.today().year),
    }
