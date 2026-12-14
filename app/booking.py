"""Lógica de reservas. La API web, el chatbot y el panel usan este mismo servicio."""
from __future__ import annotations

import logging
import re
import threading
from datetime import date, datetime, timedelta

from . import availability as av
from .calendar_provider import CalendarError
from .db import INTEGRITY_ERRORS
from .templates import first_name
from .timeutil import (day_bounds, fmt_fecha, fmt_fecha_corta, fmt_hora, parse_date,
                       parse_iso, to_iso)
from .tokens import TokenError, management_token, verify_management

log = logging.getLogger("cobre.reservas")


class BookingError(Exception):
    status = 400
    code = "datos_invalidos"

    def __init__(self, message: str, code: str | None = None, status: int | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        if status:
            self.status = status


class NotFound(BookingError):
    status = 404
    code = "no_encontrado"


class SlotUnavailable(BookingError):
    status = 409
    code = "horario_no_disponible"

    def __init__(self, message: str = "Ese horario ya no está disponible. Elige otro, por favor."):
        super().__init__(message)


class OutsideWindow(BookingError):
    status = 409
    code = "fuera_de_plazo"


# ---------------------------------------------------------------- validaciones

def normalize_phone(value) -> str:
    """Celular peruano: 9 dígitos que empiezan con 9. Devuelve +519XXXXXXXX."""
    if not isinstance(value, str):
        raise BookingError("Ingresa tu celular.", "celular_invalido")
    digits = re.sub(r"[\s\-().]", "", value)
    if digits.startswith("+51"):
        digits = digits[3:]
    elif digits.startswith("51") and len(digits) == 11:
        digits = digits[2:]
    if not re.fullmatch(r"9\d{8}", digits):
        raise BookingError("Ingresa un celular peruano de 9 dígitos (ej. 912 345 678).", "celular_invalido")
    return "+51" + digits


def validate_name(value) -> str:
    if not isinstance(value, str):
        raise BookingError("Ingresa tu nombre.", "nombre_invalido")
    name = " ".join(value.split())
    if not (2 <= len(name) <= 60) or not any(c.isalpha() for c in name) \
            or not all(c.isalpha() or c in " .'-" for c in name):
        raise BookingError("Ingresa un nombre válido (solo letras, de 2 a 60 caracteres).", "nombre_invalido")
    return name


def validate_email(value) -> str | None:
    if value in (None, ""):
        return None
    if not isinstance(value, str) or len(value) > 120 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value.strip()):
        raise BookingError("El email no es válido.", "email_invalido")
    return value.strip().lower()


def as_int(value, field: str) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise BookingError(f"El campo {field} no es válido.", "datos_invalidos") from None
    if n <= 0 or n > 10**9:
        raise BookingError(f"El campo {field} no es válido.", "datos_invalidos")
    return n


def as_datetime(value, field: str = "inicio") -> datetime:
    try:
        return parse_iso(value)
    except (TypeError, ValueError):
        raise BookingError(f"El campo {field} no es una fecha válida.", "datos_invalidos") from None


def as_date(value, field: str = "date") -> date:
    try:
        return parse_date(value)
    except (TypeError, ValueError):
        raise BookingError(f"El campo {field} debe tener el formato AAAA-MM-DD.", "datos_invalidos") from None


# ---------------------------------------------------------------- servicio

