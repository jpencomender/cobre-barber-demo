"""Fase 2: la página se sirve con SEO, accesibilidad básica, contraste AA y el flujo web de reserva."""
import gzip
import json
import re
import unittest
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

from app.config import ROOT, load_business
from tests.helpers import Env, http


class Collector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []
        self.jsonld = []
        self._in_ld = False
        self.title = ""
        self._in_title = False
        self.text = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.tags.append((tag, a))
        if tag == "script" and a.get("type") == "application/ld+json":
            self._in_ld = True
        if tag == "title":
            self._in_title = True

    def handle_endtag(self, tag):
        self._in_ld = False if tag == "script" else self._in_ld
        self._in_title = False if tag == "title" else self._in_title

    def handle_data(self, data):
        if self._in_ld:
            self.jsonld.append(data)
        if self._in_title:
            self.title += data
        self.text.append(data)


def get(url, headers=None):
    resp = urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}))
    return resp, resp.read()


class PageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = Env()
        cls.base = cls.env.start_server()
        _, body = get(cls.base + "/")
        cls.html = body.decode("utf-8")
        cls.doc = Collector()
        cls.doc.feed(cls.html)

    @classmethod
    def tearDownClass(cls):
        cls.env.close()

    def test_sin_marcadores_sin_reemplazar(self):
        self.assertNotRegex(self.html, r"\{\{\s*[\w.]+\s*\}\}")

    def test_seo_title_description_og(self):
        self.assertIn("Cobre Barber Studio", self.doc.title)
        metas = {(a.get("name") or a.get("property")): a.get("content") for t, a in self.doc.tags if t == "meta"}
        self.assertTrue(metas.get("description"))
        for prop in ("og:title", "og:description", "og:image", "og:url", "og:type"):
            self.assertTrue(metas.get(prop), prop)

    def test_json_ld_barbershop_con_datos_ficticios(self):
        data = json.loads("".join(self.doc.jsonld))
        self.assertEqual(data["@type"], "BarberShop")
        self.assertEqual(data["name"], "Cobre Barber Studio")
        self.assertEqual(data["telephone"], "+51 900 000 000")
        self.assertEqual(data["address"]["addressLocality"], "San Isidro")
        self.assertEqual(len(data["openingHoursSpecification"]), 6)
        self.assertNotIn("sameAs", data)  # en demo no se enlaza a cuentas externas

    def test_secciones_requeridas(self):
        for anchor in ("servicios", "galeria", "resenas", "ubicacion", "preguntas"):
            self.assertIn(f'id="{anchor}"', self.html)
        self.assertIn("Escribir por WhatsApp", self.html)
        self.assertEqual(self.html.count("Reseña de ejemplo"), 3)
        for precio in ("S/ 45", "S/ 55", "S/ 35", "S/ 85"):
            self.assertIn(precio, self.html)

    def test_accesibilidad_basica(self):
        html_tag = next(a for t, a in self.doc.tags if t == "html")
        self.assertTrue(html_tag.get("lang", "").startswith("es"))
        for t, a in self.doc.tags:
            if t == "img":
                self.assertIn("alt", a, a)
        ids = {a.get("id") for t, a in self.doc.tags}
        labels_for = {a.get("for") for t, a in self.doc.tags if t == "label"}
        for t, a in self.doc.tags:
            if t == "input" and a.get("type") not in ("hidden",):
                self.assertTrue(a.get("id") in labels_for or a.get("aria-label"), a)
        self.assertIn("contenido", ids)  # destino del enlace "Saltar al contenido"
        h1 = [t for t, _ in self.doc.tags if t == "h1"]
        self.assertEqual(len(h1), 1)

    def test_recursos_livianos(self):
        total = 0
        for path in ["/assets/styles.css", "/assets/common.js", "/assets/reserva.js", "/assets/img/logo.svg"]:
            resp, body = get(self.base + path)
            self.assertEqual(resp.status, 200)
            total += len(body)
        self.assertLess(total + len(self.html), 120_000)  # todo el HTML+CSS+JS inicial < 120 KB sin comprimir

    def test_gzip(self):
        resp, body = get(self.base + "/", {"Accept-Encoding": "gzip"})
        self.assertEqual(resp.headers["Content-Encoding"], "gzip")
        self.assertIn(b"BarberShop", gzip.decompress(body))

    def test_no_se_pueden_leer_archivos_fuera_de_web(self):
        for path in ["/assets/../../app/config.py", "/assets/%2e%2e/%2e%2e/run.py", "/app/config.py", "/.env"]:
            st, _ = http("GET", self.base + path)
            self.assertEqual(st, 404, path)


