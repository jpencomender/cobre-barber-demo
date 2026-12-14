"""Fase 6 (opcional): adaptador WhatsApp Cloud API con transporte simulado (sin llamadas reales)."""
import hashlib
import hmac
import json
import unittest
import urllib.request
from datetime import date, datetime, timedelta

from app.timeutil import LIMA, at, to_iso
from app.whatsapp import WhatsAppAdapter, WhatsAppMessenger, verify_signature
from tests.helpers import Env, http

SECRET = "secreto-de-app-de-prueba"
MON = date(2027, 1, 4)


def signed(body: dict) -> tuple[bytes, str]:
    raw = json.dumps(body).encode()
    return raw, "sha256=" + hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()


def inbound(wa_id: str, text: str) -> dict:
    return {"object": "whatsapp_business_account", "entry": [{"changes": [{"value": {
        "messaging_product": "whatsapp", "messages": [{"from": wa_id, "type": "text", "text": {"body": text}}]}}]}]}


class WhatsAppTest(unittest.TestCase):
    def setUp(self):
        self.env = Env(whatsapp_enabled=True, whatsapp_app_secret=SECRET, whatsapp_verify_token="verifica-123",
                       demo_mode=False)
        self.sent = []
        wa = WhatsAppMessenger(self.env.ctx.db.conn, self.env.clock, self.env.settings, transport=self.sent.append)
        self.env.ctx.messenger = wa
        self.env.booking.messenger = wa
        self.env.ctx.whatsapp = WhatsAppAdapter(self.env.ctx)
        self.base = self.env.start_server()

    def tearDown(self):
        self.env.close()

    def post_webhook(self, body, signature=None):
        raw, sig = signed(body)
        req = urllib.request.Request(f"{self.base}/webhook/whatsapp", data=raw, method="POST", headers={
            "Content-Type": "application/json", "X-Hub-Signature-256": signature if signature is not None else sig})
        try:
            return urllib.request.urlopen(req).status
        except urllib.error.HTTPError as e:
            return e.code

    def test_verificacion_de_suscripcion(self):
        st, body = http("GET", f"{self.base}/webhook/whatsapp?hub.mode=subscribe&hub.verify_token=verifica-123&hub.challenge=777")
        self.assertEqual((st, str(body)), (200, "777"))
        st, _ = http("GET", f"{self.base}/webhook/whatsapp?hub.mode=subscribe&hub.verify_token=otro&hub.challenge=777")
        self.assertEqual(st, 403)

    def test_firma(self):
        raw, sig = signed({"a": 1})
        self.assertTrue(verify_signature(raw, sig, SECRET))
        self.assertFalse(verify_signature(raw + b" ", sig, SECRET))
        self.assertFalse(verify_signature(raw, sig, ""))
        self.assertFalse(verify_signature(raw, "sha1=abc", SECRET))

    def test_webhook_con_firma_invalida_se_rechaza(self):
        self.assertEqual(self.post_webhook(inbound("51900000501", "hola"), signature="sha256=00"), 403)
        self.assertEqual(self.sent, [])

    def test_mensaje_entrante_pasa_por_el_mismo_bot(self):
        self.assertEqual(self.post_webhook(inbound("51900000501", "hola")), 200)
        self.assertEqual(len(self.sent), 1)
        msg = self.sent[0]
        self.assertEqual((msg["to"], msg["type"]), ("51900000501", "text"))
        self.assertIn("1. Reservar cita", msg["text"]["body"])

    def test_boton_interactivo(self):
        body = {"entry": [{"changes": [{"value": {"messages": [{"from": "51900000501", "type": "interactive",
                "interactive": {"type": "button_reply", "button_reply": {"id": "x", "title": "Hola"}}}]}}]}]}
        self.assertEqual(WhatsAppAdapter.extract_messages(body), [("+51900000501", "Hola")])

    def test_ventana_de_24_horas(self):
        cel = "+51900000501"
        self.post_webhook(inbound(cel.lstrip("+"), "hola"))  # abre la ventana
        self.sent.clear()
        d = self.env.book(inicio=to_iso(at(MON, "09:50")), celular=cel)  # confirmación dentro de la ventana
        self.assertEqual(self.sent[-1]["type"], "text")
        self.env.clock.advance(hours=25)                 # fuera de la ventana
        self.env.booking.cancel_by_id(d["id"], enforce_window=False)
        last = self.sent[-1]
        self.assertEqual(last["type"], "template")
        self.assertEqual(last["template"]["name"], "cancelacion")
        params = [p["text"] for p in last["template"]["components"][0]["parameters"]]
        self.assertEqual(params[0], "Ana")

    def test_recordatorios_siempre_como_plantilla(self):
        env_clock = self.env.clock
        env_clock.current = datetime(2027, 1, 2, 10, 0, tzinfo=LIMA)
        cel = "+51900000502"
        self.env.book(inicio=to_iso(at(MON, "10:40")), celular=cel)
        self.post_webhook(inbound(cel.lstrip("+"), "hola"))  # aunque la ventana esté abierta
        env_clock.current = at(date(2027, 1, 3), "11:00")
        self.sent.clear()
        self.env.ctx.reminders.run()
        tpl = [m for m in self.sent if m["type"] == "template"]
        self.assertEqual([m["template"]["name"] for m in tpl], ["recordatorio_24h"])

    def test_simulador_apagado_cuando_whatsapp_esta_activo(self):
        self.assertEqual(http("POST", f"{self.base}/api/chat/message", {"celular": "900000501", "texto": "hola"})[0], 404)


class WhatsAppOffByDefaultTest(unittest.TestCase):
    def test_webhook_no_existe_si_esta_apagado(self):
        env = Env()
        try:
            base = env.start_server()
            self.assertEqual(http("GET", f"{base}/webhook/whatsapp?hub.mode=subscribe")[0], 404)
            self.assertEqual(http("POST", f"{base}/webhook/whatsapp", {"entry": []})[0], 404)
        finally:
            env.close()


if __name__ == "__main__":
    unittest.main()
