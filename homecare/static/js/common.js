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
           STATUS, CATEGORY, LINE, LINE_OF, speak, lineChip, WEEKDAYS, chip, field, formData, logout, TZ };
})();
