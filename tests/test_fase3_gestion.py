"""Fase 3: CA-05 (cancelar/reprogramar con enlace y plazo), panel del barbero y proveedor Google."""
from http.cookiejar import CookieJar
import unittest
import urllib.request
from datetime import date, timedelta

from app.calendar_provider import GoogleCalendar
from app.timeutil import at, parse_iso, to_iso
from tests.helpers import Env, http

MON = date(2027, 1, 4)


class CA05GestionTest(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.base = self.env.start_server()
        self.sid = self.env.service_id("Corte clásico")
        st, self.res = http("POST", f"{self.base}/api/appointments", {
            "service_id": self.sid, "inicio": to_iso(at(MON, "12:20")), "nombre": "Ana Prueba",
            "celular": "900000201", "consentimiento": True})
        self.assertEqual(st, 201)
        self.token = self.res["token"]

    def tearDown(self):
        self.env.close()

    def libres(self):
        return [h["inicio"] for h in http("GET", f"{self.base}/api/availability?service_id={self.sid}&date={MON}")[1]["horarios"]]

    def test_cancelar_con_el_enlace(self):
        self.assertNotIn(to_iso(at(MON, "12:20")), self.libres())
        st, res = http("POST", f"{self.base}/api/appointments/{self.token}/cancel", {})
        self.assertEqual(st, 200, res)
        self.assertEqual(res["estado"], "cancelada")
        self.assertIn(to_iso(at(MON, "12:20")), self.libres())
        self.assertEqual(self.env.calendar.events(self.env.cal_id), [])
        last = self.env.ctx.db.conn().execute("SELECT plantilla, texto FROM mensajes ORDER BY id DESC").fetchone()
        self.assertEqual(last["plantilla"], "cancelacion")
        self.assertIn("fue cancelada", last["texto"])
        st, res = http("POST", f"{self.base}/api/appointments/{self.token}/cancel", {})
        self.assertEqual(st, 409)

    def test_reprogramar_con_el_enlace(self):
        nuevo = to_iso(at(MON, "15:40"))
        st, res = http("POST", f"{self.base}/api/appointments/{self.token}/reschedule", {"inicio": nuevo})
        self.assertEqual(st, 200, res)
        self.assertEqual(res["inicio"], nuevo)
        libres = self.libres()
        self.assertIn(to_iso(at(MON, "12:20")), libres)
        self.assertNotIn(nuevo, libres)
        ev = self.env.calendar.events(self.env.cal_id)[0]
        self.assertEqual(to_iso(ev.start), nuevo)
        # el enlace viejo deja de servir y el nuevo funciona
        self.assertEqual(http("GET", f"{self.base}/api/appointments/{self.token}")[0], 404)
        st, det = http("GET", f"{self.base}/api/appointments/{res['token']}")
        self.assertEqual((st, det["inicio"]), (200, nuevo))

    def test_reprogramar_a_un_horario_ocupado(self):
        self.env.book(inicio=to_iso(at(MON, "14:00")), celular="+51900000202")
        st, res = http("POST", f"{self.base}/api/appointments/{self.token}/reschedule", {"inicio": to_iso(at(MON, "14:00"))})
        self.assertEqual(st, 409)
        self.assertEqual(res["error"]["code"], "horario_no_disponible")

    def test_reprogramar_90_min_solapando_su_propio_horario(self):
        d = self.env.book("Corte + ritual de barba", inicio=to_iso(at(MON, "09:00")), celular="+51900000203")
        res = self.env.booking.reschedule(d["token"], to_iso(at(MON, "09:50")))
        self.assertEqual(res["fin"], to_iso(at(MON, "11:20")))

    def test_rechazo_fuera_del_plazo(self):
        self.env.clock.current = at(MON, "09:30")  # faltan 2 h 50 min (< 3 h)
        for action, body in (("cancel", {}), ("reschedule", {"inicio": to_iso(at(MON, "15:40"))})):
            st, res = http("POST", f"{self.base}/api/appointments/{self.token}/{action}", body)
            self.assertEqual(st, 409, action)
            self.assertEqual(res["error"]["code"], "fuera_de_plazo")
            self.assertIn("3 horas antes", res["error"]["message"])
        st, det = http("GET", f"{self.base}/api/appointments/{self.token}")
        self.assertEqual((st, det["estado"], det["puede_modificar"]), (200, "reservada", False))

    def test_justo_en_el_limite_si_se_puede(self):
        self.env.clock.current = at(MON, "09:20")  # exactamente 3 h antes
        self.assertEqual(http("POST", f"{self.base}/api/appointments/{self.token}/cancel", {})[0], 200)

    def test_plazo_configurable(self):
        self.env.settings.negocio["reglas"]["cancelacion_horas_antes"] = 1
        try:
            self.env.clock.current = at(MON, "10:30")
            self.assertEqual(http("POST", f"{self.base}/api/appointments/{self.token}/cancel", {})[0], 200)
        finally:
            self.env.settings.negocio["reglas"]["cancelacion_horas_antes"] = 3

    def test_enlace_alterado_o_vencido(self):
        alterado = self.token[:-3] + ("AAA" if not self.token.endswith("AAA") else "BBB")
        st, res = http("GET", f"{self.base}/api/appointments/{alterado}")
        self.assertEqual((st, res["error"]["code"]), (404, "enlace_invalido"))
        self.env.clock.current = at(MON, "12:21")  # la cita ya empezó: el token venció
        st, res = http("GET", f"{self.base}/api/appointments/{self.token}")
        self.assertEqual(st, 404)
        self.assertIn("venció", res["error"]["message"])

    def test_pagina_de_gestion(self):
        resp = urllib.request.urlopen(f"{self.base}/gestionar?t={self.token}")
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.headers["Referrer-Policy"], "no-referrer")


