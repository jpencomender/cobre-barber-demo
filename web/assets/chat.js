/* Simulador de chat: usa el mismo motor de conversación que el adaptador de WhatsApp. */
(function () {
  "use strict";
  const { api, el } = window.Cobre;
  const $ = (id) => document.getElementById(id);
  const log = $("log");
  const quick = $("quick");
  const NUEVO = "__nuevo__";
  let lastOutboxId = 0;
  let phone = "";

  function linkify(text) {
    const frag = document.createDocumentFragment();
    text.split(/(https?:\/\/[^\s]+)/g).forEach((part, i) => {
      if (i % 2) frag.append(el("a", { href: part, target: "_blank", rel: "noopener", text: part }));
      else frag.append(part);
    });
    return frag;
  }

  function add(kind, text, options, label) {
    const bubble = el("div", { class: `msg msg--${kind}` });
    if (label) bubble.append(el("small", { text: label }));
    bubble.append(linkify(text));
    if (options && options.length) {
      bubble.append(el("ol", {}, options.map((o) => el("li", { text: o }))));
    }
    log.append(bubble);
    log.scrollTop = log.scrollHeight;
  }

  function setQuick(options) {
    quick.replaceChildren(...(options || []).map((o) => el("button", { type: "button", text: o, onclick: () => send(o) })));
  }

  async function send(text) {
    if (!text.trim() || !phone) return;
    add("me", text);
    setQuick([]);
    try {
      const res = await api("POST", "/api/chat/message", { celular: phone, texto: text });
      let last = [];
      res.respuestas.forEach((r) => { add("bot", r.texto, r.opciones); if (r.opciones.length) last = r.opciones; });
      setQuick(last);
    } catch (e) {
      add("bot", `⚠️ ${e.message}`);
    }
    pollOutbox();
  }

  async function pollOutbox() {
    if (!phone) return;
    try {
      const res = await api("GET", `/api/chat/outbox?celular=${encodeURIComponent(phone)}&since_id=${lastOutboxId}`);
      res.mensajes.forEach((m) => {
        lastOutboxId = Math.max(lastOutboxId, m.id);
        add("auto", m.texto, null, `Mensaje automático · ${m.plantilla || "texto"}`);
      });
    } catch (e) { /* se reintenta en el siguiente ciclo */ }
  }

  async function primeOutbox() {
    // Al cambiar de número, solo se muestran mensajes nuevos (no el historial).
    const res = await api("GET", `/api/chat/outbox?celular=${encodeURIComponent(phone)}&since_id=0`).catch(() => ({ mensajes: [] }));
    lastOutboxId = res.mensajes.reduce((m, x) => Math.max(m, x.id), 0);
  }

  async function choosePhone(value) {
    phone = value;
    log.replaceChildren();
    setQuick([]);
    if (!phone) return;
    await primeOutbox();
    add("bot", `Simulando la conversación del número ${phone}. Escribe “hola” para empezar.`, null, "Simulador");
    setQuick(["Hola"]);
  }

  async function init() {
    const sel = $("who");
    const res = await api("GET", "/api/chat/demo-clients").catch(() => ({ clientes: [] }));
    res.clientes.forEach((c) => sel.append(el("option", { value: c.celular, text: `${c.nombre} (${c.celular})` })));
    sel.append(el("option", { value: "+51900000199", text: "Cliente nuevo (+51900000199)" }));
    sel.append(el("option", { value: NUEVO, text: "Otro número…" }));
    sel.addEventListener("change", () => {
      const custom = $("who-custom");
      custom.hidden = sel.value !== NUEVO;
      if (sel.value === NUEVO) { custom.focus(); return; }
      choosePhone(sel.value);
    });
    $("who-custom").addEventListener("change", (e) => choosePhone(e.target.value.trim()));
    $("who-form").addEventListener("submit", (e) => e.preventDefault());
    $("send-form").addEventListener("submit", (e) => {
      e.preventDefault();
      const input = $("msg");
      const text = input.value;
      input.value = "";
      send(text);
    });
    await choosePhone(sel.value);
    setInterval(pollOutbox, 4000);
  }

  init();
})();
