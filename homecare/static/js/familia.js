/* Eça Família: o app de quem contrata. Quatro seções (Hoje, Perfil do idoso, Equipe e Pagar) e a entrevista
   em que a Dona Claudia monta o perfil do idoso com a família, no mesmo jeito da entrevista dos profissionais. */
"use strict";
(() => {
  const { h, clear, get, post, put, del, act, time, date, dayTime, money, toast, chip, icon, meta, avatar, profileCard, CATEGORY } = HC;
  const view = document.getElementById("view");
  const CLEANING = view.dataset.line === "cleaning";
  const FIRST = (view.dataset.name || "").split(" ")[0];
  const KIND = { chegada: "Chegada", saida: "Saída", tarefa: "Feito", nota: "Recado", ocorrencia: "Atenção" };
  const KIND_ICON = { chegada: "arrow", saida: "logout", tarefa: "check", nota: "note", ocorrencia: "alert" };
  const INVOICE = { pending: "a pagar", overdue: "vencida", paid: "paga", refunded: "estornada" };
  const LATER = "hc-familia-perfil-depois";
  const empty = (t) => h("p", { class: "hc-muted" }, t);
  const hours = (m) => `${Math.floor(m / 60)}h${m % 60 ? String(m % 60).padStart(2, "0") : ""}`;
  // "Dona Lúcia Fernandes" -> "Dona Lúcia"; "Casa Marcos Lima" -> "Casa Marcos".
  const shortName = (full) => full.split(" ").slice(0, 2).join(" ");
  const fem = (name) => /^(dona|sra\.?|vó|tia)\s/i.test(name);

  let overview = null;
  const load = async (fresh) => (overview = !fresh && overview ? overview : await get("/api/v1/family/overview"));

  const routes = { hoje: today, idoso: patientTab, equipe: teamTab, pagamentos: payTab,
                   entrevista: (pid) => interview(pid, false), "editar-perfil": (pid) => interview(pid, true),
                   profissional: caregiverPage, companhia: companionPage, "pedir-companhia": companionForm,
                   agenda: agendaTab, "plantao-extra": extraForm, rotina: routineEditor };

  async function render() {
    let [name, arg] = location.hash.replace(/^#\//, "").split("/");
    name = routes[name] ? name : "hoje";
    closeSheet();
    try {
      const d = await load(name === "hoje");
      // Perfil do idoso ainda não contado: a entrevista abre sozinha ao entrar (uma vez por sessão).
      if (name === "hoje" && d.ask_profile && !sessionStorage.getItem(LATER)) {
        history.replaceState(null, "", `#/entrevista/${d.ask_profile}`);
        [name, arg] = ["entrevista", String(d.ask_profile)];
      }
      const p = d.patients[0];
      const tab = document.getElementById("tab-idoso");
      if (p && tab) tab.lastChild.textContent = CLEANING ? "Casa" : shortName(p.name).split(" ").pop();
    } catch (e) {
      clear(view, h("div", { class: "hc-msg hc-err", role: "alert" }, e.message));
      return;
    }
    document.body.classList.toggle("hc-interviewing", name === "entrevista" || name === "editar-perfil");
    for (const a of document.querySelectorAll(".hc-tabbar a")) {
      const tab = name === "profissional" ? "equipe" : name === "companhia" || name === "pedir-companhia" ? "hoje"
        : name === "plantao-extra" || name === "rotina" ? "agenda" : name;
      if (a.getAttribute("href") === `#/${tab}`) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    }
    clear(view, empty("Carregando…"));
    try { await routes[name](arg ? parseInt(arg, 10) : null); } catch (e) { clear(view, h("div", { class: "hc-msg hc-err", role: "alert" }, e.message)); }
    window.scrollTo({ top: 0 });
  }
  window.addEventListener("hashchange", render);

  // Folha por cima da página (perfil de quem cuida, detalhe da fatura). Fecha no botão, no fundo ou com Esc.
  const sheet = h("div");
  document.body.append(sheet);
  function closeSheet() { sheet.replaceChildren(); }
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeSheet(); });
  function openSheet(label, ...content) {
    const close = h("button", { class: "hc-btn hc-ghost hc-sm", type: "button", onclick: closeSheet }, "Fechar");
    sheet.replaceChildren(h("div", { class: "hc-drawer-bg", onclick: closeSheet }),
      h("aside", { class: "hc-drawer hc-stack", role: "dialog", "aria-modal": "true", "aria-label": label },
        h("div", { class: "hc-row hc-between" }, h("span"), close), ...content));
    close.focus();
  }

  /* ------------------------------------------------------------------------------------------- Hoje */

  async function today() {
    const d = overview;
    const parts = [];
    for (const p of d.patients) parts.push(...dayCard(p));
    // Fatura em aberto aparece aqui também, com um toque para pagar.
    try {
      const bill = await get("/api/v1/family/billing");
      const open = bill.patients.reduce((s, b) => s + b.open_cents, 0);
      if (open) parts.splice(1, 0, h("a", { class: "hc-nudge", href: "#/pagamentos" }, icon("wallet"),
        h("span", {}, h("strong", {}, `${money(open)} em aberto`), h("small", {}, "Toque para pagar")), icon("arrow")));
    } catch (_) { /* sem faturas */ }
    // Companhia: visita curta (conversa, consulta, mercado) feita por alguém da equipe. Só no cuidado.
    if (!CLEANING) {
      const comp = await get("/api/v1/family/companion").catch(() => null);
      const next = comp && comp.patients.flatMap((c) => c.upcoming)[0];
      parts.splice(2, 0, h("a", { class: "hc-nudge", href: "#/companhia" }, icon("care"),
        h("span", {}, h("strong", {}, "Companhia"), h("small", {}, next
          ? `${next.purpose_label} · ${dayTime(next.starts_at)}`
          : "Conversa, consulta, mercado")), icon("arrow")));
    }
    // No app nativo a barra de abas do site fica escondida: estes atalhos levam às outras seções.
    const p = d.patients[0];
    parts.push(h("ul", { class: "hc-rows hc-only-nativo" },
      row("heart", CLEANING ? "Sobre a casa" : `Perfil ${fem(p.name) ? "da" : "do"} ${shortName(p.name)}`, "#/idoso"),
      row("people", "Quem cuida", "#/equipe"), row("wallet", "Pagamentos", "#/pagamentos")));
    clear(view, ...parts);
  }
  const row = (ic, label, href, small) => h("li", {}, h("a", { class: "hc-rowlink", href }, icon(ic), h("span", {}, label, small ? h("small", {}, small) : null)));

  function dayCard(p) {
    const d = p.day, w = p.week;
    const parts = [];
    const head = (title) => h("div", { class: "hc-family-head" },
      h("a", { href: "#/idoso", "aria-label": "Ver perfil" }, avatar({ name: p.name, photo_url: p.photo_url }, "md")),
      h("h1", { class: "hc-family-title" }, title));
    if (d.here) {
      parts.push(head(CLEANING ? "Sua casa está sendo cuidada agora" : `${shortName(p.name)} está bem acompanhad${fem(p.name) ? "a" : "o"} agora`),
        h("section", { class: "hc-card hc-presence hc-presence-card", role: "status" },
          h("img", { src: "/static/brand/eca-simbolo.svg", alt: "", class: "hc-presence-sym", "aria-hidden": "true" }),
          h("div", {}, h("strong", {}, `${d.here.caregiver_name} está lá`),
            h("div", { class: "hc-small" }, `${time(d.here.check_in_at)}–${time(d.here.ends_at)}`))));
    } else {
      parts.push(head(shortName(p.name)),
        h("section", { class: "hc-card hc-quiet" },
          meta("home", "Ninguém na casa agora"),
          d.next ? meta("calendar", d.next.caregiver_name ? `${d.next.caregiver_name} · ${dayTime(d.next.starts_at)}–${time(d.next.ends_at)}`
            : `${dayTime(d.next.starts_at)} · escolhendo quem vai`) : null));
    }
    if (!p.profile_done) {
      parts.push(h("a", { class: "hc-nudge", href: `#/entrevista/${p.id}` }, h("img", { class: "hc-talk-face", src: "/static/brand/claudia-feliz.svg", alt: "" }),
        h("span", {}, h("strong", {}, CLEANING ? "Conte como é a casa" : `Conte quem é ${shortName(p.name)}`), h("small", {}, "2 minutos com a Dona Claudia")), icon("arrow")));
    }
    parts.push(h("h2", {}, "Hoje"));
    parts.push(d.events.length ? h("ol", { class: "hc-timeline" }, d.events.map((e) =>
      h("li", { class: `hc-tl-${e.kind}` }, h("span", { class: "hc-tl-time" }, time(e.at)),
        h("span", { class: "hc-meta" }, icon(KIND_ICON[e.kind] || "note"), h("span", {}, h("span", { class: "hc-sr" }, `${KIND[e.kind]}: `), e.text)))))
      : empty("Nada registrado ainda."));
    parts.push(h("h2", {}, "Semana"),
      h("div", { class: "hc-tiles" },
        h("div", { class: "hc-tile" }, icon("check"), h("strong", {}, `${w.done}/${w.planned_so_far}`), h("span", {}, CLEANING ? "Visitas" : "Plantões")),
        h("div", { class: "hc-tile" }, icon("calendar"), h("strong", {}, String(w.planned_week)), h("span", {}, "Previstos")),
        h("div", { class: "hc-tile" }, icon("alert"), h("strong", {}, String(w.incidents || 0)), h("span", {}, "Ocorrências"))));
    if ((w.team || []).length) {
      parts.push(h("h2", {}, "Quem cuida"),
        h("ul", { class: "hc-team" }, w.team.map((t) => h("li", {},
          h("a", { href: `#/profissional/${t.id}` }, avatar(t, "md"), t.name.split(" ")[0])))));
    }
    return parts;
  }

  /* ------------------------------------------------------------------------------------------ Companhia */
  // Visita curta pedida pela família (modelo "Pals"): alguém da equipe para conversar, levar à consulta,
  // ir ao mercado, passear ou ajudar com o celular. Sem banho, troca ou remédio.
  const COMP_STATUS = { open: "procurando", offered: "convidando", confirmed: "confirmada", in_progress: "agora",
                        completed: "feita", approved: "feita", paid: "feita", no_show: "não aconteceu" };
  const COMP_DOT = { open: "offered", offered: "offered", confirmed: "confirmed", in_progress: "in_progress",
                     completed: "completed", approved: "completed", paid: "completed", no_show: "no_show" };
  let companion = null;

  // Motivo já escolhido na tela da Companhia: o formulário abre com ele marcado.
  let pickedPurpose = null;
  const SUBLINE = { conversa: "Um café e boa prosa", consulta: "Vai junto e anota tudo", mercado: "Compras e farmácia",
                    passeio: "Praça, missa, visita", celular: "Vídeo com a família", casa: "Arrumar, cozinhar junto" };

  async function companionPage() {
    companion = await get("/api/v1/family/companion");
    const icons = Object.fromEntries(companion.purposes.map((p) => [p.value, p.icon]));
    const c0 = companion.patients[0];
    const parts = [h("a", { class: "hc-linkbtn hc-backlink", href: "#/hoje" }, "← Hoje"),
      h("section", { class: "hc-comp-hero" },
        h("span", { class: "hc-comp-badge" }, icon("care")),
        h("h1", {}, "Companhia"),
        h("p", { class: "hc-muted" }, c0 ? `Alguém da equipe com ${shortName(c0.patient_name)} por algumas horas.` : "Alguém da equipe por algumas horas."),
        h("ol", { class: "hc-comp-steps" },
          h("li", {}, icon("chat"), h("span", {}, "Você pede")),
          h("li", {}, icon("people"), h("span", {}, "Alguém perto aceita")),
          h("li", {}, icon("star"), h("span", {}, "Você avalia"))))];
    for (const c of companion.patients) {
      if (companion.patients.length > 1) parts.push(h("h2", {}, shortName(c.patient_name)));
      // Cada motivo é um atalho: toca e o pedido abre com ele marcado.
      parts.push(h("h2", {}, "O que vai ser?"),
        h("div", { class: "hc-purposes" }, companion.purposes.map((p) =>
          h("a", { class: "hc-purpose", href: `#/pedir-companhia/${c.patient_id}`, onclick: () => { pickedPurpose = p.value; } },
            h("span", { class: "hc-purpose-ic" }, icon(p.icon)), h("strong", {}, p.label), h("small", {}, SUBLINE[p.value] || "")))));
      parts.push(h("h2", {}, "Próximas"), c.upcoming.length
        ? h("ul", { class: "hc-rows" }, c.upcoming.map((v) => h("li", {}, h("div", { class: "hc-rowlink hc-comp" },
            h("span", { class: "hc-purpose-ic is-sm" }, icon(icons[v.purpose] || "care")),
            h("span", {}, v.purpose_label, " ", chip(COMP_DOT[v.status], COMP_STATUS[v.status]),
              h("small", {}, `${dayTime(v.starts_at)}–${time(v.ends_at)}${v.caregiver ? " · " + v.caregiver.name.split(" ")[0] : ""}`)),
            v.can_cancel ? h("button", { class: "hc-linkbtn", type: "button",
              onclick: (e) => act(e.target, () => post(`/api/v1/family/companion/${v.id}/cancel`).then(companionPage), "Visita cancelada") }, "Cancelar") : null))))
        : h("p", { class: "hc-meta hc-muted" }, icon("calendar"), h("span", {}, "Nenhuma marcada.")));
      if (c.past.length) {
        parts.push(h("h2", {}, "Feitas"), h("ul", { class: "hc-rows" }, c.past.map((v) => h("li", {}, h("div", { class: "hc-rowlink hc-comp" },
          v.caregiver ? avatar(v.caregiver, "sm") : h("span", { class: "hc-purpose-ic is-sm" }, icon(icons[v.purpose] || "care")),
          h("span", {}, h("span", { class: "hc-meta" }, icon(icons[v.purpose] || "care"), h("span", {}, `${v.purpose_label} · ${v.caregiver ? v.caregiver.name.split(" ")[0] : "Equipe"}`)),
            h("small", {}, dayTime(v.starts_at))),
          v.can_rate ? stars(v) : v.rating ? h("span", { class: "hc-stars is-done", "aria-label": `${v.rating} de 5` },
            [1, 2, 3, 4, 5].map((n) => icon("star", n <= v.rating ? "is-on" : ""))) : null)))));
      }
      parts.push(h("ul", { class: "hc-comp-facts" },
        h("li", {}, icon("wallet"), h("span", {}, h("strong", {}, money(c.hourly_cents)), " por hora")),
        h("li", {}, icon("shield"), h("span", {}, "Só gente da equipe")),
        h("li", {}, icon("x"), h("span", {}, "Sem banho nem remédio")),
        h("li", {}, icon("timer"), h("span", {}, "Cancele até 2h antes"))));
    }
    if (!companion.patients.length) parts.push(empty("Companhia é para famílias do Home Care."));
    clear(view, ...parts);
  }

  function stars(v) {
    const box = h("span", { class: "hc-stars", role: "group", "aria-label": "Avaliar a visita" });
    for (let n = 1; n <= 5; n++) {
      box.append(h("button", { class: "hc-iconbtn", type: "button", "aria-label": `${n} de 5`,
        onclick: (e) => act(e.currentTarget, () => post(`/api/v1/family/companion/${v.id}/rating`, { stars: n }).then(companionPage), "Obrigado") },
        icon("star")));
    }
    return box;
  }

  async function companionForm(pid) {
    companion = companion || await get("/api/v1/family/companion");
    const c = companion.patients.find((x) => x.patient_id === pid) || companion.patients[0];
    if (!c) { location.hash = "#/companhia"; return; }
    let purpose = pickedPurpose;
    pickedPurpose = null;
    const opts = companion.purposes.map((p) => {
      const b = h("button", { class: "hc-purpose", type: "button", "aria-pressed": String(p.value === purpose) },
        h("span", { class: "hc-purpose-ic" }, icon(p.icon)), h("strong", {}, p.label));
      b.addEventListener("click", () => { purpose = p.value; for (const o of opts) o.setAttribute("aria-pressed", String(o === b)); sync(); });
      return b;
    });
    const tomorrow = HC.localDate(new Date(Date.now() + 86400000));
    const day = h("input", { type: "date", name: "date", required: "", min: tomorrow, value: tomorrow });
    const start = h("input", { type: "time", name: "start", required: "", min: "07:00", max: "20:00", step: "1800", value: "14:00" });
    const dur = h("select", { name: "minutes" }, companion.durations.map((m) => h("option", { value: String(m) }, `${m / 60}h`)));
    dur.value = "120";
    const note = h("textarea", { name: "note", rows: "3", maxlength: "300", placeholder: "Ex.: consulta às 15h no Hospital…" });
    const cost = h("p", { class: "hc-meta" }, icon("wallet"), h("span"));
    const send = h("button", { class: "hc-btn hc-block", type: "submit", disabled: "" }, icon("check"), "Pedir");
    function sync() {
      cost.lastChild.textContent = `${money(c.hourly_cents * parseInt(dur.value, 10) / 60)} · só o tempo da visita`;
      send.disabled = !purpose;
    }
    dur.addEventListener("change", sync);
    const form = h("form", { class: "hc-stack" },
      h("div", { class: "hc-purposes is-pick", role: "group", "aria-label": "Motivo da visita" }, opts),
      HC.field("Dia", day), HC.field("Começa", start), HC.field("Duração", dur), HC.field("Recado (opcional)", note),
      cost, send);
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      act(send, async () => {
        const v = await post(`/api/v1/family/patients/${c.patient_id}/companion`,
          { date: day.value, start: start.value, minutes: parseInt(dur.value, 10), purpose, note: note.value.trim() || null });
        toast(v.status === "offered" ? "Pedido feito. Já convidamos alguém da equipe." : "Pedido feito. A coordenação vai escalar alguém.");
        location.hash = "#/companhia";
      });
    });
    sync();
    clear(view, h("a", { class: "hc-linkbtn hc-backlink", href: "#/companhia" }, "← Companhia"),
      h("h1", {}, "Pedir companhia"), h("p", { class: "hc-muted" }, `Para ${shortName(c.patient_name)}. O que vai ser?`), form);
  }

  /* --------------------------------------------------------------------------------------------- Agenda */
  // A família cuida da agenda: vê as próximas duas semanas, pede plantão extra, cancela com 48h e muda a rotina.
  // A Dona Claudia convida quem está livre e perto; a coordenação só entra no que é crítico.
  const AG_STATUS = { open: "procurando", offered: "convidando", confirmed: "confirmado", in_progress: "agora",
                      completed: "feito", approved: "feito", paid: "feito", disputed: "em revisão" };
  const AG_DOT = { open: "offered", offered: "offered", confirmed: "confirmed", in_progress: "in_progress",
                   completed: "completed", approved: "completed", paid: "completed", disputed: "disputed" };
  const WEEK = ["", "Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"];
  const hhmm = (m) => `${String(Math.floor(m / 60) % 24).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
  const toMin = (t) => { const [a, b] = t.split(":").map(Number); return a * 60 + b; };
  let agendaData = null;

  async function hourly(pid) {
    try {
      const b = await get("/api/v1/family/billing");
      return (b.patients.find((x) => x.patient_id === pid) || {}).hourly_cents || null;
    } catch (_) { return null; }
  }

  async function agendaTab() {
    agendaData = await get("/api/v1/family/agenda");
    const list = agendaData.patients.filter((a) => a.line !== "cleaning");
    const parts = [h("h1", {}, "Agenda")];
    for (const a of list) {
      if (list.length > 1) parts.push(h("h2", {}, shortName(a.patient_name)));
      parts.push(a.enabled
        ? h("div", { class: "hc-purposes hc-ag-actions" },
            h("a", { class: "hc-purpose", href: `#/plantao-extra/${a.patient_id}` },
              h("span", { class: "hc-purpose-ic" }, icon("plus")), h("strong", {}, "Plantão extra"), h("small", {}, "Um dia a mais")),
            h("a", { class: "hc-purpose", href: `#/rotina/${a.patient_id}` },
              h("span", { class: "hc-purpose-ic" }, icon("repeat")), h("strong", {}, "Rotina da semana"), h("small", {}, routineLine(a.routine))))
        : h("section", { class: "hc-card hc-quiet" }, meta("lock", "A coordenação cuida desta agenda.")));
      parts.push(...agendaDays(a));
    }
    if (!list.length) parts.push(empty("Na limpeza, a central marca as visitas."));
    parts.push(h("details", {}, h("summary", {}, icon("help"), h("span", {}, "O que fica com a coordenação")),
      h("ul", { class: "hc-comp-facts" },
        h("li", {}, icon("clock"), h("span", {}, `Mudança a menos de ${agendaData.rules.cancel_notice_hours}h`)),
        h("li", {}, icon("steth"), h("span", {}, "Técnico ou enfermeiro")),
        h("li", {}, icon("alert"), h("span", {}, "Ninguém aceitou e está perto")),
        h("li", {}, icon("shield"), h("span", {}, "Ocorrências")))));
    clear(view, ...parts);
  }

  function routineLine(r) {
    if (!r || !r.slots.length) return "Montar";
    return `${hours(r.slots.reduce((t, s) => t + s.duration_minutes * s.headcount, 0))} por semana`;
  }

  function agendaDays(a) {
    if (!a.shifts.length) return [h("p", { class: "hc-meta hc-muted" }, icon("calendar"), h("span", {}, "Nada marcado nas próximas duas semanas."))];
    const byDay = new Map();
    for (const s of a.shifts) {
      const k = HC.localDate(new Date(s.starts_at));
      if (!byDay.has(k)) byDay.set(k, []);
      byDay.get(k).push(s);
    }
    const out = [];
    for (const list of byDay.values()) {
      out.push(h("h2", { class: "hc-ag-day" }, HC.day(list[0].starts_at)));
      out.push(h("ul", { class: "hc-rows" }, list.map((s) => h("li", {}, agendaRow(s)))));
    }
    return out;
  }

  function agendaRow(s) {
    const lead = s.caregiver
      ? h("a", { href: `#/profissional/${s.caregiver.id}`, "aria-label": `Perfil de ${s.caregiver.name}` }, avatar(s.caregiver, "sm"))
      : h("span", { class: "hc-purpose-ic is-sm" }, icon(s.kind === "companhia" ? "care" : "clock"));
    const title = s.caregiver ? s.caregiver.name.split(" ")[0] : s.kind === "companhia" ? s.purpose_label
      : s.category === "cuidador" ? "Plantão" : "Enfermagem";
    const tag = s.kind === "extra" ? "extra" : s.kind === "companhia" ? "companhia" : null;
    const state = s.central ? chip("offered", "coordenação cuidando")
      : s.status === "confirmed" ? null : chip(AG_DOT[s.status] || "offered", AG_STATUS[s.status] || s.status);
    let cancelBtn = null;
    if (s.can_cancel) {
      // Dois toques: "Cancelar" e depois "Confirmar".
      cancelBtn = h("button", { class: "hc-linkbtn", type: "button" }, "Cancelar");
      cancelBtn.addEventListener("click", (e) => {
        if (cancelBtn.dataset.sure !== "1") {
          cancelBtn.dataset.sure = "1";
          cancelBtn.textContent = "Confirmar cancelamento";
          return;
        }
        act(e.currentTarget, () => post(`/api/v1/family/shifts/${s.id}/cancel`).then(() => { overview = null; agendaTab(); }), "Plantão cancelado");
      });
    }
    return h("div", { class: "hc-rowlink hc-comp" }, lead,
      h("span", {}, h("strong", {}, title), tag ? h("span", { class: "hc-chip hc-chip-mist" }, tag) : null, state ? " " : null, state,
        h("small", {}, `${time(s.starts_at)}–${time(s.ends_at)} · ${hours(Math.round((new Date(s.ends_at) - new Date(s.starts_at)) / 60000))}`)),
      cancelBtn);
  }

  async function extraForm(pid) {
    agendaData = agendaData || await get("/api/v1/family/agenda");
    const a = agendaData.patients.find((x) => x.patient_id === pid) || agendaData.patients[0];
    if (!a || !a.enabled) { location.hash = "#/agenda"; return; }
    const price = await hourly(a.patient_id);
    const in2 = HC.localDate(new Date(Date.now() + 2 * 86400000));
    const day = h("input", { type: "date", name: "date", required: "", min: HC.localDate(new Date(Date.now() + 86400000)), value: in2 });
    const start = h("input", { type: "time", name: "start", required: "", step: "1800", value: "08:00" });
    const dur = h("select", { name: "minutes" }, agendaData.rules.extra_durations.map((m) => h("option", { value: String(m) }, hours(m))));
    dur.value = "360";
    const note = h("textarea", { name: "note", rows: "2", maxlength: "300", placeholder: "Ex.: vou viajar no fim de semana" });
    const cost = h("p", { class: "hc-meta" }, icon("wallet"), h("span"));
    const send = h("button", { class: "hc-btn hc-block", type: "submit" }, icon("check"), "Pedir plantão");
    const sync = () => {
      const m = parseInt(dur.value, 10);
      const end = hhmm(toMin(start.value || "08:00") + m);
      cost.lastChild.textContent = price ? `Até ${end} · ${money(price * m / 60)}` : `Até ${end}`;
    };
    dur.addEventListener("change", sync);
    start.addEventListener("change", sync);
    const form = h("form", { class: "hc-stack" },
      HC.field("Dia", day), HC.field("Começa", start), HC.field("Duração", dur), HC.field("Recado (opcional)", note), cost, send);
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      act(send, async () => {
        const s = await post(`/api/v1/family/patients/${a.patient_id}/shifts`,
          { date: day.value, start: start.value, minutes: parseInt(dur.value, 10), note: note.value.trim() || null });
        toast(s.status === "offered" ? "Pedido feito. A Dona Claudia já convidou alguém." : "Pedido feito. A coordenação vai escalar alguém.");
        overview = null;
        location.hash = "#/agenda";
      });
    });
    sync();
    clear(view, h("a", { class: "hc-linkbtn hc-backlink", href: "#/agenda" }, "← Agenda"),
      h("h1", {}, "Plantão extra"),
      h("p", { class: "hc-muted" }, `Para ${shortName(a.patient_name)}, com ${agendaData.rules.extra_notice_hours}h de antecedência.`), form);
  }

  async function routineEditor(pid) {
    agendaData = agendaData || await get("/api/v1/family/agenda");
    const a = agendaData.patients.find((x) => x.patient_id === pid) || agendaData.patients[0];
    if (!a || !a.enabled) { location.hash = "#/agenda"; return; }
    const r = a.routine, rules = agendaData.rules;
    const price = await hourly(a.patient_id);
    const locked = r.slots.filter((s) => s.locked);
    let slots = r.slots.filter((s) => !s.locked).map((s) => ({ weekday: s.weekday, start: toMin(s.start),
      duration_minutes: s.duration_minutes, preferred: s.preferred ? s.preferred.id : null }));

    const starts = [];
    for (let m = 0; m < 1440; m += 30) starts.push(m);
    const durs = [];
    for (let m = rules.routine_min; m <= rules.routine_max; m += 30) durs.push(m);
    const select = (label, opts, value, onchange) => {
      const el = h("select", { "aria-label": label }, opts.map(([v, t]) => h("option", { value: String(v) }, t)));
      el.value = String(value ?? "");
      el.addEventListener("change", () => onchange(el.value));
      return el;
    };

    const daysBox = h("div", { class: "hc-stack" });
    const total = h("p", { class: "hc-meta" }, icon("clock"), h("span"));
    function sum() {
      const m = slots.reduce((t, s) => t + s.duration_minutes, 0) + locked.reduce((t, s) => t + s.duration_minutes * s.headcount, 0);
      total.lastChild.textContent = price ? `${hours(m)} por semana · cerca de ${money(price * slots.reduce((t, s) => t + s.duration_minutes, 0) / 60)} de cuidador`
        : `${hours(m)} por semana`;
    }
    function draw() {
      const blocks = [];
      for (let d = 1; d <= 7; d++) {
        const mine = slots.filter((s) => s.weekday === d).sort((x, y) => x.start - y.start);
        const fixed = locked.filter((s) => s.weekday === d);
        const rows = [
          ...fixed.map((s) => h("li", { class: "hc-ag-slot is-locked" }, icon("lock"),
            h("span", {}, `${s.start}–${hhmm(toMin(s.start) + s.duration_minutes)} · ${CATEGORY[s.category] || s.category}`,
              h("small", {}, "Muda com a coordenação")))),
          ...mine.map((s) => h("li", { class: "hc-ag-slot" },
            select("Começa", starts.map((m) => [m, hhmm(m)]), s.start, (v) => { s.start = parseInt(v, 10); sum(); }),
            select("Duração", durs.map((m) => [m, hours(m)]), s.duration_minutes, (v) => { s.duration_minutes = parseInt(v, 10); sum(); }),
            select("Quem vai", [["", "Quem estiver livre"], ...a.team.map((t) => [t.id, t.name.split(" ")[0]])], s.preferred,
              (v) => { s.preferred = v ? parseInt(v, 10) : null; }),
            h("button", { class: "hc-iconbtn", type: "button", "aria-label": `Tirar plantão de ${WEEK[d]}`,
              onclick: () => { slots = slots.filter((x) => x !== s); draw(); } }, icon("x")))),
        ];
        const add = h("button", { class: "hc-linkbtn", type: "button" }, icon("plus"), mine.length || fixed.length ? "Outro horário" : "Adicionar");
        add.addEventListener("click", () => {
          const last = mine[mine.length - 1];
          slots.push(last ? { weekday: d, start: Math.min(last.start + last.duration_minutes, 1410), duration_minutes: last.duration_minutes, preferred: null }
            : { weekday: d, start: 480, duration_minutes: 480, preferred: null });
          draw();
        });
        blocks.push(h("section", { class: "hc-ag-weekday" }, h("h2", {}, WEEK[d]),
          rows.length ? h("ul", { class: "hc-ag-slots" }, rows) : h("p", { class: "hc-small hc-muted" }, "Sem plantão"), add));
      }
      daysBox.replaceChildren(...blocks);
      sum();
    }
    const from = h("input", { type: "date", name: "valid_from", required: "", min: r.first_change_day, value: r.first_change_day });
    const save = h("button", { class: "hc-btn hc-block", type: "submit" }, icon("check"), "Salvar rotina");
    const form = h("form", { class: "hc-stack" }, daysBox, HC.field("Começa a valer em", from), total, save,
      h("details", {}, h("summary", {}, icon("help"), h("span", {}, "Como funciona")),
        h("ul", { class: "hc-comp-facts" },
          h("li", {}, icon("calendar"), h("span", {}, `Vale a partir de ${rules.routine_notice_days} dias`)),
          h("li", {}, icon("people"), h("span", {}, "Horário igual fica com a mesma pessoa")),
          h("li", {}, icon("chat"), h("span", {}, "Horário novo: a Dona Claudia convida")),
          h("li", {}, icon("note"), h("span", {}, "Quem perdeu um plantão é avisado")))));
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      act(save, async () => {
        const res = await put(`/api/v1/family/patients/${a.patient_id}/routine`, { valid_from: from.value,
          slots: slots.map((s) => ({ weekday: s.weekday, start: hhmm(s.start), duration_minutes: s.duration_minutes,
                                     preferred_caregiver_id: s.preferred })) });
        toast(`Rotina nova a partir de ${date(res.valid_from)}.${res.offered ? ` ${res.offered} convite${res.offered > 1 ? "s" : ""} enviado${res.offered > 1 ? "s" : ""}.` : ""}`);
        agendaData = null;
        overview = null;
        location.hash = "#/agenda";
      });
    });
    draw();
    clear(view, h("a", { class: "hc-linkbtn hc-backlink", href: "#/agenda" }, "← Agenda"),
      h("h1", {}, "Rotina da semana"), h("p", { class: "hc-muted" }, shortName(a.patient_name)), form);
  }

  /* ------------------------------------------------------------------------------------- Perfil do idoso */

  async function patientTab() {
    const parts = [];
    for (const p of overview.patients) {
      const d = await get(`/api/v1/family/patients/${p.id}/profile`);
      const edit = h("a", { class: `hc-btn ${d.done ? "hc-ghost " : ""}hc-block`, href: `#/${d.done ? "editar-perfil" : "entrevista"}/${p.id}` },
        icon(d.done ? "edit" : "chat"), d.done ? "Editar perfil" : CLEANING ? "Contar como é a casa" : `Contar quem é ${shortName(p.name)}`);
      parts.push(HC.elderView(d.card, { care_level: p.care_level,
        actions: [edit, d.done ? h("details", {}, h("summary", {}, icon("help"), h("span", {}, "Quem vê este perfil")),
          h("p", { class: "hc-small hc-muted" }, CLEANING ? "A coordenação e a diarista que vai à casa." : "A coordenação e os profissionais com plantão marcado. Eles leem antes de chegar.")) : null].filter(Boolean) }));
    }
    clear(view, ...parts);
  }

  /* --------------------------------------------------------------------------------------------- Equipe */

  async function teamTab() {
    const parts = [h("h1", {}, "Quem cuida")];
    for (const p of overview.patients) {
      const d = await get(`/api/v1/family/patients/${p.id}/team`);
      if (overview.patients.length > 1) parts.push(h("h2", {}, shortName(p.name)));
      if (!d.team.length) { parts.push(h("section", { class: "hc-card hc-quiet" }, meta("people", "A coordenação está montando a equipe."))); continue; }
      parts.push(h("ul", { class: "hc-teamlist" }, d.team.map((t) => h("li", {},
        h("a", { class: "hc-teamcard", href: `#/profissional/${t.id}` },
          avatar(t, "md"),
          h("span", { class: "hc-teamcard-body" },
            h("strong", {}, t.name),
            h("span", { class: "hc-small hc-muted" }, CATEGORY[t.category] || t.category),
            t.here ? h("span", { class: "hc-chip st-in_progress" }, "na casa agora")
              : t.next_at ? meta("calendar", `Próximo: ${dayTime(t.next_at)}`)
              : t.last_at ? meta("clock", `Última vez: ${date(t.last_at)}`) : null,
            t.matches.length ? h("span", { class: "hc-match" }, icon("check"), `Combina: ${t.matches.slice(0, 2).join(", ")}${t.matches.length > 2 ? ` +${t.matches.length - 2}` : ""}`) : null),
          icon("arrow"))))));
      if (!d.patient.profile_done) {
        parts.push(h("a", { class: "hc-nudge", href: `#/entrevista/${p.id}` }, icon("spark"),
          h("span", {}, h("strong", {}, "Veja quem combina mais"), h("small", {}, CLEANING ? "Conte como é a casa" : `Conte quem é ${shortName(p.name)}`)), icon("arrow")));
      }
    }
    clear(view, ...parts);
  }

  /* Tela de perfil do profissional: foto, apresentação e entrevista dele, e, para cada idoso da família,
     o que combina, quando ele vem e quantas vezes já veio. */
  async function caregiverPage(cid) {
    const d = await get(`/api/v1/family/caregivers/${cid}`);
    clear(view, h("a", { class: "hc-linkbtn hc-backlink", href: "#/equipe" }, "← Equipe"),
      HC.proView(d.card, d.with, { many: d.with.length > 1, casa: CLEANING }));
  }

  /* ------------------------------------------------------------------------------------------ Pagamentos */

  async function payTab() {
    const [bill, inv] = await Promise.all([get("/api/v1/family/billing"), get("/api/v1/family/invoices")]);
    const parts = [h("h1", {}, "Pagamentos")];
    for (const b of bill.patients) {
      const mine = inv.invoices.filter((i) => i.patient_id === b.patient_id);
      const open = mine.filter((i) => ["pending", "overdue"].includes(i.status));
      if (bill.patients.length > 1) parts.push(h("h2", {}, shortName(b.patient_name)));
      // Em aberto: o valor grande e o botão de pagar de cada fatura.
      parts.push(open.length
        ? h("section", { class: "hc-card hc-stack" }, h("div", {}, h("div", { class: "hc-small hc-muted" }, "Em aberto"),
            h("strong", { class: "hc-bigmoney hc-mono" }, money(b.open_cents))), ...open.map(invoiceRow))
        : h("section", { class: "hc-card hc-quiet" }, meta("check", "Tudo em dia"),
            b.paid_year_cents ? meta("wallet", `${money(b.paid_year_cents)} pagos este ano`) : null));
      // Este mês: o que já foi usado e ainda não virou fatura.
      const per = b.visit_cents ? `${money(b.visit_cents)} por visita` : b.hourly_cents ? `${money(b.hourly_cents)} por hora` : null;
      parts.push(h("h2", {}, "Este mês"),
        h("section", { class: "hc-card hc-stack" },
          h("div", {}, h("div", { class: "hc-small hc-muted" }, "Próxima fatura, até agora"),
            h("strong", { class: "hc-bigmoney hc-mono" }, money(b.month.amount_cents))),
          h("div", { class: "hc-metas" },
            meta("check", `${b.month.shifts} ${CLEANING ? "visitas" : "plantões"} · ${hours(b.month.minutes)}`),
            per ? meta("timer", per) : meta("alert", "Valor ainda não definido pela coordenação"))),
        h("details", {}, h("summary", {}, icon("help"), h("span", {}, "Como funciona a cobrança")),
          h("p", { class: "hc-small hc-muted" }, CLEANING
            ? "Cobramos só as visitas feitas. Uma vez por período a coordenação fecha a fatura e você recebe o link no WhatsApp e aqui. Paga por Pix, boleto ou cartão, e a baixa é automática."
            : "Cobramos só as horas realizadas, da chegada à saída registradas no app. Uma vez por período a coordenação fecha a fatura e você recebe o link no WhatsApp e aqui. Paga por Pix, boleto ou cartão, e a baixa é automática.")));
      parts.push(payerCard(b));
      const done = mine.filter((i) => !["pending", "overdue"].includes(i.status));
      parts.push(h("h2", {}, "Histórico"),
        done.length ? h("ul", { class: "hc-rows" }, done.map((i) => h("li", {},
          h("button", { class: "hc-rowlink", type: "button", onclick: () => invoiceSheet(i.id) }, icon("doc"),
            h("span", {}, `${money(i.amount_cents)} · ${INVOICE[i.status] || i.status}`, h("small", {}, `${date(i.starts_on)} a ${date(i.ends_on)}`))))))
          : empty("Nenhuma fatura paga ainda."));
    }
    clear(view, ...parts);
  }

  const copyPix = (text) => navigator.clipboard.writeText(text).then(() => toast("Pix copiado. Cole no app do seu banco."), () => toast("Não deu para copiar", "err"));
  function invoiceRow(i) {
    return h("div", { class: "hc-invoice" },
      h("button", { class: "hc-rowlink", type: "button", onclick: () => invoiceSheet(i.id) }, icon("doc"),
        h("span", {}, h("strong", { class: "hc-mono" }, money(i.amount_cents)), " ", chip(i.status, INVOICE[i.status]),
          h("small", {}, `${date(i.starts_on)} a ${date(i.ends_on)} · vence ${date(i.due_date)}`))),
      payButtons(i));
  }
  function payButtons(i) {
    if (!["pending", "overdue"].includes(i.status)) return null;
    if (!i.invoice_url && !i.pix_payload) return h("p", { class: "hc-small hc-muted" }, "Pague pelo Pix que a coordenação enviou no WhatsApp.");
    return h("div", { class: "hc-pair" },
      i.invoice_url ? h("a", { class: "hc-btn", href: i.invoice_url, target: "_blank", rel: "noopener" }, icon("wallet"), "Pagar") : null,
      i.pix_payload ? h("button", { class: "hc-btn hc-ghost", type: "button", onclick: () => copyPix(i.pix_payload) }, icon("copy"), "Copiar Pix") : null);
  }

  async function invoiceSheet(id) {
    const i = await get(`/api/v1/family/invoices/${id}`).catch((e) => toast(e.message, "err"));
    if (!i) return;
    openSheet("Fatura",
      h("h2", {}, money(i.amount_cents)),
      h("div", { class: "hc-chips" }, chip(i.status, INVOICE[i.status]), h("span", { class: "hc-chip hc-chip-mist" }, `${date(i.starts_on)} a ${date(i.ends_on)}`)),
      i.paid_at ? meta("check", `Paga em ${dayTime(i.paid_at)}`) : meta("timer", `Vence ${date(i.due_date)}`),
      i.billing_visit_cents ? meta("home", `${i.items.length} visitas × ${money(i.billing_visit_cents)}`)
        : meta("clock", `${hours(i.minutes)} × ${money(i.hourly_cents)} por hora`),
      h("h3", {}, CLEANING ? "Visitas" : "Plantões"),
      h("ul", { class: "hc-agenda" }, i.items.map((it) => h("li", {},
        h("span", { class: "hc-day" }, dayTime(it.starts_at)),
        h("span", {}, `${it.caregiver || "Equipe"} · ${hours(it.minutes)}`),
        h("span", { class: "hc-when hc-mono" }, money(it.amount_cents))))),
      payButtons(i));
  }

  function payerCard(b) {
    const p = b.payer;
    if (!p) return h("section", { class: "hc-card hc-quiet" }, meta("user", "Responsável pelo pagamento"), h("span", {}, "A coordenação ainda vai definir."));
    const box = h("section", { class: "hc-card hc-stack" },
      h("h3", { class: "hc-meta" }, icon("user"), h("span", {}, "Responsável pelo pagamento")),
      h("div", { class: "hc-metas" }, meta("user", p.name), p.doc ? meta("shield", p.doc) : meta("alert", "Falta CPF ou CNPJ"),
        p.email ? meta("mail", p.email) : meta("mail", "Sem e-mail")));
    if (p.is_me) {
      const edit = h("button", { class: "hc-btn hc-ghost hc-block", type: "button" }, icon("edit"), "Atualizar meus dados");
      edit.addEventListener("click", () => {
        const email = h("input", { type: "email", name: "email", value: p.email || "", autocomplete: "email" });
        const doc = h("input", { name: "cpf_cnpj", inputmode: "numeric", placeholder: p.doc || "000.000.000-00", autocomplete: "off" });
        const save = h("button", { class: "hc-btn hc-block", type: "submit" }, "Salvar");
        const form = h("form", { class: "hc-stack" },
          h("label", { class: "hc-field" }, h("span", {}, "E-mail para fatura e recibo"), email),
          h("label", { class: "hc-field" }, h("span", {}, "CPF ou CNPJ (deixe vazio para manter)"), doc), save);
        form.addEventListener("submit", (e) => {
          e.preventDefault();
          const data = {};
          if (email.value.trim() !== (p.email || "")) data.email = email.value.trim();
          if (doc.value.trim()) data.cpf_cnpj = doc.value.trim();
          if (!Object.keys(data).length) return closeSheet();
          act(save, async () => { await put(`/api/v1/family/patients/${b.patient_id}/payer`, data); closeSheet(); payTab(); }, "Dados salvos");
        });
        openSheet("Seus dados de pagamento", h("h2", {}, "Seus dados"), form);
      });
      box.append(edit);
    } else if (p.ready) {
      box.append(h("p", { class: "hc-small hc-muted" }, `As faturas vão para ${p.name.split(" ")[0]}.`));
    }
    return box;
  }

  /* ------------------------------------------------------------------------------------------ Entrevista */

  /* A Dona Claudia pergunta em bolhas; a família responde tocando nas opções. Cada resposta já fica salva,
     então dá para parar e voltar depois. O "sobre" vem rascunhado com o que a família contou. */
  async function interview(pid, editing) {
    pid = pid || overview.ask_profile || overview.patients[0].id;
    const base = `/api/v1/family/patients/${pid}`;
    const d = await get(`${base}/profile`);
    const qs = d.questions;
    const NAME = shortName(d.name);
    const answered = (q) => q.kind === "photo" ? !!d.photo_url : q.kind === "text" ? !!d.about : d.answers[q.id] != null;
    let i = editing ? 0 : Math.max(0, qs.findIndex((q) => !answered(q)));
    if (!editing && qs.every(answered)) i = qs.length - 1;
    const fill = h("span", { class: "hc-progress-fill" });
    const bar = h("div", { class: "hc-progress", role: "progressbar", "aria-label": "Andamento do perfil", "aria-valuemin": "0", "aria-valuemax": String(qs.length) }, fill);
    const log = h("div", { class: "hc-talk", "aria-live": "polite" });
    const dock = h("div", { class: "hc-talk-dock" });
    const leave = () => { sessionStorage.setItem(LATER, "1"); location.hash = editing ? "#/idoso" : "#/hoje"; };
    clear(view, h("div", { class: "hc-interview" },
      h("div", { class: "hc-interview-top" }, bar,
        h("button", { class: "hc-iconbtn", type: "button", "aria-label": editing ? "Fechar" : "Agora não", onclick: leave }, icon("x"))),
      log, dock));

    const scroll = () => requestAnimationFrame(() => dock.scrollIntoView({ block: "end", behavior: "smooth" }));
    const wait = (ms) => new Promise((r) => setTimeout(r, ms));
    const face = () => h("img", { class: "hc-talk-face", src: "/static/brand/claudia-feliz.svg", alt: "" });
    async function say(text, small) {
      const typing = h("div", { class: "hc-talk-row" }, face(), h("div", { class: "hc-talk-bubble hc-typing", "aria-label": "Digitando" }, h("i"), h("i"), h("i")));
      log.append(typing); scroll();
      await wait(Math.min(1100, 350 + text.length * 12));
      typing.replaceWith(h("div", { class: "hc-talk-row" }, face(), h("div", { class: "hc-talk-bubble" }, text, small ? h("small", {}, small) : null)));
      scroll();
    }
    const reply = (...content) => { log.append(h("div", { class: "hc-talk-row hc-me" }, h("div", { class: "hc-talk-bubble" }, ...content))); scroll(); };
    const progress = (n) => { fill.style.width = `${Math.round((n / qs.length) * 100)}%`; bar.setAttribute("aria-valuenow", String(n)); };
    const skip = (label = "Pular") => h("button", { class: "hc-linkbtn", type: "button", onclick: () => { reply(h("span", { class: "hc-muted" }, label)); next(); } }, label);
    const save = async (payload) => { const r = await put(`${base}/profile`, payload); Object.assign(d, r); return r; };

    function photoDock() {
      const input = h("input", { type: "file", accept: "image/jpeg,image/png,image/webp", class: "hc-sr", "aria-label": "Foto" });
      const pick = h("label", { class: "hc-btn hc-block" }, icon("camera"), h("span", {}, d.photo_url ? "Trocar foto" : "Tirar ou escolher foto"), input);
      input.addEventListener("change", () => {
        if (!input.files.length) return;
        const file = input.files[0];
        const preview = URL.createObjectURL(file);
        act(pick, async () => {
          const fd = new FormData(); fd.append("photo", file);
          const r = await post(`${base}/photo`, fd);
          d.photo_url = r.photo_url;
          reply(h("img", { class: "hc-avatar hc-avatar-lg", src: preview, alt: "Foto enviada" }));
          next();
        });
      });
      return [pick, d.photo_url ? h("button", { class: "hc-btn hc-ghost hc-block", type: "button", onclick: () => { reply(h("img", { class: "hc-avatar hc-avatar-lg", src: d.photo_url, alt: "Foto atual" })); next(); } }, "Manter a foto atual") : null,
        skip("Depois")];
    }

    function shortDock(q) {
      const input = h("input", { maxlength: String(q.max_len), "aria-label": q.title, autocomplete: "off" });
      input.value = d.answers[q.id] || "";
      const send = h("button", { class: "hc-btn hc-block", type: "submit" }, icon("check"), "Pronto");
      const form = h("form", { class: "hc-stack" }, h("label", { class: "hc-field" }, h("span", {}, q.title), input), send);
      form.addEventListener("submit", (e) => {
        e.preventDefault();
        const v = input.value.trim();
        if (!v) { reply(h("span", { class: "hc-muted" }, "Pular")); return next(); }
        act(send, async () => { await save({ answers: { [q.id]: v } }); reply(v); next(); });
      });
      setTimeout(() => input.focus(), 50);
      return [form, skip()];
    }

    function choiceDock(q) {
      const many = q.kind === "many";
      const chosen = new Set(many ? (d.answers[q.id] || []) : []);
      const done = h("button", { class: "hc-btn hc-block", type: "button", disabled: !chosen.size }, icon("check"), "Pronto");
      const buttons = new Map();
      const sync = () => { for (const [v, b] of buttons) b.setAttribute("aria-pressed", String(chosen.has(v))); done.disabled = !chosen.size; };
      const opts = q.options.map((o) => {
        const b = h("button", { class: "hc-option", type: "button", "aria-pressed": String(many ? chosen.has(o.value) : d.answers[q.id] === o.value) },
          o.icon ? icon(o.icon) : null, o.label);
        buttons.set(o.value, b);
        b.addEventListener("click", () => {
          if (!many) return answer([o.value]);
          if (chosen.has(o.value)) chosen.delete(o.value);
          else if (q.only && o.value === q.only) { chosen.clear(); chosen.add(o.value); }  // "Nenhum destes" fica sozinho
          else if (chosen.size >= q.max && !chosen.has(q.only)) return toast(`Escolha até ${q.max}`, "warn");
          else { chosen.delete(q.only); chosen.add(o.value); }
          sync();
        });
        return b;
      });
      const answer = (values) => act(null, async () => {
        for (const b of dock.querySelectorAll("button")) b.disabled = true;
        await save({ answers: { [q.id]: many ? values : values[0] } });
        reply(q.options.filter((o) => values.includes(o.value)).map((o) => o.label).join(", "));
        next();
      }).finally(() => { for (const b of dock.querySelectorAll("button")) b.disabled = false; sync(); });
      done.addEventListener("click", () => answer([...chosen]));
      return [h("div", { class: "hc-options" }, opts), many ? done : null, skip(d.answers[q.id] != null ? "Manter como está" : "Pular")];
    }

    function textDock(q) {
      const text = h("textarea", { rows: "6", maxlength: String(q.max_len), "aria-label": q.title });
      text.value = d.about || d.suggested_about || "";
      const count = h("small", { class: "hc-muted" });
      const recount = () => { count.textContent = `${text.value.length}/${q.max_len}`; };
      text.addEventListener("input", recount); recount();
      const send = h("button", { class: "hc-btn hc-block", type: "button" }, icon("check"), "Salvar");
      send.addEventListener("click", () => act(send, async () => {
        if (!text.value.trim()) throw new Error("escreva uma frase");
        await save({ about: text.value.trim() });
        reply(text.value.trim());
        next();
      }));
      return [h("label", { class: "hc-field" }, h("span", {}, CLEANING ? "Recado para a diarista" : `Sobre ${NAME}`), text), count, send,
        d.about && d.suggested_about && d.about !== d.suggested_about ? h("button", { class: "hc-linkbtn", type: "button", onclick: () => { text.value = d.suggested_about; recount(); } }, "Usar o rascunho novo") : null,
        skip()];
    }

    async function ask() {
      progress(i);
      clear(dock);
      const q = qs[i];
      await say(q.ask, q.hint);
      clear(dock, ...(q.kind === "photo" ? photoDock() : q.kind === "short" ? shortDock(q) : q.kind === "text" ? textDock(q) : choiceDock(q)));
      scroll();
    }
    async function next() {
      i += 1;
      if (i < qs.length) return ask();
      progress(qs.length);
      clear(dock);
      const r = await save({ done: true });
      overview = null;
      await say(CLEANING ? `Pronto, ${FIRST}! A diarista vai ler isto antes de chegar:` : `Pronto, ${FIRST}! Quem cuidar ${fem(d.name) ? "da" : "do"} ${NAME} vai ler isto antes de chegar:`);
      log.append(profileCard(r.card));
      clear(dock, h("a", { class: "hc-btn hc-block", href: "#/equipe" }, icon("people"), "Ver quem combina"),
        h("a", { class: "hc-btn hc-ghost hc-block", href: "#/hoje" }, "Ir para o início"));
      scroll();
    }

    if (editing) await say(`Vamos revisar, ${FIRST}. As respostas já vêm marcadas: é só confirmar ou trocar.`);
    else if (i === 0) await say(CLEANING ? `Oi, ${FIRST}! Eu sou a Dona Claudia. Vou anotar como é a sua casa para a diarista chegar sabendo de tudo. Leva uns 2 minutos.`
      : `Oi, ${FIRST}! Eu sou a Dona Claudia. Quero conhecer ${fem(d.name) ? "a" : "o"} ${NAME} para escolher quem combina e para quem for cuidar chegar sabendo de tudo. Leva uns 2 minutos.`);
    else await say(`Oi de novo, ${FIRST}! Vamos continuar de onde paramos.`);
    await ask();
  }

  render();
  setInterval(() => { if (/^#?\/?(hoje)?$/.test(location.hash.replace(/^#\//, "")) && !sheet.children.length) render(); }, 120000);
})();
