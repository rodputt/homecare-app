/* Painel da equipe (admin e coordenação). Rotas por #hash; cada tela busca os dados na API. */
"use strict";
(() => {
  const { h, clear, get, post, patch, put, act, toast, chip, field, formData, time, day, date, dayTime, range,
          money, localDate, STATUS, CATEGORY, WEEKDAYS } = HC;
  const view = document.getElementById("view");
  const ROLE = view.dataset.role;
  const IS_ADMIN = ROLE === "admin";
  const drawerRoot = document.getElementById("drawer-root");

  const catOptions = (selected) => Object.entries(CATEGORY).map(([v, l]) => h("option", { value: v, selected: v === selected }, l));
  const reais = (cents) => cents === null || cents === undefined ? "" : (cents / 100).toFixed(2).replace(".", ",");
  const table = (head, rows) => h("div", { class: "hc-tablewrap" }, h("table", { class: "hc-table" },
    h("thead", {}, h("tr", {}, head.map((c) => h("th", {}, c)))), h("tbody", {}, rows)));
  const empty = (text) => h("p", { class: "hc-muted" }, text);
  const btn = (label, onclick, cls = "") => h("button", { class: `hc-btn ${cls}`, type: "button", onclick }, label);

  // ------------------------------------------------------------------ roteamento
  const routes = {
    inicio: home, agenda: agenda, idosos: patients, idoso: patient, cuidadores: caregivers, cuidador: caregiver,
    pagamentos: payments, periodo: period, whatsapp: whatsapp, equipe: staff,
  };
  async function render() {
    const [name, id] = (location.hash.replace(/^#\//, "") || "inicio").split("/");
    const fn = routes[name] || home;
    for (const a of document.querySelectorAll(".hc-header nav a")) {
      const target = a.getAttribute("href").slice(2);
      a.toggleAttribute("aria-current", target === name || (name === "idoso" && target === "idosos") ||
        (name === "cuidador" && target === "cuidadores") || (name === "periodo" && target === "pagamentos"));
      if (a.hasAttribute("aria-current")) a.setAttribute("aria-current", "page");
    }
    clear(view, empty("Carregando…"));
    try {
      await fn(id ? parseInt(id, 10) : undefined);
    } catch (e) {
      clear(view, h("div", { class: "hc-msg hc-err", role: "alert" }, e.message));
    }
  }
  window.addEventListener("hashchange", render);

  // ------------------------------------------------------------------ início: o que fazer agora + números
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
  const CAT_PLURAL = { cuidador: "cuidadores", tecnico_enfermagem: "técnicos de enfermagem", enfermeiro: "enfermeiros" };
  const TEAM_STATE = {
    on_shift: { label: "Em plantão agora", cls: "seg-info" },
    available: { label: "Disponíveis agora", cls: "seg-ok" },
    off_hours: { label: "Fora do horário", cls: "seg-muted" },
    time_off: { label: "De folga ou férias", cls: "seg-warn" },
  };

  // Barra empilhada: cada segmento cresce na proporção do número (flex-grow via CSSOM; a CSP proíbe style=).
  function bar(segments, label) {
    const total = segments.reduce((a, s) => a + s.n, 0);
    const el = h("div", { class: "hc-bar", role: "img", "aria-label": label });
    if (!total) el.append(h("span", { class: "hc-bar-seg seg-muted", title: "sem plantões" }));
    for (const s of segments) {
      if (!s.n) continue;
      const seg = h("span", { class: `hc-bar-seg ${s.cls}`, title: `${s.label}: ${s.n}` });
      seg.style.flexGrow = String(s.n);
      el.append(seg);
    }
    return el;
  }
  function meter(pct, cls) {
    const wrap = h("div", { class: "hc-meter" });
    const fill = h("span", { class: `hc-meter-fill ${cls}` });
    fill.style.width = `${Math.min(100, Math.max(0, pct))}%`;
    wrap.append(fill);
    return wrap;
  }
  const legend = (items) => h("div", { class: "hc-legend" }, items.map(([cls, label]) =>
    h("span", {}, h("span", { class: `hc-swatch ${cls}`, "aria-hidden": "true" }), label)));
  const stat = (n, label, sub, cls = "") => h("div", { class: `hc-card hc-stat ${cls}` },
    h("div", { class: "hc-kpi-label" }, label), h("div", { class: "hc-kpi" }, n), sub ? h("div", { class: "hc-small hc-muted" }, sub) : null);
  const panel = (title, ...body) => h("section", { class: "hc-card hc-panel" }, h("h2", {}, title), ...body);

  function todo(a) {
    // Cada pendência: gravidade (alert/warn/info), texto, botão que leva aonde se resolve.
    const t = [];
    const go = (hash) => () => { location.hash = hash; };
    if (a.gaps_24h) t.push(["alert", `${plural(a.gaps_24h, "plantão", "plantões")} nas próximas 24h sem ninguém confirmado`, "Escalar agora", go("#/agenda")]);
    if (a.today.late) t.push(["alert", `${plural(a.today.late, "profissional não fez", "profissionais não fizeram")} check-in no horário hoje`, "Ver agenda", go("#/agenda")]);
    if (a.incidents.high) t.push(["alert", `${plural(a.incidents.high, "ocorrência grave aberta", "ocorrências graves abertas")}`, "Ver ocorrências", () => document.getElementById("ocorrencias")?.scrollIntoView()]);
    const p = a.payments;
    if (p) {
      if (p.failed_n) t.push(["alert", `${plural(p.failed_n, "Pix falhou", "Pix falharam")}: confira a chave e reenvie`, "Abrir pagamentos", go("#/pagamentos")]);
      if (p.disputes_open) t.push(["warn", `${plural(p.disputes_open, "contestação de pagamento", "contestações de pagamento")} esperando resposta`, "Responder", go("#/pagamentos")]);
      if (p.pending_n) t.push(["warn", `${plural(p.pending_n, "plantão realizado", "plantões realizados")} para aprovar (${money(p.pending_cents)})`, "Aprovar", go("#/pagamentos")]);
      if (p.approved_n) t.push(["info", `${money(p.approved_cents)} aprovados ainda fora de um período: feche o período para pagar`, "Fechar período", go("#/pagamentos")]);
      if (p.to_send_n) t.push(["warn", `${plural(p.to_send_n, "Pix pronto", "Pix prontos")} para enviar (${money(p.to_send_cents)})`, "Enviar Pix", go("#/pagamentos")]);
      if (p.without_pix) t.push(["info", `${plural(p.without_pix, "profissional sem", "profissionais sem")} chave Pix cadastrada`, "Ver equipe", go("#/cuidadores")]);
    }
    if (a.coverage.open + a.coverage.offered - a.gaps_24h > 0) t.push(["info", `${plural(a.coverage.open + a.coverage.offered, "plantão", "plantões")} da semana ainda sem confirmação`, "Abrir agenda", go("#/agenda")]);
    if (a.patients.without_plan.length) t.push(["info", `${plural(a.patients.without_plan.length, "idoso ativo sem", "idosos ativos sem")} plano de cuidado (${a.patients.without_plan.map((x) => x.name).join(", ")})`, "Criar plano", go(`#/idoso/${a.patients.without_plan[0].id}`)]);
    if (a.team.without_availability) t.push(["info", `${plural(a.team.without_availability, "profissional sem", "profissionais sem")} disponibilidade cadastrada (não aparece como candidato)`, "Ver equipe", go("#/cuidadores")]);
    if (a.team.invited) t.push(["info", `${plural(a.team.invited, "convite ainda não aceito", "convites ainda não aceitos")}`, "Ver equipe", go("#/cuidadores")]);
    if (a.whatsapp.failed) t.push(["warn", `${plural(a.whatsapp.failed, "mensagem de WhatsApp falhou", "mensagens de WhatsApp falharam")} nas últimas 24h`, "Ver WhatsApp", go("#/whatsapp")]);
    return t;
  }

  async function home() {
    const [a, gaps, incidents] = await Promise.all([
      get("/api/v1/analytics/overview"), get("/api/v1/schedule/gaps?days=7"), get("/api/v1/incidents?open=1"),
    ]);
    const tasks = todo(a);
    const T = a.team, C = a.coverage, P = a.patients, D = a.today, L = a.last_30_days;
    const hello = new Intl.DateTimeFormat("pt-BR", { weekday: "long", day: "numeric", month: "long", timeZone: "America/Sao_Paulo" }).format(new Date());

    const todoPanel = h("section", { class: "hc-card hc-panel hc-todo" },
      h("h2", {}, tasks.length ? `O que fazer agora (${tasks.length})` : "O que fazer agora"),
      tasks.length ? h("ol", { class: "hc-todolist" }, tasks.map(([sev, text, label, fn]) =>
        h("li", { class: `hc-todo-${sev}` }, h("span", { class: "hc-todo-dot", "aria-hidden": "true" }),
          h("span", { class: "hc-todo-text" }, text), btn(label, fn, sev === "alert" ? "hc-sm" : "hc-sm hc-ghost"))))
        : h("p", { class: "hc-muted" }, "Tudo em dia. Nenhuma pendência na escala, nas ocorrências ou nos pagamentos."));

    const stats = h("div", { class: "hc-grid hc-stats" },
      stat(T.total, "Profissionais ativos", Object.entries(T.by_category).filter(([, n]) => n).map(([c, n]) => `${n} ${n === 1 ? CATEGORY[c].toLowerCase() : CAT_PLURAL[c]}`).join(" · ") || "ninguém cadastrado"),
      stat(P.by_status.active, "Idosos atendidos", [P.by_status.paused ? `${P.by_status.paused} pausados` : "", P.by_status.discharged ? `${P.by_status.discharged} com alta` : ""].filter(Boolean).join(" · ") || "nenhum pausado"),
      stat(`${C.pct}%`, "Escala coberta (7 dias)", `${C.covered} de ${C.total} plantões confirmados · ${C.hours} h`, C.pct < 80 ? "hc-alert" : C.pct < 95 ? "hc-warnbox" : "hc-highlight"),
      stat(T.now.available, "Disponíveis agora", `${T.now.on_shift} em plantão · ${T.now.time_off} de folga`),
      stat(D.total, "Plantões hoje", `${D.in_progress} em andamento · ${D.done} encerrados · ${D.upcoming} por vir${D.late ? ` · ${D.late} atrasados` : ""}`, D.late ? "hc-alert" : ""));

    const coverageRows = C.days.map((d) => h("div", { class: "hc-barrow" },
      h("span", { class: "hc-barlabel" }, day(d.date + "T12:00:00")),
      bar([{ n: d.covered, cls: "seg-ok", label: "Confirmados" }, { n: d.offered, cls: "seg-warn", label: "Aguardando resposta" },
           { n: d.open, cls: "seg-alert", label: "Sem ninguém" }], `${day(d.date + "T12:00:00")}: ${d.covered} confirmados, ${d.offered} aguardando, ${d.open} sem ninguém`),
      h("span", { class: "hc-barvalue" }, d.total ? `${d.covered}/${d.total}` : "—")));
    const coveragePanel = panel("Cobertura da escala, próximos 7 dias",
      legend([["seg-ok", "Confirmado"], ["seg-warn", "Aguardando resposta"], ["seg-alert", "Sem ninguém"]]),
      h("div", { class: "hc-bars" }, coverageRows));

    const teamPanel = panel("Equipe agora",
      bar(Object.entries(TEAM_STATE).map(([k, v]) => ({ n: T.now[k], cls: v.cls, label: v.label })), "Situação da equipe agora"),
      h("ul", { class: "hc-statelist" }, Object.entries(TEAM_STATE).map(([k, v]) =>
        h("li", {}, h("span", { class: `hc-swatch ${v.cls}`, "aria-hidden": "true" }), h("span", {}, v.label), h("strong", {}, T.now[k])))),
      T.people.filter((p) => p.state === "available").length
        ? h("p", { class: "hc-small" }, h("strong", {}, "Livres agora: "), T.people.filter((p) => p.state === "available").map((p) => `${p.name} (${CATEGORY[p.category]})`).join(", "))
        : null);

    const loadPanel = panel("Carga da semana por profissional",
      h("p", { class: "hc-small hc-muted" }, "Horas escaladas nesta semana contra o limite do contrato (40 h no padrão)."),
      T.people.length ? h("div", { class: "hc-bars" }, [...T.people].sort((x, y) => y.week_pct - x.week_pct).map((p) =>
        h("a", { class: "hc-barrow hc-barlink", href: `#/cuidador/${p.id}` },
          h("span", { class: "hc-barlabel" }, p.name),
          meter(p.week_pct, p.week_pct >= 100 ? "seg-alert" : p.week_pct >= 85 ? "seg-warn" : "seg-ok"),
          h("span", { class: "hc-barvalue" }, `${Math.round(p.week_minutes / 60)} h / ${Math.round(p.max_weekly_minutes / 60)} h`)))) : empty("Ninguém cadastrado."));

    const patientsPanel = panel("Cobertura por idoso (7 dias)",
      C.patients.length ? h("div", { class: "hc-bars" }, C.patients.map((p) => {
        const pct = Math.round(100 * p.covered / p.total);
        return h("a", { class: "hc-barrow hc-barlink", href: `#/idoso/${p.id}` },
          h("span", { class: "hc-barlabel" }, p.name), meter(pct, pct < 80 ? "seg-alert" : pct < 100 ? "seg-warn" : "seg-ok"),
          h("span", { class: "hc-barvalue" }, `${p.covered}/${p.total}`));
      })) : empty("Nenhum plantão nos próximos 7 dias."));

    const p = a.payments;
    const payPanel = p ? panel("Pagamentos",
      h("ol", { class: "hc-steps" },
        h("li", { class: p.pending_n ? "hc-step-now" : "" }, h("strong", {}, "1. Aprovar"), h("span", {}, plural(p.pending_n, "plantão", "plantões")), h("span", { class: "hc-small" }, money(p.pending_cents))),
        h("li", { class: p.approved_n ? "hc-step-now" : "" }, h("strong", {}, "2. Fechar"), h("span", {}, plural(p.approved_n, "aprovado", "aprovados")), h("span", { class: "hc-small" }, money(p.approved_cents))),
        h("li", { class: p.to_send_n ? "hc-step-now" : "" }, h("strong", {}, "3. Pagar"), h("span", {}, plural(p.to_send_n, "repasse", "repasses")), h("span", { class: "hc-small" }, money(p.to_send_cents)))),
      h("p", { class: "hc-small hc-muted" }, `Pago nos últimos 30 dias: ${money(p.paid_30d_cents)}` + (p.processing_n ? ` · ${p.processing_n} Pix em processamento` : "")),
      btn("Abrir pagamentos", () => { location.hash = "#/pagamentos"; }, "hc-sm")) : null;

    const monthPanel = panel("Últimos 30 dias",
      h("ul", { class: "hc-statelist" },
        h("li", {}, h("span", {}, "Plantões realizados"), h("strong", {}, L.done)),
        h("li", {}, h("span", {}, "Horas de cuidado"), h("strong", {}, L.hours)),
        h("li", {}, h("span", {}, "Faltas (sem check-in)"), h("strong", {}, L.no_show)),
        h("li", {}, h("span", {}, "Ocorrências registradas"), h("strong", {}, L.incidents)),
        h("li", {}, h("span", {}, "Ocorrências abertas"), h("strong", {}, a.incidents.open))));

    clear(view,
      h("div", { class: "hc-row hc-between" }, h("h1", {}, "Início"), h("span", { class: "hc-muted" }, hello)),
      todoPanel, stats,
      h("div", { class: "hc-dash" }, coveragePanel, teamPanel, loadPanel, patientsPanel, payPanel, monthPanel),
      h("h2", {}, "Buracos na escala (7 dias)"),
      gaps.length ? table(["Quando", "Idoso", "Categoria", "Situação", "Urgência", ""], gaps.map((g) =>
        h("tr", {}, h("td", {}, range(g.starts_at, g.ends_at)), h("td", {}, g.patient_name), h("td", {}, CATEGORY[g.required_category]),
          h("td", {}, chip(g.status), g.caregiver_name ? ` ${g.caregiver_name}` : ""),
          h("td", {}, h("span", { class: `hc-chip urg-${g.urgency}` }, { critical: "menos de 6h", high: "menos de 24h", medium: "menos de 72h", low: "mais de 72h" }[g.urgency])),
          h("td", {}, btn("Escalar", () => openShift(g.id), "hc-sm"))))) : empty("Nenhum buraco nos próximos 7 dias."),
      h("h2", { id: "ocorrencias" }, "Ocorrências abertas"),
      incidents.length ? table(["Quando", "Idoso", "Gravidade", "Descrição", "Por", ""], incidents.map((i) =>
        h("tr", {}, h("td", {}, dayTime(i.created_at)), h("td", {}, i.patient_name),
          h("td", {}, h("span", { class: `hc-chip ${i.severity === "high" ? "urg-critical" : i.severity === "medium" ? "urg-medium" : "urg-low"}` },
            { high: "alta", medium: "média", low: "baixa" }[i.severity])),
          h("td", {}, i.description), h("td", {}, i.reported_by_name),
          h("td", {}, btn("Resolver", (e) => act(e.target, async () => { await post(`/api/v1/incidents/${i.id}/resolve`); render(); }, "Ocorrência resolvida"), "hc-sm hc-ghost"))))) :
        empty("Nenhuma ocorrência aberta."));
  }

  // ------------------------------------------------------------------ agenda semanal
  let weekStart = null;
  function mondayOf(d) {
    const x = new Date(d.getTime());
    const wd = (x.getUTCDay() + 6) % 7;
    x.setUTCDate(x.getUTCDate() - wd);
    return x;
  }
  async function agenda() {
    if (!weekStart) weekStart = mondayOf(new Date(localDate(new Date()) + "T12:00:00Z"));
    const days = [...Array(7)].map((_, i) => { const d = new Date(weekStart); d.setUTCDate(d.getUTCDate() + i); return d.toISOString().slice(0, 10); });
    const [data, pats] = await Promise.all([get(`/api/v1/schedule?from=${days[0]}&to=${days[6]}`), get("/api/v1/patients")]);
    const byPatient = {};
    for (const [d, list] of Object.entries(data.days)) for (const s of list) ((byPatient[s.patient_id] ||= {})[d] ||= []).push(s);
    const active = pats.filter((p) => p.status === "active" || byPatient[p.id]);
    const move = (n) => { weekStart.setUTCDate(weekStart.getUTCDate() + 7 * n); agenda().catch((e) => toast(e.message, "err")); };
    const rows = active.map((p) => h("tr", {}, h("th", {}, h("a", { href: `#/idoso/${p.id}` }, p.name)),
      days.map((d) => h("td", {}, (byPatient[p.id]?.[d] || []).map((s) =>
        h("button", { class: `hc-shift st-${s.status}`, type: "button", onclick: () => openShift(s.id) },
          `${time(s.starts_at)}–${time(s.ends_at)}`, h("br"), s.caregiver_name || STATUS[s.status]))))));
    clear(view,
      h("div", { class: "hc-row hc-between" }, h("h1", {}, "Agenda da semana"),
        h("div", { class: "hc-row" }, btn("← Anterior", () => move(-1), "hc-ghost hc-sm"),
          h("strong", {}, `${date(days[0])} a ${date(days[6])}`), btn("Próxima →", () => move(1), "hc-ghost hc-sm"),
          btn("+ Plantão avulso", () => extraShiftForm(pats), "hc-sm"))),
      h("p", { class: "hc-muted hc-small" }, "Vermelho: sem ninguém. Amarelo: convocado, aguardando resposta. Verde: confirmado. Azul: em andamento ou realizado."),
      active.length ? h("div", { class: "hc-tablewrap" }, h("table", { class: "hc-table hc-week" },
        h("thead", {}, h("tr", {}, h("th", {}, "Idoso"), days.map((d) => h("th", {}, day(d + "T12:00:00Z"))))),
        h("tbody", {}, rows))) : empty("Cadastre um idoso e o plano de cuidado para ver a agenda."));
  }

  function extraShiftForm(pats) {
    const form = h("form", { class: "hc-form" },
      field("Idoso", h("select", { name: "patient_id", "data-type": "int", required: true }, pats.filter((p) => p.status === "active").map((p) => h("option", { value: p.id }, p.name)))),
      field("Início", h("input", { type: "datetime-local", name: "starts", required: true })),
      field("Fim", h("input", { type: "datetime-local", name: "ends", required: true })),
      field("Categoria", h("select", { name: "category" }, catOptions("cuidador"))),
      h("button", { class: "hc-btn", type: "submit" }, "Criar plantão"));
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const d = formData(form);
      const iso = (v) => `${v}:00-03:00`;
      act(form.querySelector("button"), async () => {
        const s = await post("/api/v1/shifts", { patient_id: d.patient_id, starts_at: iso(d.starts), ends_at: iso(d.ends), category: d.category });
        closeDrawer(); openShift(s.id); agenda();
      }, "Plantão criado");
    });
    drawer(h("h2", {}, "Plantão avulso"), h("p", { class: "hc-muted" }, "Horários de Brasília."), form);
  }

  // ------------------------------------------------------------------ detalhe do plantão
  function drawer(...content) {
    closeDrawer();
    const bg = h("div", { class: "hc-drawer-bg", onclick: closeDrawer });
    const panel = h("aside", { class: "hc-drawer hc-stack", role: "dialog", "aria-modal": "true" },
      h("div", { class: "hc-row hc-between" }, h("span"), btn("Fechar", closeDrawer, "hc-ghost hc-sm")), ...content);
    drawerRoot.append(bg, panel);
    panel.querySelector("button")?.focus();
  }
  function closeDrawer() { drawerRoot.replaceChildren(); }
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawer(); });

  async function openShift(id) {
    const s = await get(`/api/v1/shifts/${id}`).catch((e) => { toast(e.message, "err"); });
    if (!s) return;
    const reload = () => { openShift(id); if (location.hash.startsWith("#/agenda") || location.hash === "#/inicio" || !location.hash) render(); };
    const body = h("div", { class: "hc-stack" });
    drawer(h("h2", {}, `${s.patient_name}`),
      h("p", {}, range(s.starts_at, s.ends_at), " · ", CATEGORY[s.required_category], " · ", chip(s.status)),
      s.caregiver_name ? h("p", {}, "Cuidador: ", h("strong", {}, s.caregiver_name)) : null,
      s.cancel_reason ? h("p", { class: "hc-muted" }, `Motivo: ${s.cancel_reason}`) : null,
      body);

    if (["offered", "confirmed"].includes(s.status)) {
      body.append(h("div", { class: "hc-row" },
        btn("Liberar (tirar o cuidador)", (e) => withReason(e.target, "Motivo da liberação", (reason) => post(`/api/v1/shifts/${id}/release`, { reason }), reload), "hc-ghost hc-sm"),
        btn("Cancelar plantão", (e) => withReason(e.target, "Motivo do cancelamento", (reason) => post(`/api/v1/shifts/${id}/cancel`, { reason }), reload), "hc-danger hc-sm")));
    }
    if (s.status === "offered") {
      body.append(h("div", { class: "hc-row" }, h("span", { class: "hc-muted" }, "Resposta dada por telefone:"),
        btn("Aceitou", (e) => act(e.target, () => post(`/api/v1/shifts/${id}/response`, { accepted: true, channel: "phone" }).then(reload), "Registrado"), "hc-sm"),
        btn("Recusou", (e) => act(e.target, () => post(`/api/v1/shifts/${id}/response`, { accepted: false, channel: "phone" }).then(reload), "Registrado"), "hc-sm hc-ghost")));
    }
    if (s.status === "open") {
      body.append(btn("Cancelar plantão", (e) => withReason(e.target, "Motivo do cancelamento", (reason) => post(`/api/v1/shifts/${id}/cancel`, { reason }), reload), "hc-danger hc-sm"));
      const cands = await get(`/api/v1/shifts/${id}/candidates`);
      body.append(h("h3", {}, "Quem pode assumir"),
        h("p", { class: "hc-muted hc-small" }, "Convocar manda a convocação pelo WhatsApp (prazo de um dia útil). Confirmar registra um aceite já combinado."),
        cands.length ? table(["Cuidador", "Situação", ""], cands.map((c) => h("tr", {},
          h("td", {}, h("strong", {}, c.name), h("br"), h("span", { class: "hc-muted" }, CATEGORY[c.category] || "")),
          h("td", {}, c.eligible ? (c.reasons || []).join("; ") || "disponível" : h("span", {}, chip("open", "bloqueado"), " ", (c.blockers || []).join("; "))),
          h("td", {}, c.eligible ? h("div", { class: "hc-row" },
            btn("Convocar", (e) => assign(e.target, id, c.caregiver_id, false, reload), "hc-sm"),
            btn("Confirmar", (e) => assign(e.target, id, c.caregiver_id, true, reload), "hc-sm hc-ghost")) :
            IS_ADMIN ? btn("Forçar…", (e) => withReason(e.target, "Motivo para passar por cima do bloqueio",
              (reason) => post(`/api/v1/shifts/${id}/assign`, { caregiver_id: c.caregiver_id, confirmed: true, force: true, reason }), reload), "hc-sm hc-ghost") : "")))) :
          empty("Nenhum cuidador cadastrado."));
    }
    if (s.offers.length) {
      body.append(h("h3", {}, "Convocações"), table(["Cuidador", "Canal", "Prazo", "Resposta"], s.offers.map((o) =>
        h("tr", {}, h("td", {}, o.caregiver_name), h("td", {}, o.channel), h("td", {}, o.expires_at ? dayTime(o.expires_at) : "—"),
          h("td", {}, chip(o.response))))));
    }
    if (["in_progress", "completed", "approved", "paid", "no_show", "disputed", "confirmed"].includes(s.status)) {
      const rec = await get(`/api/v1/shifts/${id}/record`);
      const a = rec.attendance;
      body.append(h("h3", {}, "Registro do plantão"),
        h("p", {}, "Check-in: ", a?.check_in_at ? time(a.check_in_at) : "—", " · Check-out: ", a?.check_out_at ? time(a.check_out_at) : "—",
          a?.method ? ` (${a.method})` : "", a?.adjust_reason ? ` · ajuste: ${a.adjust_reason}` : ""));
      if (["confirmed", "no_show"].includes(s.status) || s.status === "in_progress") body.append(adjustPresence(id, s.status, reload));
      if (rec.tasks.length) body.append(h("ul", {}, rec.tasks.map((t) => h("li", {}, t.done_at ? "✓ " : "○ ", t.title, t.done_at ? ` (${time(t.done_at)})` : ""))));
      if (rec.notes.length) body.append(h("h3", {}, "Notas"), ...rec.notes.map((n) => h("div", { class: "hc-card" },
        h("p", { class: "hc-small hc-muted" }, `${n.author} · ${dayTime(n.created_at)} · ${n.source}`), n.body ? h("p", {}, n.body) : null,
        n.has_photo ? h("a", { href: `/api/v1/notes/${n.id}/photo`, target: "_blank", rel: "noopener" }, "Ver foto") : null)));
      if (rec.incidents.length) body.append(h("h3", {}, "Ocorrências"), ...rec.incidents.map((i) => h("div", { class: "hc-card hc-alert" },
        h("p", { class: "hc-small" }, `${i.reported_by_name} · ${dayTime(i.created_at)} · gravidade ${i.severity}`), h("p", {}, i.description))));
    }
  }

  function adjustPresence(id, status, reload) {
    const kind = status === "in_progress" ? "check-out" : "check-in";
    const form = h("form", { class: "hc-form" },
      field(`Ajustar ${kind} (horário)`, h("input", { type: "datetime-local", name: "at", required: true })),
      field("Motivo", h("input", { name: "reason", required: true, placeholder: "ex.: celular sem bateria" })),
      h("button", { class: "hc-btn hc-ghost hc-sm", type: "submit" }, `Registrar ${kind}`));
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const d = formData(form);
      act(form.querySelector("button"), () => post(`/api/v1/shifts/${id}/${kind}`, { at: `${d.at}:00-03:00`, reason: d.reason }).then(reload), "Registrado");
    });
    return status === "no_show" ? h("p", { class: "hc-muted" }, "Falta registrada. Se foi esquecimento do check-in, abra uma contestação no pagamento.") : form;
  }

  function assign(button, id, caregiverId, confirmed, reload) {
    act(button, async () => {
      const r = await post(`/api/v1/shifts/${id}/assign`, { caregiver_id: caregiverId, confirmed, channel: confirmed ? "phone" : "whatsapp" });
      for (const w of r.warnings || []) toast(w, "warn");
      reload();
    }, confirmed ? "Escala confirmada" : "Convocação enviada");
  }

  function withReason(button, label, call, after) {
    const reason = window.prompt(label);
    if (!reason) return;
    act(button, async () => { await call(reason); after(); }, "Feito");
  }

  // ------------------------------------------------------------------ idosos

  /* Localização: lat/lng que não mudaram não vão no envio (assim um endereço novo é localizado no mapa). */
  function keepGeo(d, orig) {
    if ((d.lat ?? null) === (orig.lat ?? null) && (d.lng ?? null) === (orig.lng ?? null)) { delete d.lat; delete d.lng; }
    return d;
  }
  function geoNote(r) {
    if (r && r.geo_warning) toast(r.geo_warning, "err");
    else if (r && r.geo_source === "address") toast("Endereço localizado no mapa");
    return r;
  }
  const km = (v) => v == null ? "—" : `${String(v).replace(".", ",")} km`;
  const STATE_LABEL = { available: "livre agora", on_shift: "em plantão", time_off: "de folga", off_hours: "fora do horário" };
  const STATE_ST = { available: "confirmed", on_shift: "in_progress", time_off: "offered", off_hours: "off" };

  async function nearbyPanel(pid) {
    const box = h("section", { class: "hc-card hc-panel" });
    const sel = h("select", { "aria-label": "Categoria" }, h("option", { value: "" }, "Todas as categorias"),
      Object.entries(CATEGORY).map(([v, l]) => h("option", { value: v }, l)));
    const list = h("div", {});
    async function load() {
      const d = await get(`/api/v1/patients/${pid}/nearby${sel.value ? `?category=${encodeURIComponent(sel.value)}` : ""}`);
      if (!d.located) return clear(list, h("p", { class: "hc-muted" }, "Este idoso ainda não tem localização. Preencha o endereço e salve."));
      if (!d.caregivers.length) return clear(list, h("p", { class: "hc-muted" }, "Nenhum profissional nesta categoria."));
      clear(list, h("ul", { class: "hc-near" }, d.caregivers.slice(0, 8).map((c) => h("li", {},
        h("span", {}, h("a", { href: `#/cuidador/${c.caregiver_id}` }, c.name), " ",
          h("span", { class: "hc-muted hc-small" }, CATEGORY[c.category] || c.category),
          c.distance_from === "live" ? h("div", { class: "hc-live" }, `ao vivo, há ${c.live_minutes_ago} min (${c.live_source === "whatsapp" ? "WhatsApp" : c.live_source === "checkin" ? "check-in" : "app"})`) :
            c.has_home ? h("div", { class: "hc-muted hc-small" }, "pelo endereço de casa") : h("div", { class: "hc-muted hc-small" }, "sem endereço no mapa")),
        chip(STATE_ST[c.state], STATE_LABEL[c.state]),
        h("span", { class: "hc-dist" }, km(c.distance_km))))),
        h("p", { class: "hc-small hc-muted" }, `Localização ao vivo vale por ${Math.round(d.max_age_minutes / 60)} h. Sem ela, conta o endereço de casa.`));
    }
    sel.addEventListener("change", () => load().catch((e) => toast(e.message, "err")));
    clear(box, h("div", { class: "hc-row hc-between" }, h("h2", {}, "Profissionais mais perto"), sel), list);
    await load();
    return box;
  }

  async function patients() {
    const rows = await get("/api/v1/patients");
    const form = h("form", { class: "hc-form hc-card" },
      field("Nome", h("input", { name: "name", required: true })),
      field("Nascimento", h("input", { type: "date", name: "birth_date" })),
      field("Endereço (rua, número, bairro)", h("input", { name: "address" })),
      field("Nível de cuidado", h("input", { name: "care_level", placeholder: "ex.: dependência parcial" })),
      h("button", { class: "hc-btn", type: "submit" }, "Cadastrar idoso"));
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      act(form.querySelector("button"), async () => { const p = await post("/api/v1/patients", formData(form)); location.hash = `#/idoso/${p.id}`; }, "Idoso cadastrado");
    });
    clear(view, h("h1", {}, "Idosos"),
      rows.length ? table(["Nome", "Endereço", "Cuidado", "Situação"], rows.map((p) =>
        h("tr", { class: "hc-click", onclick: () => { location.hash = `#/idoso/${p.id}`; } },
          h("td", {}, h("a", { href: `#/idoso/${p.id}` }, p.name)), h("td", {}, p.address || ""), h("td", {}, p.care_level || ""),
          h("td", {}, chip(p.status === "active" ? "active" : p.status, { active: "ativo", paused: "pausado", discharged: "alta" }[p.status]))))) : empty("Nenhum idoso cadastrado."),
      h("h2", {}, "Novo idoso"), form);
  }

  async function patient(id) {
    const p = await get(`/api/v1/patients/${id}`);
    let plan = null;
    try { plan = await get(`/api/v1/patients/${id}/care-plan`); } catch (_) { plan = null; }
    const cgs = await get("/api/v1/caregivers");

    const edit = h("form", { class: "hc-form hc-card" },
      field("Nome", h("input", { name: "name", value: p.name, required: true })),
      field("Nascimento", h("input", { type: "date", name: "birth_date", value: p.birth_date || "" })),
      field("Endereço", h("input", { name: "address", value: p.address || "" })),
      field("Latitude (automática)", h("input", { name: "lat", value: p.lat ?? "", "data-type": "float" })),
      field("Longitude (automática)", h("input", { name: "lng", value: p.lng ?? "", "data-type": "float" })),
      field("Nível de cuidado", h("input", { name: "care_level", value: p.care_level || "" })),
      field("Situação", h("select", { name: "status" }, ["active", "paused", "discharged"].map((s) => h("option", { value: s, selected: s === p.status }, { active: "Ativo", paused: "Pausado", discharged: "Alta" }[s])))),
      h("label", { class: "hc-field hc-full" }, h("span", {}, "Observações de cuidado"), h("textarea", { name: "notes" }, p.notes || "")),
      h("button", { class: "hc-btn", type: "submit" }, "Salvar"));
    edit.addEventListener("submit", (e) => { e.preventDefault(); act(edit.querySelector("button"), async () => { geoNote(await patch(`/api/v1/patients/${id}`, keepGeo(formData(edit), p))); patient(id); }, "Salvo"); });

    const contactForm = h("form", { class: "hc-form" },
      field("Nome", h("input", { name: "name", required: true })), field("Celular", h("input", { name: "phone" })),
      field("Parentesco", h("input", { name: "relation" })),
      h("label", { class: "hc-check" }, h("input", { type: "checkbox", name: "is_responsible" }), "Responsável"),
      h("label", { class: "hc-check" }, h("input", { type: "checkbox", name: "receives_daily_summary" }), "Recebe resumo do dia"),
      h("button", { class: "hc-btn hc-ghost", type: "submit" }, "Adicionar contato"));
    contactForm.addEventListener("submit", (e) => { e.preventDefault(); act(contactForm.querySelector("button"), async () => { await post(`/api/v1/patients/${id}/contacts`, formData(contactForm)); patient(id); }, "Contato adicionado"); });

    const near = await nearbyPanel(id);
    clear(view, h("p", {}, h("a", { href: "#/idosos" }, "← Idosos")), h("h1", {}, p.name), near, edit,
      h("h2", {}, "Família e contatos"),
      p.contacts.length ? table(["Nome", "Celular", "Parentesco", "Responsável", "Resumo diário"], p.contacts.map((c) =>
        h("tr", {}, h("td", {}, c.name), h("td", {}, c.phone || ""), h("td", {}, c.relation || ""), h("td", {}, c.is_responsible ? "sim" : ""),
          h("td", {}, c.receives_daily_summary ? (c.consent_at ? "sim" : "aguarda consentimento") : ""))))
        : empty("Nenhum contato."), h("div", { class: "hc-card" }, contactForm),
      h("h2", {}, "Plano de cuidado semanal"), planEditor(id, plan, cgs));
  }

  function planEditor(pid, plan, cgs) {
    const slotsBox = h("div", { class: "hc-stack" });
    const tasksBox = h("div", { class: "hc-stack" });
    const slotRow = (s = {}) => {
      const row = h("div", { class: "hc-form hc-card" },
        field("Dia", h("select", { name: "weekday", "data-type": "int" }, [1, 2, 3, 4, 5, 6, 7].map((d) => h("option", { value: d, selected: d === (s.weekday || 1) }, WEEKDAYS[d])))),
        field("Início", h("input", { type: "time", name: "start", value: s.start || "08:00", required: true })),
        field("Duração (horas)", h("input", { name: "hours", value: s.duration_minutes ? String(s.duration_minutes / 60).replace(".", ",") : "8", required: true })),
        field("Categoria", h("select", { name: "category" }, catOptions(s.category || "cuidador"))),
        field("Pessoas", h("input", { type: "number", name: "headcount", min: 1, max: 5, value: s.headcount || 1, "data-type": "int" })),
        field("Preferência", h("select", { name: "preferred_caregiver_id", "data-type": "int" }, h("option", { value: "" }, "—"),
          cgs.map((c) => h("option", { value: c.id, selected: c.id === s.preferred_caregiver_id }, c.name)))),
        btn("Remover", () => row.remove(), "hc-ghost hc-sm"));
      return row;
    };
    const taskRow = (t = {}) => {
      const row = h("div", { class: "hc-form" },
        field("Tarefa", h("input", { name: "title", value: t.title || "", required: true })),
        field("Horário sugerido", h("input", { type: "time", name: "suggested_time", value: t.suggested_time || "" })),
        h("label", { class: "hc-check" }, h("input", { type: "checkbox", name: "required", checked: t.required !== false }), "Obrigatória"),
        btn("Remover", () => row.remove(), "hc-ghost hc-sm"));
      return row;
    };
    for (const s of plan?.slots || []) slotsBox.append(slotRow(s));
    for (const t of plan?.tasks || []) tasksBox.append(taskRow(t));
    if (!plan) slotsBox.append(slotRow());
    const tomorrow = new Date(Date.now() + 86400000);
    const validFrom = h("input", { type: "date", value: localDate(tomorrow) });
    const save = btn("Salvar nova versão do plano", async (e) => {
      const slots = [...slotsBox.children].map((r) => {
        const d = formData(r);
        return { weekday: d.weekday, start: d.start, duration_minutes: Math.round(parseFloat(String(d.hours).replace(",", ".")) * 60),
                 category: d.category, headcount: d.headcount || 1, ...(d.preferred_caregiver_id ? { preferred_caregiver_id: d.preferred_caregiver_id } : {}) };
      });
      const tasks = [...tasksBox.children].map((r) => { const d = formData(r); return { title: d.title, suggested_time: d.suggested_time, required: d.required }; });
      await act(e.target, async () => {
        const r = await post(`/api/v1/patients/${pid}/care-plan`, { valid_from: validFrom.value, slots, tasks });
        if (r.shifts_to_review?.length) toast(`${r.shifts_to_review.length} plantões já escalados do plano antigo precisam de revisão na agenda.`, "warn");
        patient(pid);
      }, "Plano salvo e plantões gerados");
    });
    return h("div", { class: "hc-stack" },
      plan ? h("p", { class: "hc-muted" }, `Versão vigente desde ${date(plan.valid_from)}${plan.valid_to ? ` até ${date(plan.valid_to)}` : ""}. Salvar cria uma nova versão; o histórico fica guardado.`)
        : h("p", { class: "hc-muted" }, "Ainda não há plano. Defina os horários de cada semana."),
      h("h3", {}, "Horários da semana"), slotsBox, btn("+ Horário", () => slotsBox.append(slotRow()), "hc-ghost hc-sm"),
      h("h3", {}, "Tarefas de cada plantão"), tasksBox, btn("+ Tarefa", () => tasksBox.append(taskRow()), "hc-ghost hc-sm"),
      h("div", { class: "hc-row" }, field("Vale a partir de", validFrom), save));
  }

  // ------------------------------------------------------------------ cuidadores
  async function caregivers() {
    const rows = await get("/api/v1/caregivers");
    const form = h("form", { class: "hc-form hc-card" },
      field("Nome", h("input", { name: "name", required: true })),
      field("Celular (WhatsApp)", h("input", { name: "phone", required: true, placeholder: "(11) 98888-7777" })),
      field("E-mail", h("input", { type: "email", name: "email" })),
      field("Categoria", h("select", { name: "category" }, catOptions("cuidador"))),
      field("Coren (técnico/enfermeiro)", h("input", { name: "coren" })),
      field("Valor da hora (R$)", h("input", { name: "hourly_rate_cents", "data-type": "money", placeholder: "25,00" })),
      IS_ADMIN ? h("button", { class: "hc-btn", type: "submit" }, "Cadastrar") : h("p", { class: "hc-muted" }, "Só o admin cadastra cuidadores."));
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      act(form.querySelector("button"), async () => { const c = await post("/api/v1/caregivers", formData(form)); location.hash = `#/cuidador/${c.id}`; }, "Cadastrado");
    });
    clear(view, h("h1", {}, "Cuidadores e enfermagem"),
      rows.length ? table(["Nome", "Categoria", "Celular", "Hora", "Conta"], rows.map((c) =>
        h("tr", { class: "hc-click", onclick: () => { location.hash = `#/cuidador/${c.id}`; } },
          h("td", {}, h("a", { href: `#/cuidador/${c.id}` }, c.name)), h("td", {}, CATEGORY[c.category]), h("td", {}, c.phone || ""),
          h("td", {}, c.hourly_rate_cents ? money(c.hourly_rate_cents) : "—"), h("td", {}, chip(c.status), c.active ? "" : " inativo")))) : empty("Ninguém cadastrado."),
      h("h2", {}, "Novo cadastro"), form);
  }

  async function caregiver(id) {
    const c = await get(`/api/v1/caregivers/${id}`);
    const edit = h("form", { class: "hc-form hc-card" },
      field("Nome", h("input", { name: "name", value: c.name })),
      field("Celular", h("input", { name: "phone", value: c.phone || "" })),
      field("E-mail", h("input", { name: "email", value: c.email || "" })),
      field("Categoria", h("select", { name: "category" }, catOptions(c.category))),
      field("Contrato", h("select", { name: "employment_type" }, [["clt_intermitente", "CLT intermitente"], ["clt", "CLT mensalista"], ["autonomo", "Autônomo"]].map(([v, l]) => h("option", { value: v, selected: v === c.employment_type }, l)))),
      field("CPF", h("input", { name: "cpf", value: c.cpf || "" })),
      field("Coren", h("input", { name: "coren", value: c.coren || "" })),
      field("Valor da hora (R$)", h("input", { name: "hourly_rate_cents", value: reais(c.hourly_rate_cents), "data-type": "money" })),
      field("Endereço", h("input", { name: "address", value: c.address || "" })),
      field("Latitude (automática)", h("input", { name: "lat", value: c.lat ?? "", "data-type": "float" })),
      field("Longitude (automática)", h("input", { name: "lng", value: c.lng ?? "", "data-type": "float" })),
      field("Máx. horas/semana", h("input", { name: "max_weekly_minutes", value: c.max_weekly_minutes, "data-type": "int" })),
      field("Tipo da chave Pix", h("select", { name: "pix_key_type" }, h("option", { value: "" }, "—"), ["CPF", "CNPJ", "EMAIL", "PHONE", "EVP"].map((t) => h("option", { value: t, selected: t === c.pix_key_type }, t)))),
      field("Chave Pix", h("input", { name: "pix_key", value: c.pix_key || "" })),
      h("label", { class: "hc-check" }, h("input", { type: "checkbox", name: "active", checked: c.active }), "Ativo para escala"),
      IS_ADMIN ? h("button", { class: "hc-btn", type: "submit" }, "Salvar") : null);
    edit.addEventListener("submit", (e) => {
      e.preventDefault();
      const d = formData(edit);
      if (!d.pix_key && !d.pix_key_type) { d.pix_key = null; d.pix_key_type = null; }
      act(edit.querySelector("button"), async () => { geoNote(await patch(`/api/v1/caregivers/${id}`, keepGeo(d, c))); caregiver(id); }, "Salvo");
    });

    const availBox = h("div", { class: "hc-stack" });
    const winRow = (w = {}) => {
      const row = h("div", { class: "hc-row" },
        h("select", { name: "weekday", "data-type": "int", "aria-label": "Dia" }, [1, 2, 3, 4, 5, 6, 7].map((d) => h("option", { value: d, selected: d === (w.weekday || 1) }, WEEKDAYS[d]))),
        h("input", { type: "time", name: "start", value: w.start || "07:00", "aria-label": "Das" }),
        h("input", { name: "end", value: w.end || "19:00", "aria-label": "Até (24:00 para meia-noite)", placeholder: "19:00" }),
        btn("Remover", () => row.remove(), "hc-ghost hc-sm"));
      return row;
    };
    for (const w of c.availability) availBox.append(winRow(w));
    const saveAvail = btn("Salvar disponibilidade", (e) => act(e.target, () => put(`/api/v1/caregivers/${id}/availability`,
      { windows: [...availBox.children].map((r) => formData(r)) }), "Disponibilidade salva"));

    const invite = btn(c.status === "active" ? "Reenviar convite" : "Enviar convite (WhatsApp e e-mail)", (e) => act(e.target, async () => {
      const r = await post(`/api/v1/users/${id}/invite`);
      if (r.link) clear(inviteInfo, h("p", { class: "hc-msg hc-warn" }, "WhatsApp em modo simulado. Link do convite para teste: ", h("a", { href: r.link }, r.link)));
    }, "Convite enviado"), "hc-ghost");
    const inviteInfo = h("div");

    const off = h("form", { class: "hc-form" },
      field("De", h("input", { type: "datetime-local", name: "s", required: true })),
      field("Até", h("input", { type: "datetime-local", name: "e", required: true })),
      field("Motivo", h("input", { name: "reason" })),
      h("button", { class: "hc-btn hc-ghost", type: "submit" }, "Registrar folga"));
    off.addEventListener("submit", (ev) => {
      ev.preventDefault();
      const d = formData(off);
      act(off.querySelector("button"), async () => {
        const r = await post(`/api/v1/caregivers/${id}/time-off`, { starts_at: `${d.s}:00-03:00`, ends_at: `${d.e}:00-03:00`, reason: d.reason });
        if (r.affected_shifts?.length) toast(`${r.affected_shifts.length} plantões dessa pessoa caem na folga: libere-os na agenda.`, "warn");
      }, "Folga registrada");
    });

    clear(view, h("p", {}, h("a", { href: "#/cuidadores" }, "← Cuidadores")),
      h("div", { class: "hc-row hc-between" }, h("h1", {}, c.name), h("div", { class: "hc-row" }, chip(c.status), invite)), inviteInfo,
      edit,
      h("h2", {}, "Disponibilidade semanal"), h("p", { class: "hc-muted hc-small" }, "Use 24:00 para meia-noite. Para virar a noite, cadastre duas janelas (ex.: 19:00–24:00 e 00:00–07:00 do dia seguinte)."),
      availBox, h("div", { class: "hc-row" }, btn("+ Janela", () => availBox.append(winRow()), "hc-ghost hc-sm"), saveAvail),
      h("h2", {}, "Folgas e férias"), h("div", { class: "hc-card" }, off));
  }

  // ------------------------------------------------------------------ pagamentos
  async function payments() {
    const [pending, disputes] = await Promise.all([get("/api/v1/pay-items?status=pending"), get("/api/v1/disputes?open=1")]);
    const periods = IS_ADMIN ? await get("/api/v1/pay-periods") : [];
    const boxes = pending.map((i) => h("input", { type: "checkbox", value: i.id, "aria-label": `Aprovar ${i.caregiver_name}` }));
    const approve = btn("Aprovar selecionados", (e) => act(e.target, async () => {
      const ids = boxes.filter((b) => b.checked).map((b) => parseInt(b.value, 10));
      if (!ids.length) throw new Error("selecione ao menos um plantão");
      await post("/api/v1/pay-items/approve", { ids }); payments();
    }, "Aprovado"));
    const all = btn("Marcar todos", () => boxes.forEach((b) => { b.checked = true; }), "hc-ghost hc-sm");

    const newPeriod = h("form", { class: "hc-form hc-card" },
      field("De", h("input", { type: "date", name: "starts_on", required: true })), field("Até", h("input", { type: "date", name: "ends_on", required: true })),
      h("button", { class: "hc-btn", type: "submit" }, "Criar período"));
    newPeriod.addEventListener("submit", (e) => { e.preventDefault(); act(newPeriod.querySelector("button"), async () => { const p = await post("/api/v1/pay-periods", formData(newPeriod)); location.hash = `#/periodo/${p.id}`; }, "Período criado"); });

    clear(view, h("h1", {}, "Pagamentos"),
      h("ol", { class: "hc-steps" },
        h("li", { class: pending.length ? "hc-step-now" : "" }, h("strong", {}, "1. Aprovar"), h("span", { class: "hc-small" }, "Confira os plantões realizados abaixo e aprove.")),
        h("li", {}, h("strong", {}, "2. Fechar o período"), h("span", { class: "hc-small" }, "Crie o período (ex.: a quinzena), abra e feche: os aprovados entram nele.")),
        h("li", {}, h("strong", {}, "3. Pagar"), h("span", { class: "hc-small" }, "No período fechado, gere os repasses e envie o Pix (Asaas) ou marque como pago."))),
      h("h2", {}, "Plantões realizados a aprovar"),
      pending.length ? h("div", { class: "hc-stack" }, table(["", "Plantão", "Idoso", "Cuidador", "Horas", "Valor bruto"], pending.map((i, n) =>
        h("tr", {}, h("td", {}, boxes[n]), h("td", {}, range(i.starts_at, i.ends_at)), h("td", {}, i.patient_name || ""),
          h("td", {}, i.caregiver_name), h("td", {}, (i.minutes / 60).toFixed(1).replace(".", ",")), h("td", {}, money(i.total_cents))))),
        h("div", { class: "hc-row" }, all, approve)) : empty("Nada a aprovar."),
      h("h2", {}, "Contestações abertas"),
      disputes.length ? table(["Quem", "Motivo", "Horas", "Valor", ""], disputes.map((d) => h("tr", {},
        h("td", {}, d.opened_by_name), h("td", {}, d.reason), h("td", {}, d.minutes ? (d.minutes / 60).toFixed(1) : ""), h("td", {}, d.total_cents ? money(d.total_cents) : ""),
        h("td", {}, IS_ADMIN ? h("div", { class: "hc-row" },
          btn("Aceitar…", (e) => {
            const hours = window.prompt("Horas corretas do plantão (ex.: 5 ou 5,5)");
            if (!hours) return;
            const resolution = window.prompt("Resposta para o cuidador") || "Ajustado";
            act(e.target, () => post(`/api/v1/disputes/${d.id}/resolve`, { accepted: true, minutes: Math.round(parseFloat(hours.replace(",", ".")) * 60), resolution }).then(payments), "Contestação aceita");
          }, "hc-sm"),
          btn("Recusar…", (e) => {
            const resolution = window.prompt("Motivo da recusa");
            if (!resolution) return;
            act(e.target, () => post(`/api/v1/disputes/${d.id}/resolve`, { accepted: false, resolution }).then(payments), "Contestação recusada");
          }, "hc-sm hc-ghost")) : "")))) : empty("Nenhuma contestação aberta."),
      IS_ADMIN ? h("div", { class: "hc-stack" }, h("h2", {}, "Períodos de pagamento"),
        periods.length ? table(["Período", "Situação", ""], periods.map((p) => h("tr", { class: "hc-click", onclick: () => { location.hash = `#/periodo/${p.id}`; } },
          h("td", {}, `${date(p.starts_on)} a ${date(p.ends_on)}`), h("td", {}, chip(p.status === "open" ? "pending" : "approved", STATUS[p.status] || p.status)),
          h("td", {}, h("a", { href: `#/periodo/${p.id}` }, "Abrir"))))) : empty("Nenhum período criado."),
        newPeriod) : h("p", { class: "hc-muted" }, "Fechamento e pagamento são feitos pelo admin."));
  }

  async function period(id) {
    const d = await get(`/api/v1/pay-periods/${id}`);
    const p = d.period;
    const nets = {};
    const rows = d.caregivers.map((c) => {
      const payout = d.payouts.find((x) => x.caregiver_id === c.caregiver_id && !["failed", "cancelled"].includes(x.status));
      nets[c.caregiver_id] = h("input", { name: "net", "data-type": "money", value: reais(c.total_cents), "aria-label": `Líquido de ${c.name}`, disabled: !!payout || p.status !== "closed" });
      return h("tr", {}, h("td", {}, c.name), h("td", {}, c.items), h("td", {}, (c.minutes / 60).toFixed(1).replace(".", ",")),
        h("td", {}, money(c.base_cents)), h("td", {}, money(c.vacation_cents + c.vacation_bonus_cents)), h("td", {}, money(c.thirteenth_cents)),
        h("td", {}, money(c.dsr_cents)), h("td", {}, h("strong", {}, money(c.total_cents))), h("td", {}, c.has_pix ? `Pix ${c.pix_key_type}` : "sem Pix"),
        h("td", {}, payout ? chip(payout.status) : nets[c.caregiver_id]));
    });
    const close = btn("Fechar período", (e) => act(e.target, async () => {
      const r = await post(`/api/v1/pay-periods/${id}/close`);
      if (r.items_left_out) toast(`${r.items_left_out} plantões do período ainda não aprovados ficaram de fora.`, "warn");
      period(id);
    }, "Período fechado"));
    const create = btn("Criar pagamentos com estes líquidos", (e) => act(e.target, async () => {
      const list = Object.entries(nets).filter(([, inp]) => !inp.disabled && inp.value).map(([cid, inp]) =>
        ({ caregiver_id: parseInt(cid, 10), net_cents: Math.round(parseFloat(inp.value.replace(/\./g, "").replace(",", ".")) * 100) }));
      if (!list.length) throw new Error("nenhum valor para pagar");
      await post(`/api/v1/pay-periods/${id}/payouts`, { payouts: list }); period(id);
    }, "Pagamentos criados"));
    clear(view, h("p", {}, h("a", { href: "#/pagamentos" }, "← Pagamentos")),
      h("div", { class: "hc-row hc-between" }, h("h1", {}, `Período ${date(p.starts_on)} a ${date(p.ends_on)}`), chip(p.status === "open" ? "pending" : "approved", STATUS[p.status])),
      p.status === "open" ? h("div", { class: "hc-msg hc-warn" }, "Período aberto. Ao fechar, entram os plantões aprovados com início nessas datas.", h("div", {}, close)) : null,
      d.caregivers.length ? table(["Cuidador", "Plantões", "Horas", "Remuneração", "Férias + 1/3", "13º", "DSR", "Bruto", "Pix", "Líquido da folha"], rows) : empty("Nenhum plantão no período ainda."),
      p.status !== "open" ? h("div", { class: "hc-row" }, h("a", { class: "hc-btn hc-ghost", href: `/api/v1/pay-periods/${id}/export` }, "Baixar CSV para o contador"),
        d.caregivers.length ? create : null) : null,
      h("p", { class: "hc-muted hc-small" }, "O líquido vem da folha do contador (descontos de INSS e IRRF). ",
        d.asaas_configured ? "Pix pelo Asaas ativo." : "Asaas não configurado: os pagamentos ficam manuais (pague no banco e registre a referência)."),
      h("h2", {}, "Pagamentos"),
      d.payouts.length ? table(["Cuidador", "Líquido", "Forma", "Situação", "Comprovante", ""], d.payouts.map((o) => h("tr", {},
        h("td", {}, o.caregiver_name), h("td", {}, money(o.net_cents)), h("td", {}, o.method === "asaas" ? `Pix Asaas (${o.pix_key || ""})` : "manual"),
        h("td", {}, chip(o.status), o.error ? ` ${o.error}` : ""),
        h("td", {}, o.receipt_url ? h("a", { href: o.receipt_url, target: "_blank", rel: "noopener" }, "recibo") : (o.reference || "")),
        h("td", {}, h("div", { class: "hc-row" },
          o.status === "pending" && o.method === "asaas" ? btn("Enviar Pix", (e) => {
            if (!window.confirm(`Enviar ${money(o.net_cents)} por Pix para ${o.caregiver_name}?`)) return;
            act(e.target, () => post(`/api/v1/payouts/${o.id}/send`).then(() => period(id)), "Pix enviado");
          }, "hc-sm") : null,
          (o.status === "pending" && o.method === "manual") || ["unknown", "processing"].includes(o.status) ? btn("Marcar como pago…", (e) => {
            const reference = window.prompt("Referência do pagamento (id do Pix, comprovante)");
            if (!reference) return;
            act(e.target, () => post(`/api/v1/payouts/${o.id}/mark-paid`, { reference }).then(() => period(id)), "Pagamento registrado");
          }, "hc-sm hc-ghost") : null,
          o.status === "pending" ? btn("Cancelar", (e) => act(e.target, () => post(`/api/v1/payouts/${o.id}/cancel`).then(() => period(id)), "Cancelado"), "hc-sm hc-ghost") : null))))) : empty("Nenhum pagamento criado."));
  }

  // ------------------------------------------------------------------ WhatsApp (simulador e mensagens)
  async function whatsapp() {
    const [status, cgs, outbox] = await Promise.all([get("/api/v1/whatsapp/status"), get("/api/v1/caregivers"), get("/api/v1/whatsapp/outbox?limit=60")]);
    const chat = h("div", { class: "hc-chat", "aria-live": "polite" });
    const who = h("select", { "aria-label": "Quem está mandando" }, cgs.filter((c) => c.phone).map((c) => h("option", { value: c.phone }, `${c.name} (${c.phone})`)),
      h("option", { value: "+5511900000000" }, "Número desconhecido"));
    const text = h("input", { placeholder: "ex.: agenda, cheguei, nota Tudo bem, saí", "aria-label": "Mensagem" });
    const bubble = (t, me, buttons) => {
      const b = h("div", { class: `hc-bubble ${me ? "hc-me" : ""}` }, t);
      if (buttons?.length) b.append(h("div", { class: "hc-row" }, buttons.map(([id, label]) => btn(label, () => send({ button: id }, label), "hc-sm hc-ghost"))));
      chat.append(b); chat.scrollTop = chat.scrollHeight;
    };
    async function send(msg, shown) {
      bubble(shown, true);
      try {
        const r = await post("/api/v1/whatsapp/simulate", { phone: who.value, ...msg });
        if (!r.replies.length) bubble("(sem resposta)", false);
        for (const m of r.replies) {
          const p = m.params || {};
          const buttons = p.buttons || p.rows || (m.kind === "offer" ? [[`offer:accept:${p.offer_id}`, "Aceitar"], [`offer:decline:${p.offer_id}`, "Recusar"]] : null);
          bubble(m.preview, false, buttons);
        }
      } catch (e) { bubble(`Erro: ${e.message}`, false); }
    }
    const form = h("form", { class: "hc-row" }, who, text, h("button", { class: "hc-btn", type: "submit" }, "Enviar"),
      btn("Mandar localização", () => send({ lat: -23.561, lng: -46.656 }, "📍 localização"), "hc-ghost"));
    form.addEventListener("submit", (e) => { e.preventDefault(); if (text.value.trim()) { send({ text: text.value.trim() }, text.value.trim()); text.value = ""; } });
    who.addEventListener("change", () => chat.replaceChildren());

    clear(view, h("h1", {}, "WhatsApp"),
      h("div", { class: `hc-msg ${status.configured ? "hc-ok" : "hc-warn"}` }, status.configured
        ? `Conectado à Meta (modo ${status.mode === "public" ? "público" : "piloto"}).`
        : "Modo simulado: nenhuma mensagem sai de verdade. Use o simulador abaixo para testar o bot como se fosse o cuidador."),
      status.configured ? null : h("section", { class: "hc-card hc-stack" }, h("h2", {}, "Simulador"),
        h("p", { class: "hc-muted hc-small" }, "Escolha a pessoa e escreva como ela escreveria. Botões das respostas funcionam."), chat, form),
      h("h2", {}, "Últimas mensagens enviadas"),
      outbox.length ? table(["Quando", "Para", "Tipo", "Mensagem", "Situação"], outbox.map((m) => h("tr", {},
        h("td", {}, dayTime(m.created_at)), h("td", {}, m.user_name || m.phone), h("td", {}, m.kind), h("td", {}, m.preview),
        h("td", {}, chip(m.status), m.last_error ? ` ${m.last_error}` : "")))) : empty("Nenhuma mensagem ainda."));
  }

  // ------------------------------------------------------------------ equipe (admin)
  async function staff() {
    const rows = await get("/api/v1/staff");
    const form = h("form", { class: "hc-form hc-card" },
      field("Nome", h("input", { name: "name", required: true })), field("E-mail (Google)", h("input", { type: "email", name: "email", required: true })),
      field("Celular", h("input", { name: "phone" })),
      field("Papel", h("select", { name: "role" }, h("option", { value: "coordinator" }, "Coordenação"), h("option", { value: "admin" }, "Admin"))),
      h("button", { class: "hc-btn", type: "submit" }, "Cadastrar"));
    form.addEventListener("submit", (e) => { e.preventDefault(); act(form.querySelector("button"), async () => { await post("/api/v1/staff", formData(form)); staff(); }, "Cadastrado: a pessoa entra com o Google desse e-mail"); });
    clear(view, h("h1", {}, "Equipe"),
      table(["Nome", "Papel", "E-mail", "Celular", "Conta"], rows.map((u) => h("tr", {}, h("td", {}, u.name),
        h("td", {}, u.role === "admin" ? "Admin" : "Coordenação"), h("td", {}, u.email || ""), h("td", {}, u.phone || ""), h("td", {}, chip(u.status))))),
      h("h2", {}, "Nova pessoa na equipe"), form);
  }

  render();
})();
