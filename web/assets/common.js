/* Utilidades compartidas por las páginas de la demo. */
(function () {
  "use strict";

  async function api(method, url, body) {
    const opts = { method, headers: {}, credentials: "same-origin" };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    if (location.protocol === "file:") {
      throw { status: 0, code: "sin_servidor", message: "Esta página se abrió como archivo. Inicia la demo con «python run.py» y abre http://localhost:8000" };
    }
    let res;
    try {
      res = await fetch(url, opts);
    } catch (e) {
      throw { status: 0, code: "sin_conexion", message: "No hay conexión. Revisa tu internet e intenta de nuevo." };
    }
    let data = null;
    try { data = await res.json(); } catch (e) { /* respuesta vacía */ }
    if (!res.ok) {
      const err = (data && data.error) || {};
      throw { status: res.status, code: err.code || "error", message: err.message || "Ocurrió un error. Intenta de nuevo." };
    }
    return data;
  }

  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    Object.entries(attrs || {}).forEach(([k, v]) => {
      if (v === false || v === null || v === undefined) return;
      if (k === "text") node.textContent = v;
      else if (k === "dataset") Object.assign(node.dataset, v);
      else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v === true ? "" : v);
    });
    (children || []).forEach((c) => node.append(c));
    return node;
  }

  function showError(box, message) {
    if (!box) return;
    if (!message) { box.hidden = true; box.textContent = ""; return; }
    box.textContent = message;
    box.hidden = false;
  }

  /* Pinta días (botones) y horarios (botones) para elegir fecha y hora. Lo usan la reserva y la reprogramación. */
  function slotPicker({ dayList, slotList, hint, serviceId, onPick, onError }) {
    let currentDay = null;
    let picked = null;
    let timer = null;

    async function loadDays() {
      dayList.replaceChildren(el("p", { class: "hint", text: "Buscando días con cupos…" }));
      slotList.replaceChildren();
      const data = await api("GET", `/api/availability/days?service_id=${encodeURIComponent(serviceId())}&days=14`);
      dayList.replaceChildren();
      let first = null;
      data.dias.forEach((d) => {
        const sub = d.cerrado ? "cerrado" : d.libres ? `${d.libres} libres` : "lleno";
        const b = el("button", {
          type: "button", class: "day", "aria-pressed": "false", disabled: d.libres === 0,
          "aria-label": `${d.fecha_texto}: ${sub}`, dataset: { fecha: d.fecha },
          onclick: () => selectDay(d.fecha),
        }, [d.etiqueta, el("small", { text: sub })]);
        dayList.append(b);
        if (!first && d.libres) first = d.fecha;
      });
      if (first) await selectDay(currentDay && dayList.querySelector(`[data-fecha="${currentDay}"]:not([disabled])`) ? currentDay : first);
      else slotList.replaceChildren(el("p", { class: "hint", text: "No hay cupos en los próximos 14 días. Escríbenos y te ayudamos." }));
    }

    async function selectDay(fecha) {
      currentDay = fecha;
      dayList.querySelectorAll(".day").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.fecha === fecha)));
      await loadSlots();
    }

    async function loadSlots(keepSilent) {
      if (!currentDay) return;
      const data = await api("GET", `/api/availability?service_id=${encodeURIComponent(serviceId())}&date=${currentDay}`);
      const stillThere = picked && data.horarios.some((h) => h.inicio === picked.inicio);
      if (picked && !stillThere) {
        picked = null;
        onPick(null);
        if (keepSilent) onError("El horario que elegiste acaba de ocuparse. Elige otro, por favor.");
      }
      slotList.replaceChildren();
      hint.textContent = data.horarios.length ? `(${data.horarios.length} libres)` : "";
      if (!data.horarios.length) {
        slotList.append(el("p", { class: "hint", text: "Este día ya no tiene cupos. Prueba otro." }));
        return;
      }
      data.horarios.forEach((h) => {
        slotList.append(el("button", {
          type: "button", class: "slot", "aria-pressed": String(!!picked && picked.inicio === h.inicio),
          dataset: { inicio: h.inicio }, text: h.hora,
          onclick: (ev) => {
            picked = h;
            slotList.querySelectorAll(".slot").forEach((b) => b.setAttribute("aria-pressed", String(b === ev.currentTarget)));
            onPick(h);
          },
        }));
      });
    }

    return {
      async start() {
        picked = null;
        onPick(null);
        await loadDays();
        clearInterval(timer);
        // Disponibilidad en tiempo real: se refresca cada 20 s mientras se elige.
        timer = setInterval(() => loadSlots(true).catch(() => {}), 20000);
      },
      stop() { clearInterval(timer); },
      refresh: () => loadDays(),
      get day() { return currentDay; },
    };
  }

  window.Cobre = { api, el, showError, slotPicker };
})();
