"""Fase 1: criterios CA-01 a CA-04 (servicio de reservas + API HTTP con proveedor Fake)."""
import threading
import unittest
from datetime import date

from app.booking import BookingError, SlotUnavailable
from app.timeutil import at, to_iso
from tests.helpers import Env, http

MON = date(2027, 1, 4)


class CA01ReservaWebTest(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.base = self.env.start_server()

    def tearDown(self):
        self.env.close()

    def test_reserva_desde_la_api_web_y_el_horario_deja_de_estar_libre(self):
        st, data = http("GET", f"{self.base}/api/services")
        self.assertEqual(st, 200)
        corte = next(s for s in data["servicios"] if s["nombre"] == "Corte clásico")
        st, av = http("GET", f"{self.base}/api/availability?service_id={corte['id']}&date={MON}")
        self.assertEqual(st, 200)
        inicio = av["horarios"][0]["inicio"]
        st, res = http("POST", f"{self.base}/api/appointments", {
            "service_id": corte["id"], "inicio": inicio, "nombre": "Ana Prueba",
            "celular": "912 345 678", "consentimiento": True})
        self.assertEqual(st, 201, res)
        self.assertEqual(res["estado"], "reservada")
        self.assertIn("/gestionar?t=", res["enlace_gestion"])
        st, av2 = http("GET", f"{self.base}/api/availability?service_id={corte['id']}&date={MON}")
        self.assertNotIn(inicio, [h["inicio"] for h in av2["horarios"]])
        self.assertEqual(len(av2["horarios"]), len(av["horarios"]) - 1)

    def test_el_evento_se_crea_en_el_calendario_con_titulo_celular_e_id(self):
        d = self.env.book(inicio=to_iso(at(MON, "09:00")))
        ev = self.env.calendar.events(self.env.cal_id)[0]
        self.assertEqual(ev.title, "Corte clásico - Ana Prueba")
        self.assertIn("+51900000201", ev.description)
        self.assertEqual(ev.extended["private"]["booking_id"], str(d["id"]))

    def test_validaciones(self):
        sid = self.env.service_id("Corte clásico")
        base = {"service_id": sid, "inicio": to_iso(at(MON, "09:00")), "nombre": "Ana", "celular": "912345678",
                "consentimiento": True}
        for change, code in [({"consentimiento": False}, "consentimiento_requerido"),
                             ({"celular": "12345"}, "celular_invalido"),
                             ({"nombre": "<script>"}, "nombre_invalido"),
                             ({"inicio": "mañana"}, "datos_invalidos"),
                             ({"email": "no-es-email"}, "email_invalido")]:
            st, res = http("POST", f"{self.base}/api/appointments", {**base, **change})
            self.assertEqual(st, 400, change)
            self.assertEqual(res["error"]["code"], code)

    def test_horario_fuera_de_la_grilla_se_rechaza(self):
        with self.assertRaises(SlotUnavailable):
            self.env.book(inicio=to_iso(at(MON, "09:10")))


class CA02DobleReservaTest(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.base = self.env.start_server()

    def tearDown(self):
        self.env.close()

    def test_dos_reservas_simultaneas_al_mismo_cupo(self):
        sid = self.env.service_id("Corte clásico")
        inicio = to_iso(at(MON, "10:40"))
        barrier = threading.Barrier(2)
        results = []

        def reservar(cel):
            barrier.wait()
            results.append(http("POST", f"{self.base}/api/appointments", {
                "service_id": sid, "inicio": inicio, "nombre": "Cliente Prueba",
                "celular": cel, "consentimiento": True}))

        threads = [threading.Thread(target=reservar, args=(c,)) for c in ("911111111", "922222222")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        statuses = sorted(r[0] for r in results)
        self.assertEqual(statuses, [201, 409], results)
        rechazo = next(r[1] for r in results if r[0] == 409)
        self.assertEqual(rechazo["error"]["code"], "horario_no_disponible")
        self.assertIn("ya no está disponible", rechazo["error"]["message"])
        self.assertEqual(len(self.env.calendar.events(self.env.cal_id)), 1)

    def test_muchas_reservas_concurrentes_solo_una_gana(self):
        inicio = to_iso(at(MON, "12:20"))
        errores, ok = [], []

        def reservar(i):
            try:
                ok.append(self.env.book(inicio=inicio, celular=f"+5190000{i:04d}"))
            except BookingError as e:
                errores.append(e)
            finally:
                self.env.ctx.db.close_thread()

        threads = [threading.Thread(target=reservar, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(ok), 1)
        self.assertEqual(len(errores), 7)
        self.assertTrue(all(isinstance(e, SlotUnavailable) for e in errores))

    def test_ultima_consulta_free_busy_detecta_evento_nuevo(self):
        """Si alguien crea un evento en el calendario después de mostrar la disponibilidad,
        la consulta free/busy previa a crear la reserva lo detecta."""
        slot = at(MON, "14:00")
        sid = self.env.service_id("Corte clásico")
        self.assertIn(slot, self.env.booking.availability(sid, MON))
        self.env.calendar.add_manual_event(self.env.cal_id, slot, at(MON, "14:45"))
        with self.assertRaises(SlotUnavailable):
            self.env.book(inicio=to_iso(slot))

    def test_si_el_calendario_falla_no_queda_reserva_a_medias(self):
        self.env.calendar.fail_next_create = True
        with self.assertRaises(BookingError) as cm:
            self.env.book(inicio=to_iso(at(MON, "09:00")))
        self.assertEqual(cm.exception.code, "error_calendario")
        n = self.env.ctx.db.conn().execute("SELECT COUNT(*) FROM appointments").fetchone()[0]
        self.assertEqual(n, 0)
        self.env.book(inicio=to_iso(at(MON, "09:00")))  # el cupo sigue libre


class CA03EventoManualTest(unittest.TestCase):
    def setUp(self):
        self.env = Env()

    def tearDown(self):
        self.env.close()

    def test_evento_creado_a_mano_bloquea_sus_cupos(self):
        sid = self.env.service_id("Corte clásico")
        antes = self.env.booking.availability(sid, MON)
        self.env.calendar.add_manual_event(self.env.cal_id, at(MON, "15:00"), at(MON, "16:30"), "Dentista")
        despues = self.env.booking.availability(sid, MON)
        bloqueados = sorted(set(antes) - set(despues))
        self.assertEqual([b.strftime("%H:%M") for b in bloqueados], ["14:50", "15:40"])
        with self.assertRaises(SlotUnavailable):
            self.env.book(inicio=to_iso(at(MON, "15:40")))

    def test_bloqueo_del_panel_tambien_ocupa(self):
        sid = self.env.service_id("Corte clásico")
        self.env.booking.create_block(to_iso(at(MON, "09:00")), to_iso(at(MON, "10:30")), "Capacitación")
        res = [s.strftime("%H:%M") for s in self.env.booking.availability(sid, MON)]
        self.assertNotIn("09:00", res)
        self.assertNotIn("09:50", res)
        self.assertIn("10:40", res)


class CA04NoventaMinutosTest(unittest.TestCase):
    def setUp(self):
        self.env = Env()

    def tearDown(self):
        self.env.close()

    def test_servicio_de_90_min_solo_donde_hay_dos_cupos_consecutivos(self):
        ritual = self.env.service_id("Corte + ritual de barba")
        corte = self.env.service_id("Corte clásico")
        # Ocupamos 9:50 y 11:30: quedan libres 9:00 (solo), 10:40 (solo), 12:20 en adelante.
        self.env.book(inicio=to_iso(at(MON, "09:50")), celular="+51900000301")
        self.env.book(inicio=to_iso(at(MON, "11:30")), celular="+51900000302")
        res = [s.strftime("%H:%M") for s in self.env.booking.availability(ritual, MON)]
        self.assertNotIn("09:00", res)
        self.assertNotIn("10:40", res)
        self.assertIn("12:20", res)
        self.assertNotIn("19:50", res)
        self.assertIn("09:00", [s.strftime("%H:%M") for s in self.env.booking.availability(corte, MON)])
        with self.assertRaises(SlotUnavailable):
            self.env.book("Corte + ritual de barba", inicio=to_iso(at(MON, "10:40")), celular="+51900000303")

    def test_reserva_de_90_min_ocupa_dos_cupos(self):
        corte = self.env.service_id("Corte clásico")
        d = self.env.book("Corte + ritual de barba", inicio=to_iso(at(MON, "09:00")))
        self.assertEqual(d["fin"], to_iso(at(MON, "10:30")))
        res = [s.strftime("%H:%M") for s in self.env.booking.availability(corte, MON)]
        self.assertNotIn("09:00", res)
        self.assertNotIn("09:50", res)
        self.assertIn("10:40", res)


class ApiBasicsTest(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.base = self.env.start_server()

    def tearDown(self):
        self.env.close()

    def test_dias_con_cupos(self):
        sid = self.env.service_id("Corte clásico")
        st, res = http("GET", f"{self.base}/api/availability/days?service_id={sid}&days=7")
        self.assertEqual(st, 200)
        dias = {d["fecha"]: d for d in res["dias"]}
        self.assertEqual(dias["2027-01-03"]["libres"], 0)  # domingo
        self.assertTrue(dias["2027-01-03"]["cerrado"])
        self.assertEqual(dias["2027-01-04"]["libres"], 14)
        self.assertEqual(dias["2027-01-05"]["libres"], 13)

    def test_errores_claros(self):
        self.assertEqual(http("GET", f"{self.base}/api/availability?service_id=999&date=2027-01-04")[0], 404)
        self.assertEqual(http("GET", f"{self.base}/api/availability?service_id=1&date=04-01-2027")[0], 400)
        self.assertEqual(http("GET", f"{self.base}/api/nada")[0], 404)
        st, _ = http("POST", f"{self.base}/api/appointments", {"x": 1}, headers={"Origin": "https://malicioso.example"})
        self.assertEqual(st, 403)

    def test_cabeceras_de_seguridad(self):
        import urllib.request
        resp = urllib.request.urlopen(f"{self.base}/api/services")
        self.assertEqual(resp.headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("default-src 'self'", resp.headers["Content-Security-Policy"])
        self.assertIsNone(resp.headers.get("Access-Control-Allow-Origin"))


if __name__ == "__main__":
    unittest.main()