class ConfigEditableTest(unittest.TestCase):
    def test_el_nombre_sale_del_archivo_de_configuracion(self):
        negocio = load_business()
        negocio["nombre"] = "Otra Barbería <Demo>"
        env = Env(negocio=negocio)
        try:
            base = env.start_server()
            _, body = get(base + "/")
            html = body.decode()
            self.assertIn("Otra Barbería &lt;Demo&gt;", html)  # escapado
            self.assertNotIn("<Demo>", html)
        finally:
            env.close()


def _lum(hex_color):
    rgb = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a, b):
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


class ContrastTest(unittest.TestCase):
    """Contraste WCAG AA de la paleta (4.5:1 texto normal, 3:1 componentes)."""

    def test_paleta(self):
        css = (ROOT / "web" / "assets" / "styles.css").read_text(encoding="utf-8")
        v = dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})", css))
        pairs_text = [("text", "bg"), ("text", "surface"), ("text", "surface-2"), ("muted", "bg"), ("muted", "surface"),
                      ("muted", "surface-2"), ("copper-strong", "bg"), ("copper-strong", "surface"),
                      ("copper-strong", "surface-2"), ("on-copper", "copper"), ("on-copper", "copper-strong"),
                      ("error", "surface"), ("ok", "surface")]
        for fg, bg in pairs_text:
            self.assertGreaterEqual(contrast(v[fg], v[bg]), 4.5, f"{fg} sobre {bg}")
        for fg, bg in [("copper", "bg"), ("copper", "surface")]:
            self.assertGreaterEqual(contrast(v[fg], v[bg]), 3.0, f"{fg} sobre {bg}")


class WebFlowE2ETest(unittest.TestCase):
    """Extremo a extremo del flujo web, con las mismas llamadas que hace reserva.js."""

    def test_flujo_web_completo(self):
        env = Env()
        try:
            base = env.start_server()
            st, svc = http("GET", base + "/api/services")
            ritual = next(s for s in svc["servicios"] if s["cupos"] == 2)
            st, days = http("GET", f"{base}/api/availability/days?service_id={ritual['id']}&days=14")
            dia = next(d for d in days["dias"] if d["libres"])
            st, av = http("GET", f"{base}/api/availability?service_id={ritual['id']}&date={dia['fecha']}")
            hora = av["horarios"][2]
            st, res = http("POST", base + "/api/appointments", {
                "service_id": ritual["id"], "inicio": hora["inicio"], "nombre": "Prueba Web",
                "celular": "+51 900 000 150", "email": "", "consentimiento": True},
                headers={"Origin": base})
            self.assertEqual(st, 201, res)
            self.assertEqual(res["hora_texto"], hora["hora"])
            token = res["enlace_gestion"].split("t=")[1]
            st, det = http("GET", f"{base}/api/appointments/{token}")
            self.assertEqual(st, 200)
            self.assertEqual(det["servicio"], ritual["nombre"])
            self.assertNotIn("celular", det)  # el enlace no expone el celular
            # la confirmación quedó en la bitácora de mensajes (modo demo, no sale a ningún canal)
            msg = env.ctx.db.conn().execute("SELECT plantilla, texto FROM mensajes").fetchone()
            self.assertEqual(msg["plantilla"], "confirmacion_reserva")
            self.assertIn(res["enlace_gestion"], msg["texto"])
        finally:
            env.close()


if __name__ == "__main__":
    unittest.main()
