"""Fase 4: CA-06 (el bot reserva de principio a fin y deriva tras dos mensajes no entendidos)."""
import unittest
from datetime import date

from app.chatbot import norm, pick
from app.timeutil import at, to_iso
from tests.helpers import Env, http

MON = date(2027, 1, 4)
CEL = "+51900000301"


class ChatHttp:
    def __init__(self, base, cel=CEL):
        self.base, self.cel = base, cel

    def say(self, texto):
        st, res = http("POST", f"{self.base}/api/chat/message", {"celular": self.cel, "texto": texto})
        assert st == 200, res
        return res["respuestas"]

    @staticmethod
    def text(replies):
        return "\n".join(r["texto"] for r in replies)

    @staticmethod
    def options(replies):
        return [o for r in replies for o in r["opciones"]]


class CA06ChatE2ETest(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.base = self.env.start_server()
        self.chat = ChatHttp(self.base)

    def tearDown(self):
        self.env.close()

    def test_reserva_completa_por_chat_cliente_nuevo(self):
        r = self.chat.say("Hola")
        self.assertIn("Cobre Barber Studio", ChatHttp.text(r))
        self.assertEqual(ChatHttp.options(r)[0], "Reservar cita")
        r = self.chat.say("1")
        self.assertIn("Corte clásico · S/ 45", ChatHttp.options(r))
        r = self.chat.say("Corte clásico · S/ 45")  # botón de respuesta rápida
        dias = ChatHttp.options(r)
        self.assertTrue(dias[0].startswith("Lun 4 ene"), dias)
        r = self.chat.say("1")
        horas = ChatHttp.options(r)
        self.assertEqual(horas[0], "9:00 a. m.")
        self.assertIn("Ver más horarios", horas)
        self.assertEqual(len([h for h in horas if "m." in h]), 8)  # lista corta
        r = self.chat.say("9:50")  # también entiende la hora escrita
        self.assertIn("nombre", ChatHttp.text(r))
        r = self.chat.say("Pedro Muñoz")
        self.assertIn("a nombre de Pedro", ChatHttp.text(r))
        self.assertIn("BAJA", ChatHttp.text(r))  # aviso de consentimiento para cliente nuevo
        r = self.chat.say("Confirmar")
        texto = ChatHttp.text(r)
        self.assertIn("Hola Pedro, tu cita en Cobre Barber Studio está confirmada", texto)
        self.assertIn("/gestionar?t=", texto)
        row = self.env.ctx.db.conn().execute(
            "SELECT a.canal, a.inicio, c.nombre, c.consentimiento_contacto FROM appointments a "
            "JOIN clients c ON c.id = a.client_id").fetchone()
        self.assertEqual((row["canal"], row["inicio"], row["nombre"], row["consentimiento_contacto"]),
                         ("chat", to_iso(at(MON, "09:50")), "Pedro Muñoz", 1))
        st, av = http("GET", f"{self.base}/api/availability?service_id=1&date={MON}")
        self.assertNotIn(to_iso(at(MON, "09:50")), [h["inicio"] for h in av["horarios"]])

    def test_deriva_a_una_persona_tras_dos_mensajes_no_entendidos(self):
        self.chat.say("hola")
        r = self.chat.say("asdfgh")
        self.assertIn("no te entendí", ChatHttp.text(r))
        r = self.chat.say("qwerty zxc")
        self.assertIn("Te comunico con Marco", ChatHttp.text(r))
        conn = self.env.ctx.db.conn()
        der = conn.execute("SELECT celular, motivo FROM derivaciones").fetchone()
        self.assertEqual(der["celular"], CEL)
        aviso = conn.execute("SELECT destino, plantilla, texto FROM mensajes WHERE plantilla = 'aviso_barbero'").fetchone()
        self.assertEqual(aviso["destino"], "+51900000000")  # el barbero recibe el aviso
        r = self.chat.say("hola?")
        self.assertIn("ya fue avisado", ChatHttp.text(r))
        r = self.chat.say("menú")
        self.assertEqual(ChatHttp.options(r)[0], "Reservar cita")

    def test_un_mensaje_entendido_reinicia_el_contador(self):
        self.chat.say("hola")
        self.chat.say("xxxx")
        self.chat.say("2")       # entendido: precios
        r = self.chat.say("yyyy")  # primer fallo de nuevo
        self.assertIn("no te entendí", ChatHttp.text(r))
        self.assertEqual(self.env.ctx.db.conn().execute("SELECT COUNT(*) FROM derivaciones").fetchone()[0], 0)

    def test_pedir_una_persona_en_cualquier_momento(self):
        self.chat.say("hola")
        self.chat.say("1")
        r = self.chat.say("quiero hablar con una persona")
        self.assertIn("Te comunico", ChatHttp.text(r))

    def test_menu_en_cualquier_momento(self):
        self.chat.say("hola")
        self.chat.say("1")
        r = self.chat.say("MENÚ")
        self.assertEqual(ChatHttp.options(r), ["Reservar cita", "Servicios y precios", "Horarios y ubicación",
                                               "Cambiar o cancelar", "Hablar con una persona"])

    def test_preguntas_frecuentes_salen_de_la_configuracion(self):
        t = ChatHttp.text(self.chat.say("¿cuánto cuesta el corte?"))
        self.assertIn("Corte + ritual de barba (90 min): S/ 85", t)
        t = ChatHttp.text(self.chat.say("dónde están?"))
        self.assertIn("Av. Ejemplo 123", t)
        self.assertIn("domingo cerrado", t)
        t = ChatHttp.text(self.chat.say("aceptan yape?"))
        self.assertIn("yape", t.lower())

    def test_cliente_conocido_no_repite_nombre(self):
        self.env.book(inicio=to_iso(at(MON, "15:40")), celular=CEL, nombre="Lucía Prueba")
        for msg in ("hola", "reservar", "1", "2", "1"):  # corte clásico, martes, 9:30
            r = self.chat.say(msg)
        self.assertIn("a nombre de Lucía", ChatHttp.text(r))
        self.assertNotIn("BAJA", ChatHttp.text(r))
        r = self.chat.say("si")
        self.assertIn("está confirmada", ChatHttp.text(r))

    def test_horario_ocupado_mientras_se_conversa(self):
        for msg in ("hola", "1", "1", "1", "1", "Ana Prueba"):
            self.chat.say(msg)
        self.env.book(inicio=to_iso(at(MON, "09:00")), celular="+51900000999")  # otro cliente gana el cupo
        r = self.chat.say("Confirmar")
        self.assertIn("se acaba de ocupar", ChatHttp.text(r))
        self.assertNotIn("9:00 a. m.", ChatHttp.options(r))

    def test_ritual_de_90_min_por_chat(self):
        for msg in ("hola", "1", "4", "1"):
            r = self.chat.say(msg)
        self.assertNotIn("7:50 p. m.", ChatHttp.options(r))


class ChatGestionTest(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.base = self.env.start_server()
        self.chat = ChatHttp(self.base)
        self.cita = self.env.book(inicio=to_iso(at(MON, "12:20")), celular=CEL, nombre="Rosa Prueba")

    def tearDown(self):
        self.env.close()

    def test_cancelar_por_chat(self):
        self.chat.say("hola")
        r = self.chat.say("4")
        self.assertEqual(ChatHttp.options(r)[0], "Corte clásico · lunes 4 de enero, 12:20 p. m.")
        self.chat.say("1")
        r = self.chat.say("Cancelar la cita")
        self.assertIn("¿Seguro", ChatHttp.text(r))
        r = self.chat.say("Sí, cancelar")
        self.assertIn("Listo Rosa, tu cita del lunes 4 de enero a las 12:20 p. m. fue cancelada", ChatHttp.text(r))
        estado = self.env.ctx.db.conn().execute("SELECT estado FROM appointments").fetchone()[0]
        self.assertEqual(estado, "cancelada")

    def test_reprogramar_por_chat(self):
        for msg in ("hola", "cambiar mi cita", "1", "Reprogramar", "2"):  # martes
            r = self.chat.say(msg)
        self.assertEqual(ChatHttp.options(r)[0], "9:30 a. m.")
        r = self.chat.say("1")
        self.assertIn("¿Cambio tu cita", ChatHttp.text(r))
        r = self.chat.say("Sí, cambiar")
        self.assertIn("Cambio hecho", ChatHttp.text(r))
        inicio = self.env.ctx.db.conn().execute("SELECT inicio FROM appointments").fetchone()[0]
        self.assertEqual(inicio, "2027-01-05T09:30:00-05:00")

    def test_fuera_de_plazo_ofrece_persona(self):
        self.env.clock.current = at(MON, "10:00")
        for msg in ("hola", "4", "1"):
            r = self.chat.say(msg)
        self.assertIn("menos de 3 horas", ChatHttp.text(r))
        r = self.chat.say("1")
        self.assertIn("Te comunico", ChatHttp.text(r))

    def test_sin_citas(self):
        other = ChatHttp(self.base, "+51900000302")
        other.say("hola")
        r = other.say("4")
        self.assertIn("No encuentro citas futuras", ChatHttp.text(r))

    def test_baja_y_alta(self):
        self.chat.say("BAJA")
        conn = self.env.ctx.db.conn()
        self.assertEqual(conn.execute("SELECT baja_recordatorios FROM clients").fetchone()[0], 1)
        self.chat.say("alta")
        self.assertEqual(conn.execute("SELECT baja_recordatorios FROM clients").fetchone()[0], 0)


class ChatUnitTest(unittest.TestCase):
    def test_pick(self):
        opts = ["Reservar cita", "Servicios y precios", "Horarios y ubicación"]
        self.assertEqual(pick("2", opts), 1)
        self.assertEqual(pick(norm("Horarios y ubicación"), opts), 2)
        self.assertEqual(pick("precios", opts), 1)
        self.assertIsNone(pick("9", opts))
        self.assertIsNone(pick("y", opts))

    def test_simulador_solo_en_modo_demo(self):
        env = Env(demo_mode=False)
        try:
            base = env.start_server()
            self.assertEqual(http("POST", f"{base}/api/chat/message", {"celular": CEL, "texto": "hola"})[0], 404)
            self.assertEqual(http("GET", f"{base}/api/chat/outbox?celular={CEL}")[0], 404)
        finally:
            env.close()

    def test_celular_invalido(self):
        env = Env()
        try:
            base = env.start_server()
            st, res = http("POST", f"{base}/api/chat/message", {"celular": "123", "texto": "hola"})
            self.assertEqual(st, 400)
        finally:
            env.close()


if __name__ == "__main__":
    unittest.main()
