"""Recordatorios de cita (24 h y 2 h) y mensaje de re-corte (sección 7.3 del brief).

Cada envío se registra en `reminders_log`. El índice único (appointment_id, tipo) garantiza
que cada recordatorio se envíe una sola vez aunque el proceso corra dos veces a la vez:
primero se "reserva" la fila con INSERT OR IGNORE y solo quien la insertó envía el mensaje.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from .messaging import mask_phone
from .templates import first_name
from .timeutil import fmt_fecha, fmt_hora, parse_iso, to_iso

log = logging.getLogger("cobre.recordatorios")

PROMO_DESDE_HORA = 9   # el re-corte (mensaje promocional) solo se envía de 9:00
PROMO_HASTA_HORA = 20  # a 20:00, hora de Lima


class ReminderService:
    def __init__(self, ctx):
        self.ctx = ctx

    @property
    def reglas(self) -> dict:
        return self.ctx.settings.reglas

    def run(self) -> list[dict]:
        now = self.ctx.clock.now()
        sent = []
        sent += self._appointment_reminders(now)
        sent += self._recorte(now)
        return sent

    # ------------------------------------------------------------ utilidades
    def _claim(self, appointment_id: int, client_id: int, tipo: str, now) -> int | None:
        cur = self.ctx.db.conn().execute(
            "INSERT OR IGNORE INTO reminders_log (appointment_id, client_id, tipo, canal, estado, enviado_en) "
            "VALUES (?,?,?,?, 'pendiente', ?)",
            (appointment_id, client_id, tipo, getattr(self.ctx.messenger, "canal", "demo"), to_iso(now)))
        return cur.lastrowid if cur.rowcount else None

    def _send(self, log_id: int, celular: str, plantilla: str, variables: dict) -> bool:
        conn = self.ctx.db.conn()
        try:
            self.ctx.messenger.send_template(celular, plantilla, variables)
        except Exception as exc:  # el fallo queda registrado; no se reintenta en automático
            conn.execute("UPDATE reminders_log SET estado = 'fallido', detalle = ? WHERE id = ?",
                         (exc.__class__.__name__, log_id))
            log.warning("Fallo al enviar %s a %s", plantilla, mask_phone(celular))
            return False
        conn.execute("UPDATE reminders_log SET estado = 'enviado' WHERE id = ?", (log_id,))
        return True

    def _set_chat_state(self, celular: str, estado: str, datos: dict) -> None:
        if self.ctx.chat is not None:
            self.ctx.chat.set_state(celular, estado, datos)

    # ------------------------------------------------------------ recordatorios de cita
    def _appointment_reminders(self, now) -> list[dict]:
        conn = self.ctx.db.conn()
        rows = conn.execute(
            "SELECT a.id, a.inicio, a.creado_en, a.client_id, s.nombre AS servicio, c.nombre, c.celular "
            "FROM appointments a JOIN clients c ON c.id = a.client_id JOIN services s ON s.id = a.service_id "
            "WHERE a.estado = 'reservada' AND a.inicio > ? AND a.inicio <= ? "
            "AND c.consentimiento_contacto = 1 AND c.baja_recordatorios = 0",
            (to_iso(now), to_iso(now + timedelta(hours=24)))).fetchall()
        sent = []
        negocio = self.ctx.settings.negocio
        for r in rows:
            inicio = parse_iso(r["inicio"])
            falta = inicio - now
            creada_con = inicio - parse_iso(r["creado_en"])
            if falta > timedelta(hours=2):
                # 24 h antes: la cita es "mañana" y se reservó con más de 24 h de anticipación
                # (si se reservó para dentro de unas horas, la confirmación ya cumple ese papel).
                if inicio.date() != now.date() + timedelta(days=1) or creada_con <= timedelta(hours=24):
                    continue
                tipo, plantilla = "24h", "recordatorio_24h"
                variables = {"nombre": first_name(r["nombre"]), "fecha": fmt_fecha(inicio),
                             "hora": fmt_hora(inicio), "servicio": r["servicio"]}
            else:
                if not self.reglas.get("recordatorio_2h", True):
                    continue
                tipo, plantilla = "2h", "recordatorio_2h"
                variables = {"nombre": first_name(r["nombre"]), "negocio": negocio["nombre"],
                             "hora": fmt_hora(inicio), "direccion": negocio["direccion"]}
            log_id = self._claim(r["id"], r["client_id"], tipo, now)
            if log_id is None:
                continue  # ya enviado
            if self._send(log_id, r["celular"], plantilla, variables):
                if tipo == "24h":
                    self._set_chat_state(r["celular"], "resp_24h", {"cita_id": r["id"]})
                sent.append({"tipo": tipo, "appointment_id": r["id"], "celular": mask_phone(r["celular"])})
        return sent

    # ------------------------------------------------------------ re-corte
    def _recorte(self, now) -> list[dict]:
        if not (PROMO_DESDE_HORA <= now.hour < PROMO_HASTA_HORA):
            return []
        conn = self.ctx.db.conn()
        dias = int(self.reglas["recorte_dias"])
        promo = int(self.reglas["promo_cada_dias"])
        limite_visita = to_iso(now - timedelta(days=dias))
        rows = conn.execute(
            """
            SELECT c.id AS client_id, c.nombre, c.celular, a.id AS appointment_id, a.inicio
            FROM clients c
            JOIN appointments a ON a.id = (
                SELECT a2.id FROM appointments a2
                WHERE a2.client_id = c.id AND a2.fin <= ?
                  AND (a2.estado = 'asistio' OR a2.estado = 'reservada')
                ORDER BY a2.inicio DESC LIMIT 1)
            WHERE c.consentimiento_contacto = 1 AND c.baja_recordatorios = 0
              AND a.inicio <= ?
              AND NOT EXISTS (SELECT 1 FROM appointments f WHERE f.client_id = c.id
                              AND f.estado = 'reservada' AND f.inicio > ?)
              AND NOT EXISTS (SELECT 1 FROM reminders_log l WHERE l.client_id = c.id
                              AND l.tipo = 'recorte' AND l.enviado_en >= ?)
            """,
            (to_iso(now), limite_visita, to_iso(now), to_iso(now - timedelta(days=promo)))).fetchall()
        sent = []
        for r in rows:
            log_id = self._claim(r["appointment_id"], r["client_id"], "recorte", now)
            if log_id is None:
                continue  # ya se envió re-corte por esta última visita
            transcurridos = (now.date() - parse_iso(r["inicio"]).date()).days
            if self._send(log_id, r["celular"], "recorte",
                          {"nombre": first_name(r["nombre"]), "dias": transcurridos}):
                self._set_chat_state(r["celular"], "resp_recorte", {})
                sent.append({"tipo": "recorte", "client_id": r["client_id"], "celular": mask_phone(r["celular"])})
        return sent
