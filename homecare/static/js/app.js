/* App do cuidador (celular): hoje, convocações, agenda e extrato. Tudo também funciona pelo WhatsApp. */
"use strict";
(() => {
  const { h, clear, get, post, act, toast, chip, field, time, dayTime, range, money, date, STATUS, CATEGORY } = HC;
  const view = document.getElementById("view");
  const btn = (label, onclick, cls = "") => h("button", { class: `hc-btn ${cls}`, type: "button", onclick }, label);
  const empty = (t) => h("p", { class: "hc-muted" }, t);

  const routes = { hoje: today, agenda: agenda, extrato: statement };
  async function render() {
    const name = location.hash.replace(/^#\//, "") || "hoje";
    for (const a of document.querySelectorAll(".hc-tabbar a")) {
      if (a.getAttribute("href") === `#/${name}`) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    }
    clear(view, empty("Carregando…"));
    try { await (routes[name] || today)(); } catch (e) { clear(view, h("div", { class: "hc-msg hc-err", role: "alert" }, e.message)); }
  }
  window.addEventListener("hashchange", render);

  function where() {
    return new Promise((resolve) => {
      if (!navigator.geolocation) return resolve({});
      navigator.geolocation.getCurrentPosition((p) => resolve({ lat: p.coords.latitude, lng: p.coords.longitude }),
        () => resolve({}), { timeout: 8000, maximumAge: 60000 });
    });
  }

  async function today() {
    const d = await get("/api/v1/my/today");
    const parts = [h("h1", {}, "Hoje")];

    for (const o of d.offers) {
      parts.push(h("section", { class: "hc-card hc-highlight hc-stack" },
        h("h2", {}, "Convocação de plantão"),
        h("p", {}, h("strong", {}, o.patient_name), h("br"), range(o.starts_at, o.ends_at), h("br"), CATEGORY[o.required_category]),
        h("p", { class: "hc-muted hc-small" }, `Responda até ${dayTime(o.expires_at)}. Sem resposta, conta como recusa.`),
        h("div", { class: "hc-row" },
          btn("Aceitar", (e) => act(e.target, () => post(`/api/v1/shifts/${o.id}/response`, { accepted: true }).then(render), "Plantão confirmado")),
          btn("Recusar", (e) => act(e.target, () => post(`/api/v1/shifts/${o.id}/response`, { accepted: false }).then(render), "Recusa registrada"), "hc-ghost"))));
    }

    const s = d.current;
    if (s) parts.push(currentShift(s));
    else parts.push(h("section", { class: "hc-card" }, h("h2", {}, "Nenhum plantão agora"),
      empty("O check-in abre 30 minutos antes do início do plantão.")));

    parts.push(h("h2", {}, "Próximos plantões"),
      d.upcoming.filter((u) => !s || u.id !== s.id).length ? h("div", { class: "hc-stack" }, d.upcoming.filter((u) => !s || u.id !== s.id).map((u) =>
        h("div", { class: "hc-card" }, h("strong", {}, u.patient_name), h("br"), range(u.starts_at, u.ends_at), " ", chip(u.status)))) :
        empty("Nenhum nos próximos 7 dias."));
    clear(view, ...parts);
  }

  function currentShift(s) {
    const box = h("section", { class: "hc-card hc-stack" },
      h("h2", {}, s.patient_name), h("p", {}, range(s.starts_at, s.ends_at), " ", chip(s.status)),
      s.patient_address ? h("p", { class: "hc-muted" }, s.patient_address) : null);
    if (s.status === "confirmed") {
      box.append(btn("Cheguei: fazer check-in", (e) => act(e.target, async () => {
        await post(`/api/v1/shifts/${s.id}/check-in`, await where()); render();
      }, "Check-in registrado"), "hc-block"));
      return box;
    }
    // em andamento: tarefas, nota, ocorrência e check-out
    const tasks = s.tasks || [];
    if (tasks.length) {
      box.append(h("h3", {}, "Tarefas"), ...tasks.map((t) => {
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
        act(e.target, async () => { await post(`/api/v1/shifts/${s.id}/check-out`, await where()); render(); }, "Check-out registrado. Bom descanso!");
      }, "hc-block"));
    return box;
  }

  async function agenda() {
    const from = HC.localDate(new Date());
    const to = HC.localDate(new Date(Date.now() + 13 * 86400000));
    const d = await get(`/api/v1/schedule?from=${from}&to=${to}`);
    const days = Object.entries(d.days);
    clear(view, h("h1", {}, "Minha agenda"), h("p", { class: "hc-muted" }, "Próximas duas semanas."),
      days.length ? h("div", { class: "hc-stack" }, days.map(([day, list]) => h("section", { class: "hc-stack" },
        h("h2", {}, date(day)), ...list.map((s) => h("div", { class: "hc-card" },
          h("strong", {}, s.patient_name), h("br"), `${time(s.starts_at)}–${time(s.ends_at)} `, chip(s.status)))))) :
        empty("Nenhum plantão nas próximas duas semanas."));
  }

  async function statement() {
    const d = await get("/api/v1/my/statement");
    const total = (k) => money(d.totals[k] || 0);
    clear(view, h("h1", {}, "Extrato"),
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