class AdminPanelTest(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.base = self.env.start_server()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))

    def tearDown(self):
        self.env.close()

    def login(self):
        st, res = http("POST", f"{self.base}/api/admin/login", {"usuario": "marco", "clave": "demo1234"}, opener=self.opener)
        self.assertEqual(st, 200, res)

    def test_requiere_login(self):
        for method, path, body in [("GET", "/api/admin/agenda?date=2027-01-04", None),
                                   ("POST", "/api/admin/blocks", {}),
                                   ("POST", "/api/admin/appointments/1/attendance", {"asistio": True})]:
            self.assertEqual(http(method, self.base + path, body)[0], 401, path)
        st, _ = http("POST", f"{self.base}/api/admin/login", {"usuario": "marco", "clave": "mala"})
        self.assertEqual(st, 401)

    def test_cookie_de_sesion_segura(self):
        req = urllib.request.Request(f"{self.base}/api/admin/login", method="POST",
                                     data=b'{"usuario":"marco","clave":"demo1234"}',
                                     headers={"Content-Type": "application/json"})
        cookie = urllib.request.urlopen(req).headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)

    def test_agenda_asistencia_y_bloqueos(self):
        self.login()
        d = self.env.book(inicio=to_iso(at(MON, "09:50")))
        self.env.calendar.add_manual_event(self.env.cal_id, at(MON, "16:00"), at(MON, "17:00"), "Dentista")
        st, ag = http("GET", f"{self.base}/api/admin/agenda?date={MON}", opener=self.opener)
        self.assertEqual(st, 200)
        self.assertEqual([c["id"] for c in ag["citas"]], [d["id"]])
        self.assertEqual(len(ag["eventos_calendario"]), 1)  # el evento propio de la cita no se repite
        self.assertEqual(ag["cupos_del_dia"], 14)
        # marcar asistencia de una cita futura no se permite
        st, _ = http("POST", f"{self.base}/api/admin/appointments/{d['id']}/attendance", {"asistio": True}, opener=self.opener)
        self.assertEqual(st, 409)
        self.env.clock.current = at(MON, "11:00")
        st, res = http("POST", f"{self.base}/api/admin/appointments/{d['id']}/attendance", {"asistio": False}, opener=self.opener)
        self.assertEqual((st, res["estado"]), (200, "no_asistio"))
        st, res = http("POST", f"{self.base}/api/admin/appointments/{d['id']}/attendance", {"asistio": "si"}, opener=self.opener)
        self.assertEqual(st, 400)
        # bloquear horario
        st, b = http("POST", f"{self.base}/api/admin/blocks", {"inicio": to_iso(at(MON, "13:00")),
                                                               "fin": to_iso(at(MON, "14:00")), "motivo": "Almuerzo"},
                     opener=self.opener)
        self.assertEqual(st, 201)
        libres = [h["hora"] for h in http("GET", f"{self.base}/api/availability?service_id=1&date={MON}")[1]["horarios"]]
        self.assertNotIn("1:10 p. m.", libres)
        st, _ = http("DELETE", f"{self.base}/api/admin/blocks/{b['id']}", opener=self.opener)
        self.assertEqual(st, 200)
        libres = [h["hora"] for h in http("GET", f"{self.base}/api/availability?service_id=1&date={MON}")[1]["horarios"]]
        self.assertIn("1:10 p. m.", libres)

    def test_evento_manual_de_demo_desde_el_panel(self):
        self.login()
        st, _ = http("POST", f"{self.base}/api/admin/demo/calendar-event",
                     {"inicio": to_iso(at(MON, "09:00")), "fin": to_iso(at(MON, "09:45")), "titulo": "x"}, opener=self.opener)
        self.assertEqual(st, 201)
        self.assertNotIn(to_iso(at(MON, "09:00")),
                         [h["inicio"] for h in http("GET", f"{self.base}/api/availability?service_id=1&date={MON}")[1]["horarios"]])

    def test_limite_de_intentos_de_login(self):
        codes = [http("POST", f"{self.base}/api/admin/login", {"usuario": "x", "clave": "y"})[0] for _ in range(6)]
        self.assertEqual(codes[:5], [401] * 5)
        self.assertEqual(codes[5], 429)

    def test_panel_y_bitacora_enmascaran_celulares(self):
        self.login()
        self.env.book(inicio=to_iso(at(MON, "09:50")), celular="+51912345678")
        st, log = http("GET", f"{self.base}/api/admin/bitacora", opener=self.opener)
        self.assertEqual(st, 200)
        self.assertTrue(log["mensajes"])
        self.assertNotIn("912345678", str(log["mensajes"][0]["destino"]))


