/* Flujo de reserva en tres pasos: servicio → día y hora → datos → confirmación. */
(function () {
  "use strict";
  const { api, el, showError, slotPicker } = window.Cobre;

  const dialog = document.getElementById("reserva");
  if (!dialog) return;
  const $ = (id) => document.getElementById(id);
  const errorBox = $("booking-error");
  const stepLabel = $("booking-step");
  const STEP_NAMES = { 1: "Paso 1 de 3: servicio", 2: "Paso 2 de 3: día y hora", 3: "Paso 3 de 3: tus datos", 4: "Reserva confirmada" };

  const state = { services: [], service: null, slot: null, preselect: null };

  const picker = slotPicker({
    dayList: $("day-list"), slotList: $("slot-list"), hint: $("slots-hint"),
    serviceId: () => state.service.id,
    onPick: (slot) => { state.slot = slot; $("to-step-3").disabled = !slot; if (slot) showError(errorBox, ""); },
    onError: (msg) => showError(errorBox, msg),
  });

  function goTo(step) {
    dialog.querySelectorAll("[data-step]").forEach((s) => { s.hidden = s.dataset.step !== String(step); });
    stepLabel.textContent = STEP_NAMES[step];
    if (step !== 2) picker.stop();
    const section = dialog.querySelector(`[data-step="${step}"]`);
    const focusTarget = step === 4 ? $("booking-success") : section.querySelector("input, button:not([disabled])");
    if (focusTarget) focusTarget.focus();
  }

  async function loadServices() {
    if (state.services.length) return renderServices();
    try {
      const data = await api("GET", "/api/services");
      state.services = data.servicios;
      renderServices();
    } catch (e) {
      showError(errorBox, e.message);
    }
  }

  function renderServices() {
    const list = $("service-list");
    list.replaceChildren();
    state.services.forEach((s) => {
      const input = el("input", { type: "radio", name: "servicio", value: String(s.id), id: `svc-${s.id}` });
      input.addEventListener("change", () => { state.service = s; $("to-step-2").disabled = false; });
      if (state.preselect && state.preselect === s.nombre) { input.checked = true; state.service = s; }
      list.append(el("label", { class: "choice", for: `svc-${s.id}` }, [
        input,
        el("span", {}, [s.nombre, el("small", { text: `${s.duracion_min} min · ${s.descripcion}` })]),
        el("span", { class: "choice__price", text: `S/ ${s.precio}` }),
      ]));
    });
    $("to-step-2").disabled = !state.service;
  }

  async function open(preselect) {
    state.preselect = preselect || null;
    state.service = null;
    state.slot = null;
    showError(errorBox, "");
    $("booking-form").reset();
    goTo(1);
    if (typeof dialog.showModal === "function") dialog.showModal(); else dialog.setAttribute("open", "");
    await loadServices();
    if (state.service) {
      await toStep2();
    } else {
      const first = dialog.querySelector('input[name="servicio"]');
      if (first) first.focus();
    }
  }

  async function toStep2() {
    showError(errorBox, "");
    goTo(2);
    try { await picker.start(); } catch (e) { showError(errorBox, e.message); }
  }

  function toStep3() {
    if (!state.slot) return;
    const dayBtn = dialog.querySelector(".day[aria-pressed='true']");
    const dayText = dayBtn ? dayBtn.getAttribute("aria-label").split(":")[0] : "";
    $("booking-summary").textContent = `${state.service.nombre} (S/ ${state.service.precio}) · ${dayText} · ${state.slot.hora}`;
    showError(errorBox, "");
    goTo(3);
  }

  function fieldError(input, invalid) {
    input.setAttribute("aria-invalid", invalid ? "true" : "false");
    return invalid;
  }

  async function submit(ev) {
    ev.preventDefault();
    const f = ev.target;
    const nombre = f.nombre.value.trim();
    const celular = f.celular.value.trim();
    const errors = [];
    if (fieldError(f.nombre, nombre.length < 2)) errors.push("Ingresa tu nombre.");
    if (fieldError(f.celular, !/^(\+?51)?\s*9[\d\s-]{8,11}$/.test(celular))) errors.push("Ingresa un celular peruano de 9 dígitos.");
    if (!f.consentimiento.checked) errors.push("Debes aceptar el uso de tus datos para gestionar la cita.");
    if (errors.length) { showError(errorBox, errors.join(" ")); errorBox.focus?.(); return; }
    const btn = $("submit-booking");
    btn.disabled = true;
    btn.textContent = "Reservando…";
    try {
      const res = await api("POST", "/api/appointments", {
        service_id: state.service.id, inicio: state.slot.inicio, nombre, celular,
        email: f.email.value.trim() || null, consentimiento: true,
      });
      $("success-text").textContent = `${res.servicio}, ${res.fecha_texto} a las ${res.hora_texto.replace(/\.$/, "")}. Te esperamos en ${res.direccion}`;
      const link = $("success-link");
      link.href = res.enlace_gestion;
      goTo(4);
    } catch (e) {
      if (e.code === "horario_no_disponible") {
        showError(errorBox, e.message);
        goTo(2);
        picker.start().catch(() => {});
      } else {
        showError(errorBox, e.message);
      }
    } finally {
      btn.disabled = false;
      btn.textContent = "Confirmar reserva";
    }
  }

  document.querySelectorAll("[data-reservar]").forEach((b) => b.addEventListener("click", () => open(b.dataset.service)));
  $("to-step-2").addEventListener("click", toStep2);
  $("to-step-3").addEventListener("click", toStep3);
  dialog.querySelectorAll("[data-back]").forEach((b) => b.addEventListener("click", () => {
    const step = Number(b.dataset.back);
    showError(errorBox, "");
    if (step === 2) { goTo(2); picker.start().catch((e) => showError(errorBox, e.message)); } else goTo(step);
  }));
  $("booking-form").addEventListener("submit", submit);
  $("booking-done").addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => picker.stop());
  if (location.hash === "#reservar") open();
})();
