"""Modo real (Postgres, Google y WhatsApp reales): traducción de SQL, números protegidos,
fallos de Meta que no rompen la reserva y enlaces de la página sin números inventados."""
import unittest
from datetime import date

from app.config import Settings, load_business
from app.core import DEMO_CLIENTS, protected_numbers
from app.db import PgConnection, PgRow, is_postgres_url
from app.pages import page_values
from app.timeutil import at, to_iso
from app.whatsapp import WhatsAppMessenger
from tests.helpers import Env, http

MON = date(2027, 1, 4)


class TraduccionSqlTest(unittest.TestCase):
    t = staticmethod(PgConnection.translate)

    def test_marcadores_y_returning(self):
        sql, ret = self.t("INSERT INTO clients (nombre, celular) VALUES (?,?)")
        self.assertEqual(sql, "INSERT INTO clients (nombre, celular) VALUES (%s,%s) RETURNING id")
        self.assertTrue(ret)

    def test_insert_or_ignore(self):
        sql, ret = self.t("INSERT OR IGNORE INTO reminders_log (appointment_id, tipo) VALUES (?, ?)")
        self.assertEqual(sql, "INSERT INTO reminders_log (appointment_id, tipo) VALUES (%s, %s) "
                              "ON CONFLICT DO NOTHING RETURNING id")
        self.assertTrue(ret)

    def test_tablas_sin_id_y_upsert(self):
        sql, ret = self.t("INSERT INTO chat_sessions (celular) VALUES (?) ON CONFLICT(celular) DO UPDATE SET x = 1")
        self.assertFalse(ret)
        self.assertNotIn("RETURNING", sql)

    def test_porcentaje_literal_y_select(self):
        sql, ret = self.t("SELECT '100%' FROM services WHERE id = ?")
        self.assertEqual(sql, "SELECT '100%%' FROM services WHERE id = %s")
        self.assertFalse(ret)

    def test_fila_como_sqlite_row(self):
        r = PgRow((7, "Ana"), ["id", "nombre"])
        self.assertEqual((r[0], r["nombre"], dict(r)), (7, "Ana", {"id": 7, "nombre": "Ana"}))

    def test_url(self):
        self.assertTrue(is_postgres_url("postgresql://u:p@h/db"))
        self.assertFalse(is_postgres_url("data/demo.db"))


class NumerosProtegidosTest(unittest.TestCase):
    def setUp(self):
        self.env = Env(whatsapp_enabled=True, demo_mode=False)
        self.sent = []
        self.wa = WhatsAppMessenger(self.env.ctx.db.conn, self.env.clock, self.env.settings,
                                    transport=self.sent.append, blocked=protected_numbers(self.env.settings))

    def tearDown(self):
        self.env.close()

    def test_incluye_clientes_de_ejemplo_y_negocio_ficticio(self):
        nums = protected_numbers(self.env.settings)
        self.assertTrue({c for _, c, _, _ in DEMO_CLIENTS} <= nums)
        self.assertIn("+51900000000", nums)

    def test_no_se_envia_a_numeros_de_ejemplo(self):
        self.wa.send_template("+51900000101", "recordatorio_2h", {"nombre": "Luis", "negocio": "Cobre",
                                                                  "hora": "9:30 a. m.", "direccion": "Av. Ejemplo"})
        self.wa.send_text("+51900000102", "hola")
        self.assertEqual(self.sent, [])

    def test_otros_numeros_si(self):
        self.wa.send_text("+51911222333", "hola")
        self.assertEqual(len(self.sent), 1)

    def test_plantilla_de_meta_sin_doble_punto(self):
        self.wa.send_template("+51911222333", "recordatorio_2h", {"nombre": "Ana", "negocio": "Cobre",
                                                                  "hora": "7:50 p. m.", "direccion": "Av. Ejemplo 123"})
        params = [p["text"] for p in self.sent[0]["template"]["components"][0]["parameters"]]
        self.assertIn("7:50 p. m", params)
        self.assertNotIn("7:50 p. m.", params)

    def test_plantilla_con_hora_entre_texto_conserva_el_punto(self):
        # "a las {{hora}} ({{servicio}})": aquí el punto de "p. m." se queda.
        self.wa.send_template("+51911222333", "recordatorio_24h", {"nombre": "Ana", "fecha": "lunes 4",
                                                                   "hora": "7:50 p. m.", "servicio": "Corte"})
        params = [p["text"] for p in self.sent[0]["template"]["components"][0]["parameters"]]
        self.assertIn("7:50 p. m.", params)


class FalloDeMetaTest(unittest.TestCase):
    def test_la_reserva_se_confirma_aunque_falle_el_mensaje(self):
        env = Env(whatsapp_enabled=True, demo_mode=False)
        try:
            def rechaza(payload):
                raise RuntimeError("plantilla no aprobada")
            wa = WhatsAppMessenger(env.ctx.db.conn, env.clock, env.settings, transport=rechaza)
            env.ctx.messenger = env.booking.messenger = wa
            base = env.start_server()
            sid = env.service_id("Corte clásico")
            st, body = http("POST", f"{base}/api/appointments", {
                "service_id": sid, "inicio": to_iso(at(MON, "09:00")), "nombre": "Ana Prueba",
                "celular": "911222333", "consentimiento": True})
            self.assertEqual(st, 201, body)
            self.assertEqual(body["estado"], "reservada")
        finally:
            env.close()


class EnlacesModoRealTest(unittest.TestCase):
    def settings(self, **kw):
        s = Settings(negocio=load_business(), db_path="x", secret="s")
        s.demo_mode = False
        for k, v in kw.items():
            setattr(s, k, v)
        return s

    def test_sin_numero_de_prueba_no_enlaza_al_numero_inventado(self):
        v = page_values(load_business(), self.settings())
        self.assertNotIn("51900000000", v["wa_href"])
        self.assertIn("(cuenta ficticia)", v["instagram_html"])
        self.assertNotIn("instagram.com", v["instagram_html"])

    def test_con_numero_de_prueba(self):
        v = page_values(load_business(), self.settings(whatsapp_public_number="15550001234"))
        self.assertEqual(v["wa_href"], "https://wa.me/15550001234")

    def test_aviso_del_formulario(self):
        self.assertIn("inventados", page_values(load_business(), self.settings(demo_mode=True))["celular_nota"])
        self.assertNotIn("inventados", page_values(load_business(), self.settings())["celular_nota"])


if __name__ == "__main__":
    unittest.main()
