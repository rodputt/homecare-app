/* Utilitários do front-end: chamadas à API, montagem de elementos (sempre com textContent) e formatos.
   Nenhum HTML vindo da API é inserido como HTML: nomes e notas são texto escrito por pessoas. */
"use strict";

const HC = (() => {
  const TZ = "America/Sao_Paulo";

  async function api(method, url, body) {
    const opts = { method, credentials: "same-origin", headers: { "Accept": "application/json" } };
    if (body instanceof FormData) {
      opts.body = body;
    } else if (body !== undefined || method !== "GET") {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body || {});
    }
    const res = await fetch(url, opts);
    let data = null;
    try { data = await res.json(); } catch (_) { data = null; }
    if (res.status === 401) { location.href = "/entrar"; throw new Error("faça login"); }
    if (!res.ok) {
      let msg = (data && data.error) || `erro ${res.status}`;
      if (data && data.fields) msg += ": " + Object.entries(data.fields).map(([k, v]) => `${k} ${v}`).join("; ");
      if (data && data.blockers) msg += ": " + data.blockers.join("; ");
      const err = new Error(msg);
      err.data = data;
      throw err;
    }
    return data;
  }
  const get = (url) => api("GET", url);
  const post = (url, body) => api("POST", url, body);
  const patch = (url, body) => api("PATCH", url, body);
  const put = (url, body) => api("PUT", url, body);
  const del = (url, body) => api("DELETE", url, body || {});

  /* h("div", {class: "x", onclick: fn}, "texto", outroElemento) */
  function h(tag, attrs, ...children) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
      else if (k === "class") el.className = v;
      else if (k === "value") el.value = v;
      else if (k === "checked") el.checked = !!v;
      else if (k === "dataset") Object.assign(el.dataset, v);
      else el.setAttribute(k, v === true ? "" : String(v));
    }
    for (const c of children.flat(Infinity)) {
      if (c === null || c === undefined || c === false) continue;
      el.append(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return el;
  }

  function clear(el, ...children) { el.replaceChildren(); for (const c of children.flat()) if (c) el.append(c); return el; }

  function toast(text, kind = "ok") {
    const el = h("div", { class: `hc-msg hc-${kind} hc-toast`, role: kind === "err" ? "alert" : "status" }, text);
    document.body.append(el);
    setTimeout(() => el.remove(), kind === "err" ? 7000 : 3500);
  }

  /* Executa uma ação de botão: desabilita, mostra erro em toast, reabilita. */
  async function act(btn, fn, okText) {
    if (btn) btn.disabled = true;
    try {
      const r = await fn();
      if (okText) toast(okText);
      return r;
    } catch (e) {
      toast(e.message, "err");
      return undefined;
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  const dtf = (opts) => new Intl.DateTimeFormat("pt-BR", { timeZone: TZ, ...opts });
  const fTime = dtf({ hour: "2-digit", minute: "2-digit" });
  const fDay = dtf({ weekday: "short", day: "2-digit", month: "2-digit" });
  const fDate = dtf({ day: "2-digit", month: "2-digit", year: "numeric" });
  const time = (iso) => iso ? fTime.format(new Date(iso)) : "";
  const day = (iso) => iso ? fDay.format(new Date(iso)) : "";
  const date = (iso) => iso ? fDate.format(new Date(iso.length === 10 ? iso + "T12:00:00" : iso)) : "";
  const dayTime = (iso) => iso ? `${day(iso)} ${time(iso)}` : "";
  const range = (a, b) => `${dayTime(a)}–${time(b)}`;
  const money = (cents) => (cents / 100).toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
  const localDate = (d) => new Intl.DateTimeFormat("en-CA", { timeZone: TZ }).format(d); // AAAA-MM-DD

  const STATUS = {
    open: "aberto", offered: "convocado", confirmed: "confirmado", in_progress: "em andamento",
    completed: "realizado", approved: "aprovado", paid: "pago", cancelled: "cancelado", no_show: "falta",
    disputed: "contestado", pending: "pendente", done: "pago", failed: "falhou", unknown: "conferir",
    processing: "processando", void: "anulado", active: "ativo", invited: "convidado", disabled: "desativado",
    simulated: "simulado", sent: "enviado", skipped: "pulado", review: "revisar", accepted: "aceita",
    declined: "recusada", expired: "expirada", withdrawn: "retirada", closed: "fechado", rejected: "recusada",
    draft: "rascunho", overdue: "vencida", refunded: "estornada",
  };
  const CATEGORY = { cuidador: "Cuidador(a)", tecnico_enfermagem: "Técnico(a) de enfermagem", enfermeiro: "Enfermeiro(a)", diarista: "Diarista" };
  // Linhas de serviço: cuidado (Eça Home Care) e limpeza (Eça Cleaner). Mesmo motor, outra palavra e outra cor.
  const LINE = { care: "Cuidado", cleaning: "Limpeza" };
  const LINE_OF = { cuidador: "care", tecnico_enfermagem: "care", enfermeiro: "care", diarista: "cleaning" };
  const CLEANING_WORDS = [
    [/\bplantões realizados\b/g, "visitas realizadas"], [/\bplantão realizado\b/g, "visita realizada"],
    [/\bplantões confirmados\b/g, "visitas confirmadas"], [/\bplantões já escalados\b/g, "visitas já escaladas"],
    [/\bPróximos plantões\b/g, "Próximas visitas"], [/\bNenhum plantão realizado\b/g, "Nenhuma visita realizada"],
    [/\bNenhum plantão\b/g, "Nenhuma visita"],
    [/\bPlantão concluído\b/g, "Visita concluída"], [/\bPlantão confirmado\b/g, "Visita confirmada"],
    [/\bNota do plantão\b/g, "Nota da visita"], [/\bPlantões realizados\b/g, "Visitas realizadas"],
    [/\bneste plantão\b/g, "nesta visita"], [/\bum plantão\b/g, "uma visita"], [/\bdo plantão\b/g, "da visita"],
    [/\bplantões\b/g, "visitas"], [/\bPlantões\b/g, "Visitas"], [/\bplantão\b/g, "visita"], [/\bPlantão\b/g, "Visita"],
    [/\bos visitas\b/g, "as visitas"], [/\bPagar os cuidadores\b/g, "Pagar as diaristas"],
    [/\bReceber das famílias\b/g, "Receber dos clientes"], [/\bfamílias\b/g, "clientes"],
    [/\bIdosos\b/g, "Clientes"], [/\bIdoso\b/g, "Cliente"], [/\bCuidadores\b/g, "Diaristas"], [/\bCuidador\b/g, "Diarista"],
    [/\bcuidadores\b/g, "diaristas"],
    [/\bidosos\b/g, "clientes"], [/\bidoso\b/g, "cliente"], [/\bFamília\b/g, "Minha casa"],
    [/\bequipe de cuidado\b/g, "equipe de limpeza"], [/\bQuem cuidou\b/g, "Quem limpou"],
  ];
  const speak = (text, line) => line === "cleaning" ? CLEANING_WORDS.reduce((t, [re, to]) => t.replace(re, to), text) : text;
  const lineChip = (line) => h("span", { class: `hc-chip hc-linechip line-${line || "care"}` }, LINE[line || "care"]);
  // Tema da limpeza (amarelo nos detalhes) quando a página é de uma diarista ou de um cliente de limpeza.
  // As telas do profissional e do cliente são escritas para o cuidado; na limpeza, a mesma tela fala "visita".
  const lineView = document.getElementById("view");
  if (lineView?.dataset.line === "cleaning") {
    document.body.classList.add("hc-line-cleaning");
    document.title = speak(document.title, "cleaning");
    const rewrite = (root) => {
      const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
      for (let n = walk.nextNode(); n; n = walk.nextNode()) {
        const t = speak(n.nodeValue, "cleaning");
        if (t !== n.nodeValue) n.nodeValue = t;
      }
    };
    new MutationObserver((muts) => muts.forEach((m) => m.addedNodes.forEach((n) => {
      if (n.nodeType === Node.TEXT_NODE) { const t = speak(n.nodeValue, "cleaning"); if (t !== n.nodeValue) n.nodeValue = t; }
      else if (n.nodeType === Node.ELEMENT_NODE) rewrite(n);
    }))).observe(document.body, { childList: true, subtree: true });
    rewrite(document.body);
    const logo = document.querySelector(".hc-apphead-logo, .hc-brandname img");
    if (logo) {
      // A luz da porta do símbolo acende em amarelo na limpeza.
      logo.src = logo.src.replace(/eca-(simbolo|logo)\.svg$/, "eca-$1-cleaner.svg");
      logo.after(h("span", { class: "hc-linebadge" }, "Cleaner"));
    }
  }
  const WEEKDAYS = ["", "Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"];
  const chip = (status, label) => h("span", { class: `hc-chip st-${status}` }, label || STATUS[status] || status);


  /* Ícones de traço fino (24 x 24, traço 1.6, sem cor: herdam a do texto), no estilo do I'm AFK.
     Ícone nunca vem sozinho quando a ação não é óbvia: vai com uma palavra, ou com aria-label. */
  const ICONS = {
    plus: ["M12 5v14", "M5 12h14"],
    lock: ["M7 11V8a5 5 0 0 1 10 0v3", "M5 11h14v10H5z"],
    repeat: ["M17 2l4 4-4 4", "M3 11V9a3 3 0 0 1 3-3h15", "M7 22l-4-4 4-4", "M21 13v2a3 3 0 0 1-3 3H3"],
    home: ["M3 10.5 12 3l9 7.5", "M5 9v12h14V9", "M10 21v-6h4v6"],
    calendar: ["M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z", "M3 10h18", "M8 3v4", "M16 3v4"],
    wallet: ["M5 6h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2z", "M3 10h18", "M15.5 15h2"],
    user: ["M12 4a4 4 0 1 1 0 8 4 4 0 0 1 0-8z", "M4 21c1.5-4 4.5-6 8-6s6.5 2 8 6"],
    people: ["M9 4.5a3.5 3.5 0 1 1 0 7 3.5 3.5 0 0 1 0-7z", "M2.5 20c.8-3.5 3.3-5.5 6.5-5.5s5.7 2 6.5 5.5", "M16 4.6a3.2 3.2 0 0 1 0 6.3", "M18 14.8c2 .6 3.2 2.4 3.6 5.2"],
    clock: ["M12 3a9 9 0 1 1 0 18 9 9 0 0 1 0-18z", "M12 7.5V12l3 2"],
    timer: ["M12 5a8 8 0 1 1 0 16 8 8 0 0 1 0-16z", "M12 9.5V13", "M9.5 2.5h5"],
    pin: ["M12 21s-7-6.2-7-11.5a7 7 0 0 1 14 0C19 14.8 12 21 12 21z", "M12 7a2.5 2.5 0 1 1 0 5 2.5 2.5 0 0 1 0-5z"],
    check: ["M5 12.5 10 17.5 19 7"],
    x: ["M6.5 6.5l11 11", "M17.5 6.5l-11 11"],
    camera: ["M4 8.5h3.2L9 6h6l1.8 2.5H20V19H4z", "M12 10.5a3 3 0 1 1 0 6 3 3 0 0 1 0-6z"],
    note: ["M6 3h8.5L19 7.5V21H6z", "M9.5 12h6", "M9.5 16h6"],
    alert: ["M12 3.5 2.8 19.5h18.4z", "M12 10v4", "M12 16.9v.2"],
    logout: ["M14 4h5v16h-5", "M9.5 8 5.5 12l4 4", "M5.5 12h10"],
    shield: ["M12 3 4.5 6v5.5c0 4.6 3.2 8.3 7.5 9.5 4.3-1.2 7.5-4.9 7.5-9.5V6z"],
    doc: ["M6 3h8.5L19 7.5V21H6z", "M14 3v5h5"],
    help: ["M12 3a9 9 0 1 1 0 18 9 9 0 0 1 0-18z", "M9.6 9.4a2.5 2.5 0 1 1 3.3 2.4c-.6.3-.9.8-.9 1.5v.4", "M12 16.8v.2"],
    location: ["M4 11 20 4l-7 16-2-7z"],
    chat: ["M4 5h16v11H9.5L5 20v-4H4z"],
    chart: ["M5 20v-8", "M12 20V5", "M19 20v-5", "M3 20.5h18"],
    phone: ["M8 3h8a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H8a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z", "M11 18h2"],
    mail: ["M4 6h16v12H4z", "M4.5 6.5 12 12l7.5-5.5"],
    arrow: ["M5 12h14", "M13 6l6 6-6 6"],
    list: ["M9 6h11", "M9 12h11", "M9 18h11", "M4.5 6h.1", "M4.5 12h.1", "M4.5 18h.1"],
    copy: ["M9 9h11v11H9z", "M15 9V4H4v11h5"],
    link: ["M10 14a4 4 0 0 0 5.7 0l3-3A4 4 0 0 0 13 5.3l-1 1", "M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"],
    // Perfil (entrevista): experiência, formação, especialidades, jeito, idiomas e os selos.
    star: ["M12 3.5l2.6 5.3 5.8.8-4.2 4.1 1 5.8-5.2-2.7-5.2 2.7 1-5.8-4.2-4.1 5.8-.8z"],
    cap: ["M2.5 9 12 4.5 21.5 9 12 13.5z", "M6.5 11v4.5c1.5 1.6 3.4 2.4 5.5 2.4s4-.8 5.5-2.4V11", "M21.5 9v5"],
    heart: ["M12 20s-7.5-4.6-7.5-10.2A4.3 4.3 0 0 1 12 7a4.3 4.3 0 0 1 7.5 2.8C19.5 15.4 12 20 12 20z"],
    spark: ["M12 3v4", "M12 17v4", "M3 12h4", "M17 12h4", "M12 8.5l1.2 2.3 2.3 1.2-2.3 1.2L12 15.5l-1.2-2.3L8.5 12l2.3-1.2z"],
    globe: ["M12 3a9 9 0 1 1 0 18 9 9 0 0 1 0-18z", "M3 12h18", "M12 3c2.5 2.6 3.7 5.6 3.7 9s-1.2 6.4-3.7 9c-2.5-2.6-3.7-5.6-3.7-9S9.5 5.6 12 3z"],
    badge: ["M12 3l2.2 1.6 2.7-.2.9 2.6 2.2 1.6-.9 2.6.9 2.6-2.2 1.6-.9 2.6-2.7-.2L12 21l-2.2-1.6-2.7.2-.9-2.6L4 15.4l.9-2.6L4 10.2l2.2-1.6.9-2.6 2.7.2z", "M9 12l2 2 4-4"],
    nosmoke: ["M3 15h12v3H3z", "M18 15v3", "M21 15v3", "M4 4l16 16"],
    paw: ["M7 9.5a1.6 2 0 1 1 0-.1", "M10.5 6.5a1.6 2 0 1 1 0-.1", "M14.5 6.5a1.6 2 0 1 1 0-.1", "M18 9.5a1.6 2 0 1 1 0-.1", "M12.5 12c2.6 0 5 2.8 5 5.1 0 1.6-1.3 2.4-2.7 2.4-1 0-1.4-.5-2.3-.5s-1.3.5-2.3.5c-1.4 0-2.7-.8-2.7-2.4 0-2.3 2.4-5.1 5-5.1z"],
    moon: ["M19.5 14.5A8 8 0 0 1 9.5 4.5a8 8 0 1 0 10 10z"],
    car: ["M4 16.5V12l2-5h12l2 5v4.5z", "M4 12h16", "M7.5 19v-2.5", "M16.5 19v-2.5", "M7 14.3h.1", "M17 14.3h.1"],
    edit: ["M4 20h4L19 9l-4-4L4 16z", "M13.5 6.5l4 4"],
    // Companhia: motivos da visita e o carinho (mão segurando um coração).
    care: ["M12 12.8s-4.8-2.8-4.8-6a2.4 2.4 0 0 1 4.8-1.2 2.4 2.4 0 0 1 4.8 1.2c0 3.2-4.8 6-4.8 6z",
           "M2.5 15.2H6l3.5 2h4.6a1.5 1.5 0 0 0 0-3H11", "M14.1 17.2l5.1-2.5a1.6 1.6 0 0 1 1.8 2.6L16.6 21H6.3l-3.8-2.2"],
    coffee: ["M4.5 9h11v4.5a5 5 0 0 1-5 5h-1a5 5 0 0 1-5-5z", "M15.5 10.5h1.5a2.5 2.5 0 0 1 0 5h-1.7", "M8 3.5v2.5", "M12 3.5v2.5", "M3 21h15"],
    steth: ["M6 3.5V8a4 4 0 0 0 8 0V3.5", "M10 12v2.5a5 5 0 0 0 10 0V13", "M21.5 11a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0z"],
    cart: ["M3 4h2.2l2.3 11h10.7l2-8H6.3", "M10 19.8a1.3 1.3 0 1 1-2.6 0 1.3 1.3 0 0 1 2.6 0z", "M18.3 19.8a1.3 1.3 0 1 1-2.6 0 1.3 1.3 0 0 1 2.6 0z"],
    sun: ["M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0z", "M12 2.5v2", "M12 19.5v2", "M2.5 12h2", "M19.5 12h2", "M5.3 5.3l1.4 1.4", "M17.3 17.3l1.4 1.4", "M5.3 18.7l1.4-1.4", "M17.3 6.7l1.4-1.4"],
    food: ["M7 3v18", "M4.5 3v4.5a2.5 2.5 0 0 0 5 0V3", "M17 21V3c-2 1.2-3 3.5-3 7v3h3"],
    walk: ["M13 4.5a1.5 1.5 0 1 1 0-.1", "M10 21l2-6 2.5 2.5V21", "M8 12l2.5-4 3 1.5 2 3", "M10.5 8 9 15"],
  };
  const SVG = "http://www.w3.org/2000/svg";
  function icon(name, cls = "") {
    const svg = document.createElementNS(SVG, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("class", `hc-ic ${cls}`.trim());
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    for (const d of ICONS[name] || []) {
      const p = document.createElementNS(SVG, "path");
      p.setAttribute("d", d);
      svg.append(p);
    }
    return svg;
  }
  /* Uma linha curta com ícone na frente: "relógio 07:00–15:00", "pino endereço". */
  const meta = (name, ...text) => h("p", { class: "hc-meta" }, icon(name), h("span", {}, ...text));
  /* Barras de navegação feitas no template: cada link com data-icon ganha o ícone. */
  for (const a of document.querySelectorAll("[data-icon]")) a.prepend(icon(a.dataset.icon));

  /* Foto do profissional num círculo; sem foto, as iniciais. */
  function avatar(p, size = "md") {
    const initials = (p.name || "?").split(" ").filter(Boolean).slice(0, 2).map((w) => w[0]).join("").toUpperCase();
    return p.photo_url
      ? h("img", { class: `hc-avatar hc-avatar-${size}`, src: p.photo_url, alt: `Foto de ${p.name}`, loading: "lazy" })
      : h("span", { class: `hc-avatar hc-avatar-${size} hc-avatar-empty`, role: "img", "aria-label": p.name }, initials);
  }

  /* Cartão do perfil (resposta de /caregivers/<id>/profile ou /my/profile.card): foto, nome, categoria,
     a apresentação e as respostas da entrevista com ícones. */
  function profileCard(c, ...actions) {
    return h("article", { class: "hc-profile" },
      h("header", { class: "hc-profile-head" }, avatar(c, "lg"),
        h("div", {}, h("h2", {}, c.name),
          h("div", { class: "hc-chips" }, c.category ? h("span", { class: "hc-chip hc-chip-mist" }, CATEGORY[c.category] || c.category) : null,
            c.facts.map((f) => h("span", { class: "hc-chip hc-chip-mist" }, icon(f.icon), f.text))))),
      c.bio ? h("p", { class: "hc-profile-bio" }, c.bio) : null,
      c.badges.length ? h("ul", { class: "hc-badges" }, c.badges.map((b) => h("li", {}, icon(b.icon || "check"), h("span", {}, b.label)))) : null,
      c.groups.map((g) => h("section", { class: "hc-profile-group" },
        h("h3", { class: "hc-meta" }, icon(g.icon), h("span", {}, g.title)),
        h("ul", { class: "hc-chips" }, g.items.map((t) => h("li", { class: "hc-chip hc-chip-mist" }, t))))),
      !c.done && !c.bio && !c.groups.length && !c.facts.length ? h("p", { class: "hc-muted" }, "Perfil ainda não preenchido.") : null,
      ...actions);
  }

  /* ---------------------------------------------------------------- telas de perfil (20/12/2026)
     Uma leitura de cima para baixo: quem é (foto grande e nome), quando você vai (cartão em destaque),
     os fatos do dia a dia logo abaixo, sem título (já são o perfil), o que fazer (lista com check),
     e por último o que ajuda na conversa. Painéis em vidro neutro, sem cor (pedido do Rodrigo, 20/12). */
  const ATTN_ICON = { saude: "heart", comida: "food", mobilidade: "walk", preferencia: "user", atencao: "alert", produtos: "spark" };
  const ATTN_KIND = { saude: "Saúde", comida: "Comida", mobilidade: "Mobilidade", preferencia: "Banho e troca", atencao: "Cuidado", produtos: "Produtos" };
  function panel(title, ic, cls, ...body) {
    return h("section", { class: `hc-panel ${cls || ""}`.trim() },
      title ? h("h2", { class: "hc-panel-title" }, h("span", {}, title)) : null, ...body);
  }
  const rowsList = (items) => h("ul", { class: "hc-attn" }, items.map((it) =>
    h("li", {}, h("span", { class: "hc-attn-ic" }, icon(it.icon || "check")),
      h("span", {}, h("strong", {}, it.label), it.kind ? h("small", {}, it.kind) : null))));
  const checkList = (items) => h("ul", { class: "hc-checks" }, items.map((t) => h("li", {}, icon("check"), h("span", {}, t))));
  const chipsOf = (items) => h("ul", { class: "hc-chips" }, items.map((t) => h("li", { class: "hc-chip hc-chip-mist" }, t)));
  function hero(c, sub, chips) {
    return h("header", { class: "hc-hero" }, avatar(c, "xl"), h("h1", {}, c.name),
      sub ? h("p", { class: "hc-hero-sub" }, sub) : null,
      chips && chips.length ? h("div", { class: "hc-chips hc-hero-chips" }, chips) : null);
  }
  function nextCard(label, at, lines) {
    return h("section", { class: "hc-nextcard" }, h("span", { class: "hc-nextcard-label" }, label),
      at ? h("strong", { class: "hc-nextcard-when" }, dayTime(at)) : null, ...lines.filter(Boolean));
  }

  /* Perfil do idoso ou da casa (resposta de elder.card). x: care_level, next_at, address, done, tasks,
     forCaregiver (fala "você"), actions (botões no fim). */
  function elderView(c, x = {}) {
    const casa = c.line === "cleaning";
    const fact = (id) => (c.facts.find((f) => f.id === id) || {}).text;
    const group = (id) => (c.groups.find((g) => g.id === id) || {}).items || [];
    const out = [];
    const call = fact("chamar");
    const small = ["tipo", "quartos", "banheiros"].map(fact).filter(Boolean);
    out.push(hero(c, call ? `Gosta de ser chamad${/^dona |^sra/i.test(c.name) ? "a" : /^seu |^sr/i.test(c.name) ? "o" : "o(a)"} de ${call}` : small.join(" · "),
      [x.care_level && !casa ? h("span", { class: "hc-chip hc-chip-mist" }, icon("shield"), x.care_level) : null].filter(Boolean)));
    if (x.forCaregiver && (x.next_at || x.done)) {
      out.push(nextCard(casa ? "Sua próxima visita" : "Seu próximo plantão", x.next_at, [
        x.address ? h("a", { class: "hc-nextcard-line", href: `https://maps.apple.com/?q=${encodeURIComponent(x.address)}`, target: "_blank", rel: "noopener" }, icon("pin"), h("span", {}, x.address)) : null,
        x.done ? h("span", { class: "hc-nextcard-line" }, icon("check"), h("span", {}, `Você já foi ${x.done} ${x.done === 1 ? "vez" : "vezes"}`)) : null]));
    }
    // Fatos: saúde, mobilidade, comida, preferência e a casa (animal, fumante, escada...), sem título.
    const attn = [];
    for (const t of group("saude")) attn.push({ label: t, kind: ATTN_KIND.saude, icon: ATTN_ICON.saude });
    for (const id of ["mobilidade", "preferencia", "produtos"]) if (fact(id)) attn.push({ label: fact(id), kind: ATTN_KIND[id], icon: ATTN_ICON[id] });
    for (const t of group("comida")) if (t !== "Come de tudo") attn.push({ label: t, kind: ATTN_KIND.comida, icon: ATTN_ICON.comida });
    for (const t of group("atencao")) attn.push({ label: t, kind: ATTN_KIND.atencao, icon: ATTN_ICON.atencao });
    for (const b of c.badges) attn.push({ label: b.label, kind: "Casa", icon: b.icon || "home" });
    if (attn.length) out.push(panel(null, null, "hc-panel-facts", rowsList(attn)));
    const help = casa ? group("prioridades") : group("ajuda");
    if (help.length) out.push(panel(casa ? "Na visita" : "Precisa de ajuda com", "check", "", checkList(help)));
    if (c.bio) out.push(panel(casa ? "Recado" : "Quem é", "note", "", h("p", { class: "hc-panel-text" }, c.bio)));
    const talk = [...group("jeito"), ...group("gostos")];
    if (talk.length) {
      out.push(panel("Para puxar conversa", "chat", "",
        group("jeito").length ? h("div", { class: "hc-panel-sub" }, h("span", {}, "Jeito"), chipsOf(group("jeito"))) : null,
        group("gostos").length ? h("div", { class: "hc-panel-sub" }, h("span", {}, "Gosta de"), chipsOf(group("gostos"))) : null));
    }
    if (!attn.length && !help.length && !c.bio && !talk.length) {
      out.push(h("section", { class: "hc-card hc-quiet" }, meta("note", casa ? "O cliente ainda não contou como é a casa." : "A família ainda não contou sobre esta pessoa.")));
    }
    if (x.tasks && x.tasks.length) {
      out.push(panel("Rotina", "list", "", h("ol", { class: "hc-routine" }, x.tasks.map((t) =>
        h("li", {}, h("span", { class: "hc-routine-time" }, t.time || "—"),
          h("span", {}, t.title, t.required ? null : h("small", {}, " opcional")))))));
    }
    if (x.actions) out.push(...x.actions);
    return h("div", { class: "hc-profile-page" }, ...out);
  }

  /* Perfil do profissional visto pela família (profile.card + "with" da API da família). */
  function proView(c, withs = [], x = {}) {
    const out = [];
    const exp = c.facts.find((f) => f.id === "experiencia");
    out.push(hero(c, null, [h("span", { class: "hc-chip hc-chip-mist" }, CATEGORY[c.category] || c.category),
      exp ? h("span", { class: "hc-chip hc-chip-mist" }, icon("star"), exp.text) : null].filter(Boolean)));
    for (const w of withs) {
      const who = x.many ? ` · ${w.patient_name.split(" ").slice(0, 2).join(" ")}` : "";
      if (w.here || w.next_at || w.done) {
        out.push(nextCard(w.here ? `Na casa agora${who}` : `Próximo plantão${who}`, w.here ? null : w.next_at, [
          w.done ? h("span", { class: "hc-nextcard-line" }, icon("check"), h("span", {}, `Já ${x.casa ? "veio" : "cuidou"} ${w.done} ${w.done === 1 ? "vez" : "vezes"}`)) : null]));
      }
      if (w.matches.length) {
        out.push(panel(`Combina com ${x.casa ? "a casa" : w.patient_name.split(" ").slice(0, 2).join(" ")}`, "spark", "", checkList(w.matches)));
      }
    }
    if (c.bio) out.push(panel("Apresentação", "note", "", h("p", { class: "hc-panel-text" }, c.bio)));
    if (c.badges.length) out.push(panel("Também", "badge", "", rowsList(c.badges.map((b) => ({ label: b.label, icon: b.icon || "check" })))));
    const groups = c.groups.filter((g) => g.items.length);
    if (groups.length) {
      out.push(panel("Experiência", "star", "", ...groups.map((g) => h("div", { class: "hc-panel-sub" }, h("span", {}, g.title), chipsOf(g.items)))));
    }
    if (!c.bio && !groups.length && !c.badges.length) out.push(h("p", { class: "hc-muted" }, "Perfil ainda não preenchido."));
    return h("div", { class: "hc-profile-page" }, ...out);
  }

  function field(label, input) { return h("label", { class: "hc-field" }, h("span", {}, label), input); }

  function formData(form) {
    const out = {};
    for (const el of form.elements) {
      if (!el.name || el.disabled) continue;
      if (el.type === "checkbox") out[el.name] = el.checked;
      else if (el.value === "") continue;
      else if (el.dataset.type === "int") out[el.name] = parseInt(el.value, 10);
      else if (el.dataset.type === "float") out[el.name] = parseFloat(el.value.replace(",", "."));
      else if (el.dataset.type === "money") out[el.name] = Math.round(parseFloat(el.value.replace(/\./g, "").replace(",", ".")) * 100);
      else out[el.name] = el.value;
    }
    return out;
  }

  function logout() {
    const f = h("form", { method: "post", action: "/logout" });
    document.body.append(f);
    f.submit();
  }

  return { api, get, post, patch, put, del, h, clear, toast, act, time, day, date, dayTime, range, money, localDate,
           STATUS, CATEGORY, LINE, LINE_OF, speak, lineChip, WEEKDAYS, chip, field, formData, logout, TZ, icon, meta,
           avatar, profileCard, elderView, proView };
})();
