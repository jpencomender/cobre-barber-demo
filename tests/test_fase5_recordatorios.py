"""Fase 5: CA-07 (recordatorios de 24 h y re-corte: una sola vez, respetando la baja)."""
import threading
import unittest
from datetime import date, datetime, timedelta

from app.timeutil import LIMA, at, to_iso
from tests.helpers import Env, http

SAT = date(2027, 1, 2)
SUN = date(2027, 1, 3)
MON = date(2027, 1, 4)
CEL = "+51900000401"


def past_visit(env, celular, nombre, when, estado="asistio", baja=0):
    """Inserta un cliente con una visita pasada (no se puede reservar en el pasado por la API)."""
    conn = env.ctx.db.conn()
    row = conn.execute("SELECT id FROM clients WHERE celular = ?", (celular,)).fetchone()
    if row:
        cid = row["id"]
    else:
        cid = conn.execute(
            "INSERT INTO clients (nombre, celular, consentimiento_contacto, fecha_consentimiento, baja_recordatorios, creado_en) "
            "VALUES (?,?,1,?,?,?)", (nombre, celular, to_iso(when), baja, to_iso(when))).lastrowid
    aid = conn.execute(
        "INSERT INTO appointments (client_id, service_id, barber_id, inicio, fin, estado, canal, creado_en, actualizado_en) "
        "VALUES (?,1,1,?,?,?,'web',?,?)",
        (cid, to_iso(when), to_iso(when + timedelta(minutes=45)), estado, to_iso(when), to_iso(when))).lastrowid
    return cid, aid


