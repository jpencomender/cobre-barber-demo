"""Pruebas unitarias del cálculo de disponibilidad (funciones puras)."""
import unittest
from datetime import date, datetime, time, timedelta

from app import availability as av
from app.timeutil import LIMA, at

HOURS = {
    0: av.DayHours(time(9, 0), time(19, 50)),
    **{d: av.DayHours(time(9, 30), time(19, 30)) for d in range(1, 6)},
    6: av.DayHours(None, None, cerrado=True),
}
RULES = av.Rules()
MON = date(2027, 1, 4)
TUE = date(2027, 1, 5)
SUN = date(2027, 1, 3)
NOW = datetime(2027, 1, 3, 20, 0, tzinfo=LIMA)  # domingo en la noche


def hhmm(slots):
    return [s.strftime("%H:%M") for s in slots]


class DaySlotsTest(unittest.TestCase):
    def test_lunes_tiene_14_cupos_cada_50_min(self):
        slots = av.day_slots(MON, HOURS, RULES)
        self.assertEqual(len(slots), 14)
        self.assertEqual(hhmm(slots)[:3], ["09:00", "09:50", "10:40"])
        self.assertEqual(hhmm(slots)[-1], "19:50")

    def test_martes_a_sabado_tienen_13_cupos(self):
        for offset in range(5):
            slots = av.day_slots(TUE + timedelta(days=offset), HOURS, RULES)
            self.assertEqual(len(slots), 13)
            self.assertEqual(hhmm(slots)[0], "09:30")
            self.assertEqual(hhmm(slots)[-1], "19:30")

    def test_domingo_cerrado(self):
        self.assertEqual(av.day_slots(SUN, HOURS, RULES), [])
        self.assertEqual(av.available_starts(SUN, 1, HOURS, [], NOW - timedelta(days=1), RULES), [])

    def test_capacidad_semanal_79_cupos(self):
        total = sum(len(av.day_slots(MON + timedelta(days=i), HOURS, RULES)) for i in range(7))
        self.assertEqual(total, 79)


class MarginTest(unittest.TestCase):
    def test_evento_en_el_margen_de_5_min_no_bloquea(self):
        busy = [(at(MON, "09:45"), at(MON, "09:50"))]
        self.assertEqual(hhmm(av.available_starts(MON, 1, HOURS, busy, NOW, RULES))[:2], ["09:00", "09:50"])

    def test_evento_que_pisa_el_servicio_bloquea(self):
        busy = [(at(MON, "09:44"), at(MON, "09:50"))]
        self.assertNotIn("09:00", hhmm(av.available_starts(MON, 1, HOURS, busy, NOW, RULES)))

    def test_evento_que_termina_justo_al_inicio_no_bloquea(self):
        busy = [(at(MON, "09:00"), at(MON, "09:50"))]
        res = hhmm(av.available_starts(MON, 1, HOURS, busy, NOW, RULES))
        self.assertNotIn("09:00", res)
        self.assertIn("09:50", res)


class NinetyMinutesTest(unittest.TestCase):
    def test_servicio_de_2_cupos_necesita_dos_consecutivos(self):
        busy = [(at(MON, "10:40"), at(MON, "11:25"))]  # ocupa el tercer cupo
        res = hhmm(av.available_starts(MON, 2, HOURS, busy, NOW, RULES))
        self.assertIn("09:00", res)       # 9:00 + 9:50 libres
        self.assertNotIn("09:50", res)    # 9:50 + 10:40 (ocupado)
        self.assertNotIn("10:40", res)
        self.assertIn("11:30", res)

    def test_ultimo_cupo_del_dia_no_sirve_para_90_min(self):
        res = hhmm(av.available_starts(MON, 2, HOURS, [], NOW, RULES))
        self.assertEqual(len(res), 13)
        self.assertNotIn("19:50", res)
        self.assertIn("19:00", res)

    def test_reserva_de_90_min_bloquea_dos_cupos(self):
        start = at(MON, "09:00")
        busy = [(start, av.appointment_end(start, 90))]
        res = hhmm(av.available_starts(MON, 1, HOURS, busy, NOW, RULES))
        self.assertNotIn("09:00", res)
        self.assertNotIn("09:50", res)
        self.assertIn("10:40", res)


class ExternalEventsAndDayChangeTest(unittest.TestCase):
    def test_evento_externo_bloquea_los_cupos_que_cruza(self):
        busy = [(at(MON, "12:00"), at(MON, "13:00"))]
        res = hhmm(av.available_starts(MON, 1, HOURS, busy, NOW, RULES))
        self.assertNotIn("11:30", res)   # 11:30-12:15 se cruza
        self.assertNotIn("12:20", res)   # 12:20-13:05 se cruza
        self.assertIn("13:10", res)

    def test_evento_que_cruza_la_medianoche(self):
        busy = [(at(SUN, "23:00"), at(MON, "09:30"))]
        res = hhmm(av.available_starts(MON, 1, HOURS, busy, NOW, RULES))
        self.assertNotIn("09:00", res)
        self.assertIn("09:50", res)

    def test_eventos_de_otro_dia_no_afectan(self):
        busy = [(at(TUE, "09:00"), at(TUE, "20:00"))]
        self.assertEqual(len(av.available_starts(MON, 1, HOURS, busy, NOW, RULES)), 14)

    def test_anticipacion_minima_de_2_horas(self):
        now = at(MON, "08:00")
        res = hhmm(av.available_starts(MON, 1, HOURS, [], now, RULES))
        self.assertEqual(res[0], "10:40")  # 9:00 y 9:50 están a menos de 2 h

    def test_anticipacion_minima_cruza_el_cambio_de_dia(self):
        now = datetime(2027, 1, 4, 23, 30, tzinfo=LIMA)  # lunes 23:30
        self.assertEqual(av.available_starts(MON, 1, HOURS, [], now, RULES), [])
        self.assertEqual(hhmm(av.available_starts(TUE, 1, HOURS, [], now, RULES))[0], "09:30")

    def test_anticipacion_maxima_de_30_dias(self):
        lejos = MON + timedelta(days=35)
        self.assertEqual(av.available_starts(lejos, 1, HOURS, [], NOW, RULES), [])
        cerca = MON + timedelta(days=28)
        self.assertTrue(av.available_starts(cerca, 1, HOURS, [], NOW, RULES))


if __name__ == "__main__":
    unittest.main()