# ---------------------------------------------------------------- proveedor Google (con servicio simulado)

class _Exec:
    def __init__(self, result):
        self.result = result

    def execute(self):
        return self.result


class FakeGoogleService:
    """Imita la forma del cliente googleapiclient para comprobar qué se envía a Google."""

    def __init__(self):
        self.calls = []
        self.busy = []

    def freebusy(self):
        svc = self

        class FB:
            def query(self, body):
                svc.calls.append(("freebusy", body))
                cid = body["items"][0]["id"]
                return _Exec({"calendars": {cid: {"busy": svc.busy}}})
        return FB()

    def events(self):
        svc = self

        class Ev:
            def insert(self, calendarId, body):
                svc.calls.append(("insert", calendarId, body))
                return _Exec({"id": "g-123"})

            def patch(self, calendarId, eventId, body):
                svc.calls.append(("patch", calendarId, eventId, body))
                return _Exec({})

            def delete(self, calendarId, eventId):
                svc.calls.append(("delete", calendarId, eventId))
                return _Exec({})
        return Ev()


class GoogleProviderTest(unittest.TestCase):
    def test_mapeo_de_eventos_y_free_busy(self):
        svc = FakeGoogleService()
        g = GoogleCalendar(service=svc)
        svc.busy = [{"start": "2027-01-04T17:00:00Z", "end": "2027-01-04T18:00:00Z"}]
        busy = g.free_busy("cal@x", at(MON, "00:00"), at(MON + timedelta(days=1), "00:00"))
        self.assertEqual(busy, [(at(MON, "12:00"), at(MON, "13:00"))])  # convertido a hora de Lima
        self.assertEqual(svc.calls[0][1]["timeZone"], "America/Lima")
        eid = g.create_event("cal@x", at(MON, "09:00"), at(MON, "09:45"), "Corte clásico - Ana", "Celular: +519...", 7)
        self.assertEqual(eid, "g-123")
        body = svc.calls[1][2]
        self.assertEqual(body["summary"], "Corte clásico - Ana")
        self.assertEqual(body["extendedProperties"]["private"]["booking_id"], "7")
        self.assertEqual(body["start"]["dateTime"], "2027-01-04T09:00:00-05:00")
        g.update_event("cal@x", "g-123", at(MON, "10:00"), at(MON, "10:45"))
        g.delete_event("cal@x", "g-123")
        self.assertEqual([c[0] for c in svc.calls], ["freebusy", "insert", "patch", "delete"])

    def test_reserva_completa_con_proveedor_google_simulado(self):
        svc = FakeGoogleService()
        env = Env()
        try:
            env.booking.calendar = GoogleCalendar(service=svc)
            svc.busy = [{"start": to_iso(at(MON, "09:00")), "end": to_iso(at(MON, "09:45"))}]  # evento manual
            sid = env.service_id("Corte clásico")
            libres = env.booking.availability(sid, MON)
            self.assertNotIn(at(MON, "09:00"), libres)
            d = env.book(inicio=to_iso(at(MON, "09:50")))
            self.assertEqual(d["google_event_id"], "g-123")
            self.assertEqual(parse_iso(d["inicio"]), at(MON, "09:50"))
        finally:
            env.close()


if __name__ == "__main__":
    unittest.main()


class KeepAliveTest(unittest.TestCase):
    """Regresión: un error antes de leer el cuerpo no debe contaminar la siguiente solicitud."""

    def test_error_temprano_no_contamina_la_conexion(self):
        import http.client
        env = Env()
        try:
            env.start_server()
            conn = http.client.HTTPConnection("127.0.0.1", env.httpd.server_address[1], timeout=5)
            body = b'{"service_id": 1}'
            conn.request("POST", "/api/appointments", body=body,
                         headers={"Content-Type": "application/json", "Origin": "https://otro.example"})
            r1 = conn.getresponse(); r1.read()
            self.assertEqual(r1.status, 403)
            conn.request("GET", "/api/services")
            r2 = conn.getresponse()
            self.assertEqual(r2.status, 200)
            self.assertIn(b"servicios", r2.read())
            # cuerpo enviado en bloques (chunked)
            conn.request("POST", "/api/chat/message", body=iter([b'{"celular": "900000101", ', b'"texto": "hola"}']),
                         headers={"Content-Type": "application/json"}, encode_chunked=True)
            r3 = conn.getresponse(); r3.read()
            self.assertEqual(r3.status, 200)  # el cuerpo de la 1.ª solicitud no se reutiliza
            # dos POST seguidos en la misma conexión usan cada uno su propio cuerpo
            conn.request("POST", "/api/chat/message", body=b'{"celular": "900000102", "texto": "menu"}',
                         headers={"Content-Type": "application/json"})
            r4 = conn.getresponse()
            self.assertEqual(r4.status, 200)
            self.assertIn("Reservar cita", r4.read().decode())
            conn.close()
        finally:
            env.close()
