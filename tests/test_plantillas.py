"""Texto de las plantillas: la hora en formato "p. m." no deja doble punto."""
import unittest

from app.templates import render


class PuntoFinalTest(unittest.TestCase):
    def test_sin_doble_punto(self):
        txt = render("confirmacion_reserva", nombre="Ana", negocio="Cobre Barber Studio",
                     servicio="Corte clásico", fecha="lunes 14 de diciembre", hora="7:50 p. m.",
                     enlace="https://x.test/g")
        self.assertIn("a las 7:50 p. m. ", txt)
        self.assertNotIn("m..", txt)
        txt = render("recordatorio_2h", nombre="Ana", negocio="Cobre", hora="9:30 a. m.", direccion="Av. Ejemplo 123")
        self.assertIn("a las 9:30 a. m. Te esperamos", txt)


if __name__ == "__main__":
    unittest.main()
