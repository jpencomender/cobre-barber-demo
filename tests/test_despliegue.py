"""Publicación en Render: configuración por entorno, proxy, HTTPS, noindex y panel cerrado."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from app.config import get_settings
from tests.helpers import Env, http

ENV_KEYS = ("RENDER", "RENDER_EXTERNAL_URL", "BASE_URL", "HOST", "PROXY_HOPS", "NOINDEX",
            "ADMIN_PASSWORD", "ADMIN_USER", "PORT")


def settings_with(**env):
    clean = {k: v for k, v in os.environ.items() if k not in ENV_KEYS}
    clean.update({"APP_SECRET": "x", "DATA_DIR": tempfile.mkdtemp(prefix="cobre-cfg-")}, **env)
    with mock.patch.dict(os.environ, clean, clear=True), \
            mock.patch("app.config.load_env_file"):
        return get_settings()


def raw(method, url, data=None, headers=None):
    """(status, headers, cuerpo en texto)."""
    body = json.dumps(data).encode() if data is not None else None
    h = {"Content-Type": "application/json"} if data is not None else {}
    h.update(headers or {})
    req = urllib.request.Request(url, data=body, method=method, headers=h)
    try:
        resp = urllib.request.build_opener().open(req, timeout=10)
        return resp.status, resp.headers, resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read().decode("utf-8")


class ConfigTest(unittest.TestCase):
    def test_local_por_defecto(self):
        s = settings_with()
        self.assertEqual(s.host, "127.0.0.1")
        self.assertEqual(s.base_url, "http://localhost:8000")
        self.assertEqual(s.admin_password, "demo1234")
        self.assertTrue(s.admin_enabled)
        self.assertFalse(s.noindex)
        self.assertFalse(s.secure)
        self.assertEqual(s.proxy_hops, 0)

    def test_render_sin_clave_cierra_el_panel(self):
        s = settings_with(RENDER="true", RENDER_EXTERNAL_URL="https://cobre-demo.onrender.com", PORT="10000")
        self.assertEqual(s.host, "0.0.0.0")
        self.assertEqual(s.port, 10000)
        self.assertEqual(s.base_url, "https://cobre-demo.onrender.com")
        self.assertTrue(s.secure)
        self.assertTrue(s.noindex)
        self.assertEqual(s.proxy_hops, 1)
        self.assertFalse(s.admin_enabled)
        self.assertNotEqual(s.admin_password, "demo1234")

    def test_render_con_clave(self):
        s = settings_with(RENDER="true", RENDER_EXTERNAL_URL="https://cobre-demo.onrender.com",
                          ADMIN_PASSWORD="otra-clave-larga")
        self.assertTrue(s.admin_enabled)
        self.assertEqual(s.admin_password, "otra-clave-larga")

    def test_base_url_explicita_gana(self):
        s = settings_with(RENDER="true", RENDER_EXTERNAL_URL="https://a.onrender.com",
                          BASE_URL="https://demo.ejemplo.test/")
        self.assertEqual(s.base_url, "https://demo.ejemplo.test")


class PublicServerTest(unittest.TestCase):
    """Servidor como en Render: HTTPS en el proxy, 1 proxy de confianza, noindex."""

    def setUp(self):
        self.env = Env(proxy_hops=1, noindex=True)
        self.base = self.env.start_server()
        self.env.settings.base_url = "https://cobre-demo.onrender.com"

    def tearDown(self):
        self.env.close()

    def test_health(self):
        self.assertEqual(http("GET", f"{self.base}/api/health"), (200, {"ok": True}))

    def test_noindex_y_hsts(self):
        st, h, _ = raw("GET", f"{self.base}/")
        self.assertEqual(st, 200)
        self.assertEqual(h["X-Robots-Tag"], "noindex, nofollow")
        self.assertIn("max-age=", h["Strict-Transport-Security"])
        st, _, body = raw("GET", f"{self.base}/robots.txt")
        self.assertEqual((st, body), (200, "User-agent: *\nDisallow: /\n"))

    def test_canonical_usa_url_publica(self):
        _, _, body = raw("GET", f"{self.base}/")
        self.assertIn('href="https://cobre-demo.onrender.com/"', body)

    def test_cookie_secure(self):
        st, h, _ = raw("POST", f"{self.base}/api/admin/login", {"usuario": "marco", "clave": "demo1234"})
        self.assertEqual(st, 200)
        self.assertIn("Secure", h["Set-Cookie"])

    def test_panel_desactivado(self):
        self.env.settings.admin_enabled = False
        st, body = http("POST", f"{self.base}/api/admin/login", {"usuario": "marco", "clave": "demo1234"})
        self.assertEqual(st, 403)
        self.assertEqual(body["error"]["code"], "panel_desactivado")

    def test_limite_por_ip_real_detras_del_proxy(self):
        """El límite de login (5/min) es por visitante, no por la IP del proxy, y no se evade
        cambiando la parte de X-Forwarded-For que escribe el propio cliente."""
        login = {"usuario": "marco", "clave": "mal"}
        for i in range(5):
            st, _ = http("POST", f"{self.base}/api/admin/login", login,
                         {"X-Forwarded-For": f"1.1.1.{i}, 203.0.113.7"})
            self.assertEqual(st, 401)
        st, _ = http("POST", f"{self.base}/api/admin/login", login,
                     {"X-Forwarded-For": "9.9.9.9, 203.0.113.7"})
        self.assertEqual(st, 429)
        st, _ = http("POST", f"{self.base}/api/admin/login", login, {"X-Forwarded-For": "203.0.113.8"})
        self.assertEqual(st, 401)


class LocalServerTest(unittest.TestCase):
    def test_local_sin_noindex_ni_hsts(self):
        env = Env()
        try:
            base = env.start_server()
            st, h, body = raw("GET", f"{base}/robots.txt")
            self.assertEqual(st, 200)
            self.assertIsNone(h["X-Robots-Tag"])
            self.assertIsNone(h["Strict-Transport-Security"])
            self.assertIn("Disallow: /admin", body)
            # Localmente X-Forwarded-For se ignora: no se puede usar para evadir el límite.
            for i in range(5):
                http("POST", f"{base}/api/admin/login", {"usuario": "marco", "clave": "mal"},
                     {"X-Forwarded-For": f"5.5.5.{i}"})
            st, _ = http("POST", f"{base}/api/admin/login", {"usuario": "marco", "clave": "mal"},
                         {"X-Forwarded-For": "6.6.6.6"})
            self.assertEqual(st, 429)
        finally:
            env.close()


if __name__ == "__main__":
    unittest.main()