class Reminder24hTest(unittest.TestCase):
    def setUp(self):
        self.env = Env(now=datetime(2027, 1, 2, 10, 0, tzinfo=LIMA))  # sábado: reserva con anticipación
        self.cita = self.env.book(inicio=to_iso(at(MON, "10:40")), celular=CEL, nombre="Sara Prueba")
        self.rem = self.env.ctx.reminders

    def tearDown(self):
        self.env.close()

    def log(self, tipo=None):
        q = "SELECT * FROM reminders_log" + (" WHERE tipo = ?" if tipo else "")
        return self.env.ctx.db.conn().execute(q, (tipo,) if tipo else ()).fetchall()

    def test_24h_se_envia_una_sola_vez(self):
        self.env.clock.current = at(SUN, "10:00")  # faltan 24 h 40 min: todavía no
        self.assertEqual(self.rem.run(), [])
        self.env.clock.current = at(SUN, "10:41")  # faltan 23 h 59 min
        sent = self.rem.run()
        self.assertEqual([s["tipo"] for s in sent], ["24h"])
        self.assertEqual(self.rem.run(), [])
        self.env.clock.advance(hours=3)
        self.assertEqual(self.rem.run(), [])
        self.assertEqual(len(self.log("24h")), 1)
        self.assertEqual(self.log("24h")[0]["estado"], "enviado")
        msg = self.env.ctx.db.conn().execute(
            "SELECT texto FROM mensajes WHERE plantilla = 'recordatorio_24h'").fetchone()["texto"]
        self.assertEqual(msg, "Hola Sara, te recordamos tu cita mañana lunes 4 de enero a las 10:40 a. m. "
                              "(Corte clásico). Responde 1 para confirmar o 2 para reprogramar.")

    def test_2h_se_envia_una_sola_vez(self):
        self.env.clock.current = at(MON, "08:50")
        sent = self.rem.run()
        self.assertEqual([s["tipo"] for s in sent], ["2h"])
        self.assertEqual(self.rem.run(), [])
        texto = self.env.ctx.db.conn().execute(
            "SELECT texto FROM mensajes WHERE plantilla = 'recordatorio_2h'").fetchone()["texto"]
        self.assertIn("es hoy a las 10:40 a. m.", texto)
        self.assertIn("Av. Ejemplo 123", texto)

    def test_respeta_la_baja(self):
        http_cel = self.env.ctx.chat.handle(CEL, "BAJA")
        self.assertIn("ya no te enviaremos", http_cel[0].texto)
        self.env.clock.current = at(SUN, "11:00")
        self.assertEqual(self.rem.run(), [])
        self.env.clock.current = at(MON, "09:00")
        self.assertEqual(self.rem.run(), [])
        self.assertEqual(self.log(), [])

    def test_cita_cancelada_no_recibe_recordatorio(self):
        self.env.booking.cancel(self.cita["token"])
        self.env.clock.current = at(SUN, "11:00")
        self.assertEqual(self.rem.run(), [])

    def test_reserva_de_ultimo_momento_no_recibe_el_de_24h(self):
        self.env.clock.current = at(SUN, "18:00")
        self.env.book(inicio=to_iso(at(MON, "15:40")), celular="+51900000402", nombre="Tito Prueba")
        sent = self.rem.run()
        self.assertEqual([s["appointment_id"] for s in sent], [self.cita["id"]])  # solo la reservada el sábado

    def test_reprogramar_vuelve_a_programar_el_recordatorio(self):
        self.env.clock.current = at(SUN, "11:00")
        self.assertEqual(len(self.rem.run()), 1)
        self.env.booking.reschedule(self.cita["token"], to_iso(at(MON, "18:10")))
        self.assertEqual(self.rem.run(), [])            # faltan más de 24 h para la nueva hora
        self.env.clock.current = at(SUN, "18:20")
        self.assertEqual([s["tipo"] for s in self.rem.run()], ["24h"])

    def test_responder_1_confirma_y_2_reprograma(self):
        self.env.clock.current = at(SUN, "11:00")
        self.rem.run()
        r = self.env.ctx.chat.handle(CEL, "1")
        self.assertIn("queda confirmada", r[0].texto)
        self.env.ctx.chat.set_state(CEL, "resp_24h", {"cita_id": self.cita["id"]})
        r = self.env.ctx.chat.handle(CEL, "2")
        self.assertIn("¿Qué quieres hacer?", r[0].texto)

    def test_dos_procesos_a_la_vez_no_duplican(self):
        self.env.clock.current = at(SUN, "11:00")
        results = []

        def run():
            try:
                results.extend(self.rem.run())
            finally:
                self.env.ctx.db.close_thread()

        threads = [threading.Thread(target=run) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(results), 1)
        self.assertEqual(len(self.log("24h")), 1)


