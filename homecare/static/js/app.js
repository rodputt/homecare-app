/* App do cuidador (celular): hoje, convocações, agenda e extrato. Tudo também funciona pelo WhatsApp. */
"use strict";
(() => {
  const { h, clear, get, post, act, toast, chip, field, time, dayTime, range, money, date, STATUS, CATEGORY } = HC;
  const view = document.getElementById("view");
  const btn = (label, onclick, cls = "") => h("button", { class: `hc-btn ${cls}`, type: "button", onclick }, label);
  const empty = (t) => h("p", { class: "hc-muted" }, t);

  const routes = { hoje: () => today(false), convites: () => today(true), agenda: agenda, extrato: statement, perfil: profile };
  const FIRST = (view.dataset.name || "").split(" ")[0];
  const hello = () => { const hr = new Date().getHours(); return hr < 12 ? "Bom dia" : hr < 18 ? "Boa tarde" : "Boa noite"; };
  document.getElementById("today-date").textContent = new Intl.DateTimeFormat("pt-BR", { weekday: "short", day: "numeric", month: "short" }).format(new Date());
  async function render() {
    const name = location.hash.replace(/^#\//, "") || "hoje";
    for (const a of document.querySelectorAll(".hc-tabbar a")) {
      if (a.getAttribute("href") === `#/${name}`) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    }
    clear(view, empty("Carregando…"));
    try { await (routes[name] || routes.hoje)(); } catch (e) { clear(view, h("div", { class: "hc-msg hc-err", role: "alert" }, e.message)); }
  }
  window.addEventListener("hashchange", render);

  function where() {
    return new Promise((resolve) => {
      if (!navigator.geolocation) return resolve({});
      navigator.geolocation.getCurrentPosition((p) => resolve({ lat: p.coords.latitude, lng: p.coords.longitude }),
        () => resolve({}), { timeout: 8000, maximumAge: 60000 });
    });
  }

  async function today(allOffers) {
    const d = await get("/api/v1/my/today");
    const parts = [h("h1", {}, `${hello()}, ${FIRST}`)];

    const s = d.current;
    if (s) parts.push(currentShift(s));
    else parts.push(h("section", { class: "hc-card" }, h("h2", {}, "Nenhum plantão agora"),
      empty("O check-in abre 30 minutos antes do início do plantão.")));
    if (d.offers.length) parts.push(h("h2", {}, d.offers.length === 1 ? "1 convite para responder" : `${d.offers.length} convites para responder`));
    for (const o of allOffers ? d.offers : d.offers.slice(0, 2)) {
      parts.push(h("section", { class: "hc-card hc-offer hc-stack" },
        h("p", {}, h("strong", {}, o.patient_name), h("br"), range(o.starts_at, o.ends_at), h("br"), CATEGORY[o.required_category]),
        h("p", { class: "hc-muted hc-small" }, `Responda até ${dayTime(o.expires_at)}. Sem resposta, conta como recusa.`),
        h("div", { class: "hc-row" },
          btn("Aceitar", (e) => act(e.target, () => post(`/api/v1/shifts/${o.id}/response`, { accepted: true }).then(render), "Plantão confirmado")),
          btn("Recusar", (e) => act(e.target, () => post(`/api/v1/shifts/${o.id}/response`, { accepted: false }).then(render), "Recusa registrada"), "hc-ghost"))));
    }

    if (!allOffers && d.offers.length > 2) parts.push(h("a", { class: "hc-btn hc-ghost hc-block", href: "#/convites" }, `Ver os outros ${d.offers.length - 2} convites`));


    parts.push(h("h2", {}, "Próximos plantões"),
      d.upcoming.filter((u) => !s || u.id !== s.id).length ? h("div", { class: "hc-stack" }, d.upcoming.filter((u) => !s || u.id !== s.id).map((u) =>
        h("div", { class: "hc-card" }, h("strong", {}, u.patient_name), h("br"), range(u.starts_at, u.ends_at), " ", chip(u.status)))) :
        empty("Nenhum nos próximos 7 dias."));
    clear(view, ...parts);
  }

  function currentShift(s) {
    const here = s.status === "in_progress";
    const box = h("section", { class: `hc-card hc-stack ${here ? "hc-presence" : ""}` },
      here ? h("div", { class: "hc-presence-card" }, h("img", { src: "/static/brand/eca-simbolo.svg", alt: "", class: "hc-presence-sym", "aria-hidden": "true" }),
        h("strong", {}, "Você está na casa")) : null,
      h("h2", {}, s.patient_name),
      h("p", { class: "hc-mono hc-small" }, `${time(s.starts_at)}–${time(s.ends_at)}`, s.check_in_at ? ` · check-in ${time(s.check_in_at)}` : "", here ? "" : " ", here ? "" : chip(s.status)),
      s.patient_address && !here ? h("p", { class: "hc-muted" }, s.patient_address) : null);
    if (s.status === "confirmed") {
      box.append(btn("Cheguei: fazer check-in", (e) => act(e.target, async () => {
        await post(`/api/v1/shifts/${s.id}/check-in`, await where()); render();
      }, "Check-in registrado"), "hc-block"));
      return box;
    }
    // em andamento: tarefas, nota, ocorrência e check-out
    const tasks = s.tasks || [];
    if (tasks.length) {
      box.append(h("h3", {}, "Rotina"), ...tasks.map((t) => {
        const cb = h("input", { type: "checkbox", id: `t${t.id}`, checked: !!t.done_at, disabled: !!t.done_at });
        cb.addEventListener("change", () => act(cb, () => post(`/api/v1/shifts/${s.id}/tasks/${t.id}/done`).then(() => { cb.disabled = true; }), "Tarefa feita"));
        return h("label", { class: "hc-task", for: `t${t.id}` }, cb,
          h("span", {}, t.title, t.suggested_time ? h("span", { class: "hc-muted" }, ` · ${t.suggested_time}`) : "", t.required ? "" : h("span", { class: "hc-muted" }, " (opcional)")));
      }));
    }
    const note = h("textarea", { name: "body", placeholder: "Como foi? Alimentação, humor, remédios…", "aria-label": "Nota" });
    const photo = h("input", { type: "file", name: "photo", accept: "image/*", capture: "environment", "aria-label": "Foto" });
    const sendNote = btn("Salvar nota", (e) => act(e.target, async () => {
      if (!note.value.trim() && !photo.files.length) throw new Error("escreva a nota ou escolha uma foto");
      if (photo.files.length) {
        const fd = new FormData();
        fd.append("body", note.value.trim());
        fd.append("photo", photo.files[0]);
        await post(`/api/v1/shifts/${s.id}/notes`, fd);
      } else {
        await post(`/api/v1/shifts/${s.id}/notes`, { body: note.value.trim() });
      }
      note.value = ""; photo.value = "";
    }, "Nota registrada"), "hc-ghost");
    const sev = h("select", { "aria-label": "Gravidade" }, h("option", { value: "low" }, "Baixa"), h("option", { value: "medium", selected: true }, "Média"), h("option", { value: "high" }, "Alta (urgente)"));
    const desc = h("textarea", { placeholder: "O que aconteceu?", "aria-label": "Descrição da ocorrência" });
    const sendInc = btn("Registrar ocorrência", (e) => act(e.target, async () => {
      if (!desc.value.trim()) throw new Error("descreva a ocorrência");
      await post(`/api/v1/shifts/${s.id}/incidents`, { severity: sev.value, description: desc.value.trim() });
      desc.value = "";
      if (sev.value === "high") toast("Em emergência médica, ligue 192 (SAMU).", "warn");
    }, "Coordenação avisada"), "hc-danger");
    box.append(
      h("h3", {}, "Nota do plantão"), note, field("Foto (opcional)", photo), sendNote,
      h("details", {}, h("summary", {}, "Registrar ocorrência"), h("div", { class: "hc-stack" }, field("Gravidade", sev), desc, sendInc)),
      btn("Saí: fazer check-out", (e) => {
        const left = tasks.filter((t) => t.required && !t.done_at).length;
        if (left && !window.confirm(`${left} tarefa(s) obrigatória(s) sem marcar. Fazer check-out mesmo assim?`)) return;
        act(e.target, async () => { await post(`/api/v1/shifts/${s.id}/check-out`, await where()); finished(s); });
      }, "hc-block"));
    return box;
  }

  // Fim do plantão: a Dona Claudia agradece (momento humano do guia da marca).
  function finished(s) {
    clear(view, h("section", { class: "hc-done hc-stack" },
      h("div", { class: "hc-arch" }, h("img", { src: "/static/brand/claudia-contente.svg", alt: "Dona Claudia, contente" })),
      h("h1", {}, "Plantão concluído"),
      h("p", {}, `Obrigada, ${FIRST}. A família de ${s.patient_name} recebe o resumo do dia pelo WhatsApp.`),
      h("p", { class: "hc-mono hc-small hc-muted" }, `${time(s.starts_at)}–${time(s.ends_at)}`),
      btn("Voltar para hoje", () => { location.hash = "#/hoje"; render(); }, "hc-ghost hc-block")));
  }

  async function agenda() {
    const from = HC.localDate(new Date());
    const to = HC.localDate(new Date(Date.now() + 6 * 86400000));
    const d = await get(`/api/v1/schedule?from=${from}&to=${to}`);
    const all = Object.values(d.days).flat();
    const hours = Math.round(all.reduce((a, s) => a + (new Date(s.ends_at) - new Date(s.starts_at)), 0) / 36e5);
    const days = [...Array(7)].map((_, i) => HC.localDate(new Date(Date.now() + i * 86400000)));
    const wd = new Intl.DateTimeFormat("pt-BR", { weekday: "short", day: "numeric", timeZone: "America/Sao_Paulo" });
    clear(view, h("h1", {}, "Sua semana"),
      h("div", { class: "hc-chips" }, h("span", { class: "hc-chip hc-chip-soft" }, `${all.length} ${all.length === 1 ? "plantão" : "plantões"}`),
        h("span", { class: "hc-chip hc-chip-mist" }, `${hours} horas`)),
      h("ul", { class: "hc-agenda" }, days.map((day) => {
        const list = d.days[day] || [];
        const label = wd.format(new Date(day + "T12:00:00Z")).replace(".", "");
        if (!list.length) return h("li", {}, h("span", { class: "hc-day" }, label), h("span", { class: "hc-muted" }, "—"), h("span", { class: "hc-off" }, "folga"));
        return list.map((s) => h("li", {}, h("span", { class: "hc-day" }, label),
          h("span", {}, s.patient_name, s.status === "offered" ? h("span", {}, " ", chip(s.status)) : ""),
          h("span", { class: "hc-when" }, `${time(s.starts_at)}–${time(s.ends_at)}`)));
      })));
  }

  function profile() {
    const v = view.dataset;
    clear(view, h("h1", {}, "Perfil"),
      h("section", { class: "hc-card" }, h("dl", { class: "hc-dl" },
        h("dt", {}, "Nome"), h("dd", {}, v.name), h("dt", {}, "Celular"), h("dd", { class: "hc-mono" }, v.phone || "—"),
        h("dt", {}, "E-mail"), h("dd", {}, v.email || "—"))),
      h("p", { class: "hc-small hc-muted" }, "Para mudar seus dados ou a chave Pix, fale com a coordenação. Tudo também funciona pelo WhatsApp com a Dona Claudia: mande AJUDA."),
      h("form", { method: "post", action: "/logout" }, h("button", { class: "hc-btn hc-ghost hc-block", type: "submit" }, "Sair")));
  }

  async function statement() {
    const d = await get("/api/v1/my/statement");
    const total = (k) => money(d.totals[k] || 0);
    clear(view, h("h1", {}, "Ganhos"),
      h("div", { class: "hc-grid" },
        h("div", { class: "hc-card" }, h("div", { class: "hc-kpi" }, total("pending")), h("div", { class: "hc-kpi-label" }, "a aprovar")),
        h("div", { class: "hc-card" }, h("div", { class: "hc-kpi" }, total("approved")), h("div", { class: "hc-kpi-label" }, "aprovado, a pagar")),
        h("div", { class: "hc-card" }, h("div", { class: "hc-kpi" }, total("paid")), h("div", { class: "hc-kpi-label" }, "pago (bruto, 90 dias)"))),
      h("p", { class: "hc-muted hc-small" }, "Valores brutos com férias, 1/3, 13º e DSR do contrato intermitente. O valor pago é o líquido da folha."),
      h("h2", {}, "Pagamentos"),
      d.payouts.length ? h("div", { class: "hc-stack" }, d.payouts.map((p) => h("div", { class: "hc-card" },
        h("strong", {}, money(p.net_cents)), ` · ${date(p.starts_on)} a ${date(p.ends_on)} `, chip(p.status),
        p.receipt_url ? h("p", {}, h("a", { href: p.receipt_url, target: "_blank", rel: "noopener" }, "Comprovante")) : null))) : empty("Nenhum pagamento ainda."),
      h("h2", {}, "Plantões"),
      d.items.length ? h("div", { class: "hc-stack" }, d.items.map((i) => h("div", { class: "hc-card hc-stack" },
        h("div", { class: "hc-row hc-between" }, h("strong", {}, i.patient_name || "Plantão"), chip(i.status)),
        h("span", {}, `${range(i.starts_at, i.ends_at)} · ${(i.minutes / 60).toFixed(1).replace(".", ",")}h · ${money(i.total_cents)}`),
        ["pending", "approved"].includes(i.status) && !i.payout_id ? h("button", { class: "hc-linkbtn", type: "button", onclick: (e) => {
          const reason = window.prompt("O que está errado neste plantão? (horas, valor…)");
          if (!reason) return;
          act(e.target, () => post("/api/v1/disputes", { pay_item_id: i.id, reason }).then(statement), "Contestação enviada à coordenação");
        } }, "Contestar") : null))) : empty("Nenhum plantão realizado nos últimos 90 dias."));
  }

  render();
})();