class BookingService:
    def __init__(self, db, calendar, settings, clock, messenger):
        self.db = db
        self.calendar = calendar
        self.settings = settings
        self.clock = clock
        self.messenger = messenger
        self._lock = threading.Lock()  # serializa reservas dentro del proceso

    # ---- catálogos
    @property
    def rules(self) -> av.Rules:
        r, c = self.settings.reglas, self.settings.cupo
        return av.Rules(servicio_min=c["servicio_min"], margen_min=c["margen_min"],
                        anticipacion_min_horas=r["anticipacion_min_horas"],
                        anticipacion_max_dias=r["anticipacion_max_dias"])

    def hours(self, conn=None) -> dict[int, av.DayHours]:
        conn = conn or self.db.conn()
        return av.hours_from_rows(conn.execute("SELECT * FROM business_hours").fetchall())

    def list_services(self) -> list[dict]:
        rows = self.db.conn().execute(
            "SELECT id, nombre, descripcion, duracion_min, cupos, precio FROM services WHERE activo = 1 ORDER BY id"
        ).fetchall()
        return [dict(r) for r in rows]

    def get_service(self, service_id, conn=None) -> dict:
        conn = conn or self.db.conn()
        row = conn.execute("SELECT * FROM services WHERE id = ? AND activo = 1",
                           (as_int(service_id, "service_id"),)).fetchone()
        if row is None:
            raise NotFound("El servicio no existe.")
        return dict(row)

    def get_barber(self, barber_id=None, conn=None) -> dict:
        conn = conn or self.db.conn()
        if barber_id in (None, ""):
            row = conn.execute("SELECT * FROM barbers WHERE activo = 1 ORDER BY id LIMIT 1").fetchone()
        else:
            row = conn.execute("SELECT * FROM barbers WHERE id = ? AND activo = 1",
                               (as_int(barber_id, "barber_id"),)).fetchone()
        if row is None:
            raise NotFound("El barbero no existe.")
        b = dict(row)
        if self.settings.calendar_provider == "google" and self.settings.google_calendar_id:
            b["google_calendar_id"] = self.settings.google_calendar_id
        return b

    # ---- disponibilidad
    def busy_intervals(self, conn, barber: dict, start: datetime, end: datetime,
                       exclude_appointment_id: int | None = None) -> list[av.Interval]:
        """Ocupado = eventos del calendario (incluye los creados a mano) + citas activas + bloqueos."""
        busy = list(self.calendar.free_busy(barber["google_calendar_id"], start, end))
        if exclude_appointment_id is not None:
            own = conn.execute("SELECT inicio, fin FROM appointments WHERE id = ?",
                               (exclude_appointment_id,)).fetchone()
            if own:
                span = (parse_iso(own["inicio"]), parse_iso(own["fin"]))
                if span in busy:
                    busy.remove(span)  # el propio evento de la cita que se reprograma
        s, e = to_iso(start), to_iso(end)
        for r in conn.execute(
            "SELECT inicio, fin FROM appointments WHERE barber_id = ? AND estado = 'reservada' "
            "AND inicio < ? AND fin > ? AND id != ?",
            (barber["id"], e, s, exclude_appointment_id or -1),
        ):
            busy.append((parse_iso(r["inicio"]), parse_iso(r["fin"])))
        for r in conn.execute(
            "SELECT inicio, fin FROM blocked_slots WHERE barber_id = ? AND inicio < ? AND fin > ?",
            (barber["id"], e, s),
        ):
            busy.append((parse_iso(r["inicio"]), parse_iso(r["fin"])))
        return busy

    def availability(self, service_id, day, barber_id=None) -> list[datetime]:
        d = day if isinstance(day, date) else as_date(day)
        conn = self.db.conn()
        svc = self.get_service(service_id, conn)
        barber = self.get_barber(barber_id, conn)
        start, end = day_bounds(d)
        busy = self.busy_intervals(conn, barber, start, end)
        return av.available_starts(d, svc["cupos"], self.hours(conn), busy, self.clock.now(), self.rules)

    def available_days(self, service_id, from_day=None, days: int = 14, barber_id=None) -> list[dict]:
        conn = self.db.conn()
        svc = self.get_service(service_id, conn)
        barber = self.get_barber(barber_id, conn)
        now = self.clock.now()
        first = from_day if isinstance(from_day, date) else (as_date(from_day) if from_day else now.date())
        days = max(1, min(int(days), self.rules.anticipacion_max_dias + 1))
        start, _ = day_bounds(first)
        _, end = day_bounds(first + timedelta(days=days - 1))
        busy = self.busy_intervals(conn, barber, start, end)
        hours = self.hours(conn)
        out = []
        for i in range(days):
            d = first + timedelta(days=i)
            slots = av.available_starts(d, svc["cupos"], hours, busy, now, self.rules)
            h = hours.get(d.weekday())
            out.append({"fecha": d.isoformat(), "etiqueta": fmt_fecha_corta(d), "fecha_texto": fmt_fecha(d),
                        "libres": len(slots), "cerrado": bool(h is None or h.cerrado)})
        return out

    # ---- reservar
    def create_appointment(self, *, service_id, inicio, nombre=None, celular, email=None,
                           consentimiento=False, canal="web", barber_id=None, notify=True) -> dict:
        if canal not in ("web", "chat", "manual"):
            raise BookingError("Canal inválido.")
        celular = normalize_phone(celular)
        email = validate_email(email)
        nombre = validate_name(nombre) if nombre is not None else None
        if consentimiento is not True:
            raise BookingError("Para reservar debes aceptar que te contactemos sobre tu cita.",
                               "consentimiento_requerido")
        start = as_datetime(inicio)
        now = self.clock.now()
        event_id = None
        with self._lock:
            barber = self.get_barber(barber_id)
            try:
                with self.db.transaction() as conn:
                    svc = self.get_service(service_id, conn)
                    if nombre is None:
                        row = conn.execute("SELECT nombre FROM clients WHERE celular = ?", (celular,)).fetchone()
                        if row is None:
                            raise BookingError("Ingresa tu nombre.", "nombre_invalido")
                        nombre = row["nombre"]
                    # RF-05: nueva consulta free/busy justo antes de crear el evento, dentro de la transacción.
                    d0, d1 = day_bounds(start.date())
                    busy = self.busy_intervals(conn, barber, d0, d1)
                    if start not in av.available_starts(start.date(), svc["cupos"], self.hours(conn), busy, now, self.rules):
                        raise SlotUnavailable()
                    end = av.appointment_end(start, svc["duracion_min"])
                    client_id = self._upsert_client(conn, nombre, celular, email, now)
                    cur = conn.execute(
                        "INSERT INTO appointments (client_id, service_id, barber_id, inicio, fin, estado, canal, "
                        "creado_en, actualizado_en) VALUES (?,?,?,?,?,'reservada',?,?,?)",
                        (client_id, svc["id"], barber["id"], to_iso(start), to_iso(end), canal, to_iso(now), to_iso(now)),
                    )
                    appt_id = cur.lastrowid
                    token = management_token(appt_id, start.timestamp(), self.settings.secret)
                    event_id = self.calendar.create_event(
                        barber["google_calendar_id"], start, end, f"{svc['nombre']} - {nombre}",
                        f"Celular: {celular}\nReserva #{appt_id} (canal: {canal})", appt_id,
                    )
                    conn.execute("UPDATE appointments SET token_gestion = ?, google_event_id = ? WHERE id = ?",
                                 (token, event_id, appt_id))
            except CalendarError as exc:
                raise BookingError("No pudimos registrar la cita en el calendario. Intenta de nuevo en un momento.",
                                   "error_calendario", 503) from exc
            except Exception as exc:
                if event_id:
                    try:
                        self.calendar.delete_event(barber["google_calendar_id"], event_id)
                    except CalendarError:
                        pass
                if isinstance(exc, INTEGRITY_ERRORS):
                    raise SlotUnavailable() from exc
                raise
        detail = self.get_detail(appt_id)
        if notify:
            self.send_confirmation(detail)
        return detail

    def _upsert_client(self, conn, nombre, celular, email, now) -> int:
        row = conn.execute("SELECT id FROM clients WHERE celular = ?", (celular,)).fetchone()
        if row:
            conn.execute(
                "UPDATE clients SET nombre = ?, email = COALESCE(?, email), consentimiento_contacto = 1, "
                "fecha_consentimiento = COALESCE(fecha_consentimiento, ?) WHERE id = ?",
                (nombre, email, to_iso(now), row["id"]),
            )
            return row["id"]
        cur = conn.execute(
            "INSERT INTO clients (nombre, celular, email, consentimiento_contacto, fecha_consentimiento, creado_en) "
            "VALUES (?,?,?,1,?,?)",
            (nombre, celular, email, to_iso(now), to_iso(now)),
        )
        return cur.lastrowid

    # ---- consultar
    def management_link(self, token: str) -> str:
        return f"{self.settings.base_url}/gestionar?t={token}"

    def get_detail(self, appt_id: int, conn=None) -> dict:
        conn = conn or self.db.conn()
        r = conn.execute(
            "SELECT a.*, s.nombre AS servicio, s.precio, s.cupos, s.duracion_min, c.nombre AS cliente, c.celular "
            "FROM appointments a JOIN services s ON s.id = a.service_id JOIN clients c ON c.id = a.client_id "
            "WHERE a.id = ?", (appt_id,)).fetchone()
        if r is None:
            raise NotFound("La cita no existe.")
        start, end = parse_iso(r["inicio"]), parse_iso(r["fin"])
        limite = start - timedelta(hours=self.settings.reglas["cancelacion_horas_antes"])
        now = self.clock.now()
        return {
            "id": r["id"], "estado": r["estado"], "canal": r["canal"],
            "service_id": r["service_id"], "servicio": r["servicio"], "precio": r["precio"],
            "cupos": r["cupos"], "duracion_min": r["duracion_min"],
            "inicio": r["inicio"], "fin": r["fin"],
            "fecha_texto": fmt_fecha(start), "hora_texto": fmt_hora(start), "hora_fin_texto": fmt_hora(end),
            "nombre": first_name(r["cliente"]), "cliente": r["cliente"], "celular": r["celular"],
            "token": r["token_gestion"], "enlace_gestion": self.management_link(r["token_gestion"]) if r["token_gestion"] else None,
            "google_event_id": r["google_event_id"],
            "limite_cambios": to_iso(limite),
            "puede_modificar": r["estado"] == "reservada" and now <= limite,
        }

    def public_detail(self, detail: dict) -> dict:
        """Lo que ve el cliente por el enlace de gestión (sin celular ni ids internos del calendario)."""
        keys = ["estado", "servicio", "service_id", "precio", "cupos", "duracion_min", "inicio", "fin", "fecha_texto",
                "hora_texto", "hora_fin_texto", "nombre", "limite_cambios", "puede_modificar"]
        out = {k: detail[k] for k in keys}
        out["horas_limite"] = self.settings.reglas["cancelacion_horas_antes"]
        return out

    def id_from_token(self, token: str) -> int:
        try:
            appt_id = verify_management(token, self.settings.secret, self.clock.now().timestamp())
        except TokenError as exc:
            raise NotFound(f"{exc}. Si necesitas ayuda, escríbenos.", "enlace_invalido") from exc
        row = self.db.conn().execute("SELECT id FROM appointments WHERE id = ? AND token_gestion = ?",
                                     (appt_id, token)).fetchone()
        if row is None:
            raise NotFound("Este enlace ya no es válido (la cita fue reprogramada o no existe).", "enlace_invalido")
        return appt_id

    def get_by_token(self, token: str) -> dict:
        return self.get_detail(self.id_from_token(token))

    def upcoming_for_phone(self, celular: str) -> list[dict]:
        celular = normalize_phone(celular)
        rows = self.db.conn().execute(
            "SELECT a.id FROM appointments a JOIN clients c ON c.id = a.client_id "
            "WHERE c.celular = ? AND a.estado = 'reservada' AND a.inicio > ? ORDER BY a.inicio",
            (celular, to_iso(self.clock.now()))).fetchall()
        return [self.get_detail(r["id"]) for r in rows]

    def find_client(self, celular: str) -> dict | None:
        row = self.db.conn().execute("SELECT * FROM clients WHERE celular = ?", (normalize_phone(celular),)).fetchone()
        return dict(row) if row else None

    # ---- cancelar y reprogramar
    def _check_window(self, inicio: str) -> None:
        h = self.settings.reglas["cancelacion_horas_antes"]
        if self.clock.now() > parse_iso(inicio) - timedelta(hours=h):
            raise OutsideWindow(
                f"Los cambios y cancelaciones se pueden hacer hasta {h} horas antes de la cita. "
                "Escríbenos por WhatsApp y te ayudamos."
            )

    def cancel_by_id(self, appt_id: int, notify: bool = True, enforce_window: bool = True) -> dict:
        with self._lock:
            try:
                with self.db.transaction() as conn:
                    r = conn.execute("SELECT a.*, b.google_calendar_id FROM appointments a JOIN barbers b "
                                     "ON b.id = a.barber_id WHERE a.id = ?", (appt_id,)).fetchone()
                    if r is None:
                        raise NotFound("La cita no existe.")
                    if r["estado"] != "reservada":
                        raise BookingError("Esta cita ya no está activa.", "cita_inactiva", 409)
                    if enforce_window:
                        self._check_window(r["inicio"])
                    conn.execute("UPDATE appointments SET estado = 'cancelada', actualizado_en = ? WHERE id = ?",
                                 (to_iso(self.clock.now()), appt_id))
                    if r["google_event_id"]:
                        self.calendar.delete_event(self.get_barber(r["barber_id"], conn)["google_calendar_id"],
                                                   r["google_event_id"])
            except CalendarError as exc:
                raise BookingError("No pudimos actualizar el calendario. Intenta de nuevo.", "error_calendario", 503) from exc
        detail = self.get_detail(appt_id)
        if notify:
            self.messenger.send_template(detail["celular"], "cancelacion", {
                "nombre": detail["nombre"], "fecha": detail["fecha_texto"], "hora": detail["hora_texto"]})
        return detail

    def reschedule_by_id(self, appt_id: int, nuevo_inicio, notify: bool = True) -> dict:
        start = as_datetime(nuevo_inicio)
        now = self.clock.now()
        with self._lock:
            try:
                with self.db.transaction() as conn:
                    r = conn.execute("SELECT * FROM appointments WHERE id = ?", (appt_id,)).fetchone()
                    if r is None:
                        raise NotFound("La cita no existe.")
                    if r["estado"] != "reservada":
                        raise BookingError("Esta cita ya no está activa.", "cita_inactiva", 409)
                    self._check_window(r["inicio"])
                    svc = dict(conn.execute("SELECT * FROM services WHERE id = ?", (r["service_id"],)).fetchone())
                    barber = self.get_barber(r["barber_id"], conn)
                    d0, d1 = day_bounds(start.date())
                    busy = self.busy_intervals(conn, barber, d0, d1, exclude_appointment_id=appt_id)
                    if start not in av.available_starts(start.date(), svc["cupos"], self.hours(conn), busy, now, self.rules):
                        raise SlotUnavailable()
                    end = av.appointment_end(start, svc["duracion_min"])
                    token = management_token(appt_id, start.timestamp(), self.settings.secret)
                    conn.execute("UPDATE appointments SET inicio = ?, fin = ?, token_gestion = ?, actualizado_en = ? "
                                 "WHERE id = ?", (to_iso(start), to_iso(end), token, to_iso(now), appt_id))
                    # La cita cambió de hora: sus recordatorios deben volver a enviarse para la nueva hora.
                    conn.execute("DELETE FROM reminders_log WHERE appointment_id = ? AND tipo IN ('24h', '2h')",
                                 (appt_id,))
                    if r["google_event_id"]:
                        self.calendar.update_event(barber["google_calendar_id"], r["google_event_id"], start, end)
            except CalendarError as exc:
                raise BookingError("No pudimos actualizar el calendario. Intenta de nuevo.", "error_calendario", 503) from exc
            except Exception as exc:
                if isinstance(exc, INTEGRITY_ERRORS):
                    raise SlotUnavailable() from exc
                raise
        detail = self.get_detail(appt_id)
        if notify:
            self.send_confirmation(detail)
        return detail

    def cancel(self, token: str) -> dict:
        return self.cancel_by_id(self.id_from_token(token))

    def reschedule(self, token: str, nuevo_inicio) -> dict:
        return self.reschedule_by_id(self.id_from_token(token), nuevo_inicio)

    def send_confirmation(self, detail: dict) -> str | None:
        """La cita ya quedó guardada: si el mensaje falla (p. ej. plantilla aún no aprobada en Meta),
        se registra y la reserva sigue confirmada en la web en vez de responder con error."""
        try:
            return self.messenger.send_template(detail["celular"], "confirmacion_reserva",
                                                self.confirmation_vars(detail))
        except Exception as exc:
            log.warning("No se pudo enviar la confirmación de la reserva #%s: %s", detail.get("id"), exc)
            return None

    def confirmation_vars(self, detail: dict) -> dict:
        return {"nombre": detail["nombre"], "negocio": self.settings.negocio["nombre"],
                "servicio": detail["servicio"], "fecha": detail["fecha_texto"],
                "hora": detail["hora_texto"], "enlace": detail["enlace_gestion"]}

    # ---- panel del barbero
    def agenda(self, day, barber_id=None) -> dict:
        d = day if isinstance(day, date) else as_date(day)
        conn = self.db.conn()
        barber = self.get_barber(barber_id, conn)
        start, end = day_bounds(d)
        rows = conn.execute(
            "SELECT id FROM appointments WHERE barber_id = ? AND inicio >= ? AND inicio < ? ORDER BY inicio",
            (barber["id"], to_iso(start), to_iso(end))).fetchall()
        citas = []
        own_spans = set()
        for r in rows:
            det = self.get_detail(r["id"], conn)
            if det["estado"] == "reservada":
                own_spans.add((det["inicio"], det["fin"]))
            citas.append({k: det[k] for k in ("id", "estado", "canal", "servicio", "precio", "inicio", "fin",
                                              "hora_texto", "hora_fin_texto", "cliente")}
                         | {"celular": mask_for_panel(det["celular"]), "celular_completo": det["celular"]})
        bloqueos = [dict(r) for r in conn.execute(
            "SELECT id, inicio, fin, motivo FROM blocked_slots WHERE barber_id = ? AND inicio < ? AND fin > ? ORDER BY inicio",
            (barber["id"], to_iso(end), to_iso(start)))]
        externos = []
        for b0, b1 in self.calendar.free_busy(barber["google_calendar_id"], start, end):
            if (to_iso(b0), to_iso(b1)) not in own_spans:
                externos.append({"inicio": to_iso(b0), "fin": to_iso(b1),
                                 "hora_texto": fmt_hora(b0), "hora_fin_texto": fmt_hora(b1)})
        hours = self.hours(conn)
        total_cupos = len(av.day_slots(d, hours, self.rules))
        return {"fecha": d.isoformat(), "fecha_texto": fmt_fecha(d), "barbero": barber["nombre"],
                "citas": citas, "bloqueos": bloqueos, "eventos_calendario": externos,
                "cupos_del_dia": total_cupos, "proveedor_calendario": self.calendar.name}

    def mark_attendance(self, appt_id, asistio) -> dict:
        appt_id = as_int(appt_id, "id")
        if not isinstance(asistio, bool):
            raise BookingError("Indica si el cliente asistió (true) o no (false).")
        with self.db.transaction() as conn:
            r = conn.execute("SELECT estado, inicio FROM appointments WHERE id = ?", (appt_id,)).fetchone()
            if r is None:
                raise NotFound("La cita no existe.")
            if r["estado"] == "cancelada":
                raise BookingError("La cita está cancelada.", "cita_inactiva", 409)
            if parse_iso(r["inicio"]).date() > self.clock.now().date():
                raise BookingError("Solo puedes marcar asistencia de citas de hoy o anteriores.", "cita_futura", 409)
            conn.execute("UPDATE appointments SET estado = ?, actualizado_en = ? WHERE id = ?",
                         ("asistio" if asistio else "no_asistio", to_iso(self.clock.now()), appt_id))
        return self.get_detail(appt_id)

    def create_block(self, inicio, fin, motivo="", barber_id=None) -> dict:
        start, end = as_datetime(inicio, "inicio"), as_datetime(fin, "fin")
        if end <= start or end - start > timedelta(hours=16) or start.date() != (end - timedelta(seconds=1)).date():
            raise BookingError("El bloqueo debe terminar después de empezar y estar dentro del mismo día.")
        motivo = (motivo or "").strip()[:80]
        with self.db.transaction() as conn:
            barber = self.get_barber(barber_id, conn)
            cur = conn.execute("INSERT INTO blocked_slots (barber_id, inicio, fin, motivo) VALUES (?,?,?,?)",
                               (barber["id"], to_iso(start), to_iso(end), motivo))
        return {"id": cur.lastrowid, "inicio": to_iso(start), "fin": to_iso(end), "motivo": motivo}

    def delete_block(self, block_id) -> None:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM blocked_slots WHERE id = ?", (as_int(block_id, "id"),))


def mask_for_panel(celular: str) -> str:
    return celular[:6] + "***" + celular[-3:] if celular and len(celular) > 9 else celular