class RecorteTest(unittest.TestCase):
    def setUp(self):
        self.env = Env(now=datetime(2027, 2, 1, 10, 0, tzinfo=LIMA))  # lunes 1 de febrero, 10:00
        self.rem = self.env.ctx.reminders
        self.now = self.env.clock.now()

    def tearDown(self):
        self.env.close()

    def sent_types(self):
        return [s["tipo"] for s in self.rem.run()]

    def test_recorte_a_los_25_dias_una_sola_vez(self):
        past_visit(self.env, CEL, "Leo Prueba", self.now - timedelta(days=26))
        self.assertEqual(self.sent_types(), ["recorte"])
        self.assertEqual(self.sent_types(), [])
        self.env.clock.advance(days=1)
        self.assertEqual(self.sent_types(), [])
        self.env.clock.advance(days=20)  # aunque pasen más de 14 días, es la misma última visita
        self.assertEqual(self.sent_types(), [])
        texto = self.env.ctx.db.conn().execute("SELECT texto FROM mensajes WHERE plantilla='recorte'").fetchone()[0]
        self.assertEqual(texto, "Hola Leo, ya pasaron 26 días desde tu último corte. ¿Te reservamos? Responde 1 y "
                                "te mostramos los horarios libres. Para dejar de recibir estos mensajes, responde BAJA.")

    def test_antes_de_25_dias_no(self):
        past_visit(self.env, CEL, "Leo Prueba", self.now - timedelta(days=20))
        self.assertEqual(self.sent_types(), [])

    def test_respeta_la_baja(self):
        past_visit(self.env, CEL, "Leo Prueba", self.now - timedelta(days=30), baja=1)
        self.assertEqual(self.sent_types(), [])

    def test_no_asistio_no_cuenta_como_visita(self):
        past_visit(self.env, CEL, "Leo Prueba", self.now - timedelta(days=30), estado="no_asistio")
        self.assertEqual(self.sent_types(), [])

    def test_con_cita_futura_no(self):
        past_visit(self.env, CEL, "Leo Prueba", self.now - timedelta(days=30))
        self.env.book(inicio=to_iso(at(date(2027, 2, 2), "09:30")), celular=CEL, nombre="Leo Prueba")
        self.assertEqual(self.sent_types(), [])

    def test_maximo_un_promocional_cada_14_dias(self):
        cid, old = past_visit(self.env, CEL, "Leo Prueba", self.now - timedelta(days=60))
        self.env.ctx.db.conn().execute(
            "INSERT INTO reminders_log (appointment_id, client_id, tipo, canal, estado, enviado_en) "
            "VALUES (?,?,'recorte','demo','enviado',?)", (old, cid, to_iso(self.now - timedelta(days=5))))
        past_visit(self.env, CEL, "Leo Prueba", self.now - timedelta(days=26))  # visita más reciente
        self.assertEqual(self.sent_types(), [])
        self.env.clock.advance(days=10)  # ya pasaron 15 días desde el último promocional
        self.assertEqual(self.sent_types(), ["recorte"])

    def test_no_se_envia_de_noche(self):
        past_visit(self.env, CEL, "Leo Prueba", self.now - timedelta(days=26))
        self.env.clock.current = datetime(2027, 2, 1, 21, 30, tzinfo=LIMA)
        self.assertEqual(self.sent_types(), [])

    def test_responder_1_al_recorte_abre_la_reserva(self):
        past_visit(self.env, CEL, "Leo Prueba", self.now - timedelta(days=26))
        self.rem.run()
        r = self.env.ctx.chat.handle(CEL, "1")
        self.assertEqual(r[0].texto, "¿Qué servicio quieres?")

    def test_baja_desde_el_mensaje_de_recorte(self):
        past_visit(self.env, CEL, "Leo Prueba", self.now - timedelta(days=26))
        self.rem.run()
        self.env.ctx.chat.handle(CEL, "BAJA")
        cid, _ = past_visit(self.env, CEL, "Leo Prueba", self.now - timedelta(days=25, hours=1))
        self.env.clock.advance(days=20)
        self.assertEqual(self.sent_types(), [])


class ReminderPanelAndSimulatorTest(unittest.TestCase):
    def test_panel_ejecuta_y_simulador_muestra(self):
        from http.cookiejar import CookieJar
        import urllib.request
        env = Env(now=datetime(2027, 2, 1, 10, 0, tzinfo=LIMA))
        try:
            base = env.start_server()
            past_visit(env, CEL, "Leo Prueba", env.clock.now() - timedelta(days=26))
            opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
            http("POST", f"{base}/api/admin/login", {"usuario": "marco", "clave": "demo1234"}, opener=opener)
            st, res = http("POST", f"{base}/api/admin/reminders/run", {}, opener=opener)
            self.assertEqual((st, [e["tipo"] for e in res["enviados"]]), (200, ["recorte"]))
            st, out = http("GET", f"{base}/api/chat/outbox?celular={CEL}")
            self.assertEqual(out["mensajes"][0]["plantilla"], "recorte")
            st, bit = http("GET", f"{base}/api/admin/bitacora", opener=opener)
            self.assertEqual(bit["recordatorios"][0]["tipo"], "recorte")
        finally:
            env.close()


if __name__ == "__main__":
    unittest.main()
