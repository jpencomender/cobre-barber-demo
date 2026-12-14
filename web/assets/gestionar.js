/* Página de gestión: ver, cancelar o reprogramar una cita con el enlace firmado. */
(function () {
  "use strict";
  const { api, el, showError, slotPicker } = window.Cobre;
  const $ = (id) => document.getElementById(id);
  const errorBox = $("error");
  const notice = $("notice");
  let token = new URLSearchParams(location.search).get("t") || "";
  let cita = null;
  let nuevo = null;

  const ESTADOS = { reservada: "Reservada", cancelada: "Cancelada", asistio: "Atendida", no_asistio: "No asistió" };

  function show(id, visible) { $(id).hidden = !visible; }

  function say(msg) {
    notice.textContent = msg || "";
    notice.hidden = !msg;
  }

  function render() {
    const dl = el("dl", { class: "kv" }, [
      el("dt", { text: "Servicio" }), el("dd", { text: `${cita.servicio} (S/ ${cita.precio})` }),
      el("dt", { text: "Fecha" }), el("dd", { text: cita.fecha_texto }),
      el("dt", { text: "Hora" }), el("dd", { text: `${cita.hora_texto} a ${cita.hora_fin_texto}` }),
      el("dt", { text: "Estado" }), el("dd", { text: ESTADOS[cita.estado] || cita.estado }),
    ]);
    $("detalle").replaceChildren(el("p", { text: `Hola ${cita.nombre}, estos son los datos de tu cita:` }), dl);
    show("acciones", cita.estado === "reservada");
    $("btn-reprogramar").disabled = $("btn-cancelar").disabled = !cita.puede_modificar;
    $("limite").textContent = cita.puede_modificar
      ? `Puedes cambiarla o cancelarla hasta ${cita.horas_limite} horas antes de la cita.`
      : `Ya pasó el plazo para cambios en línea (${cita.horas_limite} horas antes). Escríbenos y te ayudamos.`;
  }

  async function load() {
    if (!token) { showError(errorBox, "Falta el enlace de gestión. Revisa el mensaje de confirmación."); $("detalle").hidden = true; return; }
    try {
      cita = await api("GET", `/api/appointments/${encodeURIComponent(token)}`);
      render();
    } catch (e) {
      $("detalle").hidden = true;
      showError(errorBox, e.message);
    }
  }

  const picker = slotPicker({
    dayList: $("day-list"), slotList: $("slot-list"), hint: $("slots-hint"),
    serviceId: () => cita.service_id,
    onPick: (slot) => { nuevo = slot; $("btn-reprogramar-ok").disabled = !slot; },
    onError: (msg) => showError(errorBox, msg),
  });

  $("btn-cancelar").addEventListener("click", () => { show("confirmar-cancelacion", true); show("acciones", false); $("btn-cancelar-no").focus(); });
  $("btn-cancelar-no").addEventListener("click", () => { show("confirmar-cancelacion", false); render(); $("btn-cancelar").focus(); });
  $("btn-cancelar-si").addEventListener("click", async () => {
    showError(errorBox, "");
    try {
      cita = await api("POST", `/api/appointments/${encodeURIComponent(token)}/cancel`, {});
      show("confirmar-cancelacion", false);
      render();
      say("Tu cita fue cancelada. Cuando quieras, puedes reservar de nuevo desde la página principal.");
    } catch (e) { showError(errorBox, e.message); }
  });

  $("btn-reprogramar").addEventListener("click", async () => {
    showError(errorBox, ""); say("");
    show("reprogramar", true); show("acciones", false);
    try { await picker.start(); } catch (e) { showError(errorBox, e.message); }
    $("rp-title").focus?.();
  });
  $("btn-reprogramar-no").addEventListener("click", () => { picker.stop(); show("reprogramar", false); render(); });
  $("btn-reprogramar-ok").addEventListener("click", async () => {
    if (!nuevo) return;
    showError(errorBox, "");
    try {
      const res = await api("POST", `/api/appointments/${encodeURIComponent(token)}/reschedule`, { inicio: nuevo.inicio });
      token = res.token;
      history.replaceState(null, "", `/gestionar?t=${encodeURIComponent(token)}`);
      cita = res;
      picker.stop();
      show("reprogramar", false);
      render();
      say(`Listo, tu cita quedó a las ${res.hora_texto} del ${res.fecha_texto}. Te enviamos el nuevo enlace de gestión; el anterior ya no funciona.`);
    } catch (e) {
      showError(errorBox, e.message);
      if (e.code === "horario_no_disponible") picker.refresh().catch(() => {});
    }
  });

  load();
})();
