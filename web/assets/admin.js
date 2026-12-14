/* Panel mínimo del barbero: agenda del día, asistencia, bloqueos, bitácora. */
(function () {
  "use strict";
  const { api, el, showError } = window.Cobre;
  const $ = (id) => document.getElementById(id);
  const errorBox = $("error");
  const ESTADOS = { reservada: "Reservada", cancelada: "Cancelada", asistio: "Asistió", no_asistio: "No asistió" };
  const CANALES = { web: "web", chat: "chat", manual: "manual" };
  let demo = false;

  function notify(msg) { $("notice").textContent = msg; $("notice").hidden = !msg; if (msg) setTimeout(() => { $("notice").hidden = true; }, 4000); }
  function fail(e) { showError(errorBox, e.message || String(e)); }
  function hhmm(iso) { return iso.slice(11, 16); }
  function lima(date, time) { return `${date}T${time}:00-05:00`; }
  function todayLima() { return new Date(Date.now() - 5 * 3600 * 1000).toISOString().slice(0, 10); }
  function shift(days) { const d = new Date($("fecha").value + "T12:00:00Z"); d.setUTCDate(d.getUTCDate() + days); $("fecha").value = d.toISOString().slice(0, 10); loadAgenda(); }

  async function boot() {
    try {
      const me = await api("GET", "/api/admin/me");
      demo = me.modo_demo;
      startPanel(me);
    } catch (e) {
      if (e.status === 401) { $("login").hidden = false; $("l-user").focus(); } else fail(e);
    }
  }

  function startPanel(me) {
    $("login").hidden = true;
    $("panel").hidden = false;
    $("demo-tools").hidden = !demo;
    $("proveedor").textContent = `Calendario: ${me.proveedor_calendario === "google" ? "Google Calendar" : "simulado (demo)"}`;
    if (!$("fecha").value) $("fecha").value = todayLima();
    loadAgenda();
    loadLog();
  }

  async function loadAgenda() {
    showError(errorBox, "");
    try {
      const a = await api("GET", `/api/admin/agenda?date=${$("fecha").value}`);
      renderAgenda(a);
    } catch (e) { fail(e); }
  }

  function renderAgenda(a) {
    const list = $("agenda");
    list.replaceChildren();
    const activas = a.citas.filter((c) => c.estado !== "cancelada").length;
    $("agenda-resumen").textContent = `${a.fecha_texto} · ${activas} cita(s) · ${a.cupos_del_dia} cupos en el horario`;
    const items = [
      ...a.citas.map((c) => ({ t: c.inicio, node: citaItem(c, a.fecha) })),
      ...a.eventos_calendario.map((e) => ({ t: e.inicio, node: el("li", { class: "externo" }, [
        el("span", { class: "time", text: `${hhmm(e.inicio)}–${hhmm(e.fin)}` }),
        el("span", { class: "who" }, ["Ocupado en el calendario", el("small", { text: "Evento creado fuera del sistema" })]),
      ]) })),
      ...a.bloqueos.map((b) => ({ t: b.inicio, node: el("li", { class: "bloqueo" }, [
        el("span", { class: "time", text: `${hhmm(b.inicio)}–${hhmm(b.fin)}` }),
        el("span", { class: "who" }, ["Bloqueado", el("small", { text: b.motivo || "sin motivo" })]),
      ]) })),
    ].sort((x, y) => x.t.localeCompare(y.t));
    if (!items.length) list.append(el("li", {}, [el("span", { class: "hint", text: "Sin citas ni bloqueos este día." })]));
    items.forEach((i) => list.append(i.node));
    renderBlocks(a.bloqueos);
  }

  function citaItem(c, fecha) {
    const actions = el("div", { class: "row-actions" });
    const pasado = fecha <= todayLima();
    if (c.estado !== "cancelada" && pasado) {
      actions.append(
        el("button", { type: "button", class: "btn btn--small" + (c.estado === "asistio" ? "" : " btn--ghost"), text: "Asistió",
          "aria-pressed": String(c.estado === "asistio"), onclick: () => attendance(c.id, true) }),
        el("button", { type: "button", class: "btn btn--small" + (c.estado === "no_asistio" ? "" : " btn--ghost"), text: "No asistió",
          "aria-pressed": String(c.estado === "no_asistio"), onclick: () => attendance(c.id, false) }),
      );
    }
    if (c.estado === "reservada" && !pasado) {
      actions.append(el("button", { type: "button", class: "btn btn--small btn--danger", text: "Cancelar",
        onclick: () => { if (confirm(`¿Cancelar la cita de ${c.cliente}? Se le enviará un aviso.`)) cancel(c.id); } }));
    }
    return el("li", {}, [
      el("span", { class: "time", text: `${c.hora_texto}` }),
      el("span", { class: "who" }, [
        `${c.cliente} · ${c.servicio} `,
        el("span", { class: `pill pill--${c.estado}`, text: ESTADOS[c.estado] }),
        el("small", { text: `${c.celular_completo} · canal ${CANALES[c.canal]} · S/ ${c.precio}` }),
      ]),
      actions,
    ]);
  }

  async function attendance(id, asistio) {
    try { await api("POST", `/api/admin/appointments/${id}/attendance`, { asistio }); loadAgenda(); } catch (e) { fail(e); }
  }
  async function cancel(id) {
    try { await api("POST", `/api/admin/appointments/${id}/cancel`, {}); notify("Cita cancelada y cliente avisado."); loadAgenda(); loadLog(); } catch (e) { fail(e); }
  }

  function renderBlocks(blocks) {
    const ul = $("bloqueos");
    ul.replaceChildren();
    blocks.forEach((b) => ul.append(el("li", {}, [
      el("span", { text: `${hhmm(b.inicio)}–${hhmm(b.fin)} · ${b.motivo || "sin motivo"}` }),
      el("button", { type: "button", class: "btn btn--small btn--ghost", text: "Quitar", "aria-label": `Quitar bloqueo de ${hhmm(b.inicio)}`,
        onclick: async () => { try { await api("DELETE", `/api/admin/blocks/${b.id}`); loadAgenda(); } catch (e) { fail(e); } } }),
    ])));
  }

  async function loadLog() {
    try {
      const l = await api("GET", "/api/admin/bitacora");
      $("log-rec").replaceChildren(...(l.recordatorios.length ? l.recordatorios.map((r) => el("tr", {}, [
        el("td", { text: r.enviado_en.slice(0, 16).replace("T", " ") }), el("td", { text: r.tipo }),
        el("td", { text: r.cliente || "—" }), el("td", { text: r.estado }),
      ])) : [el("tr", {}, [el("td", { colspan: "4", class: "hint", text: "Aún no se enviaron recordatorios." })])]));
      $("log-msg").replaceChildren(...(l.mensajes.length ? l.mensajes.map((m) => el("tr", {}, [
        el("td", { text: m.creado_en.slice(0, 16).replace("T", " ") }), el("td", { text: m.destino }),
        el("td", { text: m.plantilla || "texto" }), el("td", { text: m.texto }),
      ])) : [el("tr", {}, [el("td", { colspan: "4", class: "hint", text: "Sin mensajes." })])]));
      $("derivaciones").replaceChildren(...(l.derivaciones.length ? l.derivaciones.map((d) => el("li", {}, [
        el("span", { text: `${d.creado_en.slice(0, 16).replace("T", " ")} · ${d.celular} · ${d.motivo}` }),
      ])) : [el("li", { class: "hint", text: "Nadie pidió hablar con una persona." })]));
    } catch (e) { fail(e); }
  }

  $("login-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    showError(errorBox, "");
    try {
      await api("POST", "/api/admin/login", { usuario: ev.target.usuario.value, clave: ev.target.clave.value });
      ev.target.reset();
      boot();
    } catch (e) { fail(e); }
  });
  $("logout").addEventListener("click", async () => { await api("POST", "/api/admin/logout", {}).catch(() => {}); location.reload(); });
  $("fecha").addEventListener("change", loadAgenda);
  $("prev-day").addEventListener("click", () => shift(-1));
  $("next-day").addEventListener("click", () => shift(1));
  $("today").addEventListener("click", () => { $("fecha").value = todayLima(); loadAgenda(); });
  $("block-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const d = $("fecha").value;
    try {
      await api("POST", "/api/admin/blocks", { inicio: lima(d, $("b-ini").value), fin: lima(d, $("b-fin").value), motivo: $("b-motivo").value });
      notify("Horario bloqueado."); loadAgenda();
    } catch (e) { fail(e); }
  });
  $("event-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const d = $("fecha").value;
    try {
      await api("POST", "/api/admin/demo/calendar-event", { inicio: lima(d, $("e-ini").value), fin: lima(d, $("e-fin").value), titulo: $("e-titulo").value });
      notify("Evento creado en el calendario simulado."); loadAgenda();
    } catch (e) { fail(e); }
  });
  $("run-reminders").addEventListener("click", async () => {
    try {
      const r = await api("POST", "/api/admin/reminders/run", {});
      notify(r.enviados.length ? `Se enviaron ${r.enviados.length} mensaje(s).` : "No había recordatorios pendientes.");
      loadLog();
    } catch (e) { fail(e); }
  });

  boot();
})();
