/* App do cuidador (celular): hoje, convocações, agenda e extrato. Tudo também funciona pelo WhatsApp. */
"use strict";
(() => {
  const { h, clear, get, post, del, act, toast, chip, field, time, dayTime, range, money, date, STATUS, CATEGORY, icon, meta } = HC;
  const view = document.getElementById("view");
  const btn = (label, onclick, cls = "", ic = null) => h("button", { class: `hc-btn ${cls}`, type: "button", onclick }, ic ? icon(ic) : null, label);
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


  /* Localização ao vivo (opcional): com o app aberto, manda a posição no máximo a cada 5 minutos
     ou quando a pessoa anda mais de 300 m. Desligar apaga a posição no servidor. */
  let watchId = null, lastSent = null;
  function farEnough(a, b) {
    if (!b) return true;
    const dy = (a.lat - b.lat) * 111000, dx = (a.lng - b.lng) * 111000 * Math.cos(a.lat * Math.PI / 180);
    return Math.hypot(dx, dy) > 300 || Date.now() - b.at > 5 * 60 * 1000;
  }
  function startWatch() {
    if (watchId !== null || !navigator.geolocation) return;
    watchId = navigator.geolocation.watchPosition((p) => {
      const here = { lat: p.coords.latitude, lng: p.coords.longitude, at: Date.now() };
      if (!farEnough(here, lastSent)) return;
      lastSent = here;
      post("/api/v1/my/location", { lat: here.lat, lng: here.lng, accuracy: Math.round(p.coords.accuracy || 0) }).catch(() => {});
    }, () => {}, { enableHighAccuracy: false, maximumAge: 60000, timeout: 20000 });
  }
  function stopWatch() {
    if (watchId !== null) navigator.geolocation.clearWatch(watchId);
    watchId = null; lastSent = null;
  }
  get("/api/v1/my/location").then((d) => { if (d.share_location) startWatch(); }).catch(() => {});

  async function locationCard() {
    const d = await get("/api/v1/my/location");
    const box = h("section", { class: "hc-card hc-stack" });
    // Uma linha: ícone, "Localização", o estado e o botão. O porquê fica numa linha cinza curta.
    const draw = (st) => clear(box,
      h("div", { class: "hc-setting" },
        h("span", { class: "hc-setting-ic" }, icon("location")),
        h("div", {}, h("strong", {}, "Localização"),
          st.share_location ? h("p", { class: "hc-live" }, st.fresh ? "Ligada" : "Buscando sinal") : h("p", { class: "hc-small hc-muted" }, "Só com o app aberto")),
        st.share_location
          ? btn("Desligar", (e) => act(e.target, async () => { stopWatch(); draw(await del("/api/v1/my/location")); }, "Localização desligada"), "hc-ghost hc-sm")
          : btn("Ligar", (e) => act(e.target, async () => {
              const pos = await where();
              if (pos.lat == null) throw new Error("O celular não liberou a localização. Permita nas configurações.");
              const r = await post("/api/v1/my/location", pos);
              lastSent = { ...pos, at: Date.now() }; startWatch(); draw(r);
            }, "Localização ligada"), "hc-sm")),
      );
    draw(d);
    return box;
  }

  async function today(allOffers) {
    const d = await get("/api/v1/my/today");
    const parts = [h("h1", {}, `${hello()}, ${FIRST}`)];

    const s = d.current;
    if (s) parts.push(currentShift(s));
    else parts.push(h("section", { class: "hc-card hc-quiet" }, meta("clock", "Nenhum plantão agora")));
    if (d.offers.length) parts.push(h("h2", { class: "hc-sechead" }, "Convites", h("span", { class: "hc-count" }, String(d.offers.length))));
    for (const o of allOffers ? d.offers : d.offers.slice(0, 2)) {
      parts.push(h("section", { class: "hc-card hc-offer" },
        h("h2", {}, o.patient_name),
        h("div", { class: "hc-metas" },
          meta("clock", range(o.starts_at, o.ends_at)),
          // A função só aparece quando pede enfermagem: "Cuidador(a)" para quem já é cuidador é redundante.
          ["tecnico_enfermagem", "enfermeiro"].includes(o.required_category) ? meta("user", CATEGORY[o.required_category]) : null,
          meta("timer", `até ${dayTime(o.expires_at)}`)),
        h("div", { class: "hc-pair" },
          btn("Recusar", (e) => act(e.target, () => post(`/api/v1/shifts/${o.id}/response`, { accepted: false }).then(render), "Recusa registrada"), "hc-ghost", "x"),
          btn("Aceitar", (e) => act(e.target, () => post(`/api/v1/shifts/${o.id}/response`, { accepted: true }).then(render), "Plantão confirmado"), "", "check"))));
    }

    if (!allOffers && d.offers.length > 2) parts.push(h("a", { class: "hc-btn hc-ghost hc-block", href: "#/convites" }, `+${d.offers.length - 2} ${d.offers.length === 3 ? "convite" : "convites"}`));

    const next = d.upcoming.filter((u) => !s || u.id !== s.id);
    parts.push(h("h2", {}, "Próximos plantões"),
      next.length ? h("ul", { class: "hc-agenda" }, next.map((u) =>
        h("li", {}, h("span", { class: "hc-day" }, HC.day(u.starts_at)),
          h("span", {}, u.patient_name, u.status !== "confirmed" ? h("span", {}, " ", chip(u.status)) : ""),
          h("span", { class: "hc-when" }, `${time(u.starts_at)}–${time(u.ends_at)}`)))) :
        empty("Nada nos próximos 7 dias."));
    clear(view, ...parts);
  }

  function currentShift(s) {
    const here = s.status === "in_progress";
    const box = h("section", { class: `hc-card hc-stack ${here ? "hc-presence" : ""}` },
      here ? h("div", { class: "hc-presence-card" }, h("img", { src: "/static/brand/eca-simbolo.svg", alt: "", class: "hc-presence-sym", "aria-hidden": "true" }),
        h("strong", {}, "Você está na casa")) : null,
      h("h2", {}, s.patient_name),
      h("div", { class: "hc-metas" },
        meta("clock", `${time(s.starts_at)}–${time(s.ends_at)}`, s.check_in_at ? ` · entrada ${time(s.check_in_at)}` : ""),
        s.patient_address && !here ? meta("pin", s.patient_address) : null));
    if (s.status === "confirmed") {
      box.append(btn("Fazer check-in", (e) => act(e.target, async () => {
        const r = await post(`/api/v1/shifts/${s.id}/check-in`, await where());
        if (r.distance_m != null && r.distance_m > 300) toast(`Check-in feito, mas o celular está a ${(r.distance_m / 1000).toFixed(1).replace(".", ",")} km da casa. Avise a coordenação se for um engano.`, "err");
        render();
      }, "Check-in registrado"), "hc-block", "pin"));
      return box;
    }
    // em andamento: tarefas, nota, ocorrência e check-out
    const tasks = s.tasks || [];
    if (tasks.length) {
      box.append(h("h3", { class: "hc-meta" }, icon("list"), h("span", {}, "Rotina")), ...tasks.map((t) => {
        const cb = h("input", { type: "checkbox", id: `t${t.id}`, checked: !!t.done_at, disabled: !!t.done_at });
        cb.addEventListener("change", () => act(cb, () => post(`/api/v1/shifts/${s.id}/tasks/${t.id}/done`).then(() => { cb.disabled = true; }), "Tarefa feita"));
        return h("label", { class: "hc-task", for: `t${t.id}` }, cb,
          h("span", {}, t.title, t.suggested_time ? h("span", { class: "hc-muted" }, ` · ${t.suggested_time}`) : "", t.required ? "" : h("span", { class: "hc-muted" }, " (opcional)")));
      }));
    }
    const note = h("textarea", { name: "body", placeholder: "Como foi? Alimentação, humor, remédios…", "aria-label": "Nota", rows: "3" });
    // Sem HEIC na lista, o iPhone converte a foto para JPEG antes de enviar.
    const photo = h("input", { type: "file", name: "photo", accept: "image/jpeg,image/png,image/webp", capture: "environment", "aria-label": "Foto", class: "hc-sr" });
    const photoBtn = h("label", { class: "hc-btn hc-ghost" }, icon("camera"), h("span", {}, "Foto"), photo);
    photo.addEventListener("change", () => { photoBtn.querySelector("span").textContent = photo.files.length ? "1 foto" : "Foto"; });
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
      note.value = ""; photo.value = ""; photoBtn.querySelector("span").textContent = "Foto";
    }, "Nota registrada"), "", "check");
    const sev = h("select", { "aria-label": "Gravidade" }, h("option", { value: "low" }, "Baixa"), h("option", { value: "medium", selected: true }, "Média"), h("option", { value: "high" }, "Alta (urgente)"));
    const desc = h("textarea", { placeholder: "O que aconteceu?", "aria-label": "Descrição da ocorrência" });
    const sendInc = btn("Avisar a coordenação", (e) => act(e.target, async () => {
      if (!desc.value.trim()) throw new Error("descreva a ocorrência");
      await post(`/api/v1/shifts/${s.id}/incidents`, { severity: sev.value, description: desc.value.trim() });
      desc.value = "";
      if (sev.value === "high") toast("Em emergência médica, ligue 192 (SAMU).", "warn");
    }, "Coordenação avisada"), "hc-danger hc-block", "alert");
    box.append(
      h("h3", { class: "hc-meta" }, icon("note"), h("span", {}, "Nota")), note, h("div", { class: "hc-pair" }, photoBtn, sendNote),
      h("details", {}, h("summary", {}, icon("alert"), h("span", {}, "Ocorrência")), h("div", { class: "hc-stack" }, field("Gravidade", sev), desc, sendInc)),
      btn("Fazer check-out", (e) => {
        const left = tasks.filter((t) => t.required && !t.done_at).length;
        if (left && !window.confirm(`${left} tarefa(s) obrigatória(s) sem marcar. Fazer check-out mesmo assim?`)) return;
        act(e.target, async () => { await post(`/api/v1/shifts/${s.id}/check-out`, await where()); finished(s); });
      }, "hc-block", "logout"));
    return box;
  }

  // Fim do plantão: a Dona Claudia agradece (momento humano do guia da marca).
  function finished(s) {
    clear(view, h("section", { class: "hc-done hc-stack" },
      h("div", { class: "hc-arch" }, h("img", { src: "/static/brand/claudia-contente.svg", alt: "Dona Claudia, contente" })),
      h("h1", {}, "Plantão concluído"),
      h("p", { class: "hc-muted" }, `Obrigada, ${FIRST}. A família recebe o resumo no WhatsApp.`),
      meta("clock", `${time(s.starts_at)}–${time(s.ends_at)}`),
      btn("Voltar para hoje", () => { location.hash = "#/hoje"; render(); }, "hc-ghost hc-block")));
  }

  // Agenda como a do Google Agenda: a semana numa faixa de cima (bolinha nos dias com plantão) e, embaixo,
  // cada dia com plantão: a data grande à esquerda e um bloco colorido por plantão. Dia sem plantão não aparece.
  async function agenda() {
    const from = HC.localDate(new Date());
    const to = HC.localDate(new Date(Date.now() + 6 * 86400000));
    const d = await get(`/api/v1/schedule?from=${from}&to=${to}`);
    const all = Object.values(d.days).flat();
    const hours = Math.round(all.reduce((a, s) => a + (new Date(s.ends_at) - new Date(s.starts_at)), 0) / 36e5);
    const days = [...Array(7)].map((_, i) => HC.localDate(new Date(Date.now() + i * 86400000)));
    const at = (day, opts) => new Intl.DateTimeFormat("pt-BR", { ...opts, timeZone: "UTC" }).format(new Date(day + "T12:00:00Z")).replace(".", "");
    const strip = h("ol", { class: "hc-weekstrip" }, days.map((day, i) => {
      const n = (d.days[day] || []).length;
      return h("li", {}, h("a", { href: `#dia-${day}`, class: i === 0 ? "is-today" : "", "aria-label": `${at(day, { weekday: "long", day: "numeric" })}: ${n ? n + (n === 1 ? " plantão" : " plantões") : "folga"}`,
        onclick: (e) => { e.preventDefault(); document.getElementById(`dia-${day}`)?.scrollIntoView({ behavior: "smooth", block: "start" }); } },
        h("span", { class: "hc-ws-wd" }, at(day, { weekday: "short" }).slice(0, 3)),
        h("span", { class: "hc-ws-n" }, at(day, { day: "numeric" })),
        h("span", { class: n ? "hc-ws-dot" : "hc-ws-dot is-empty" })));
    }));
    const block = (s) => {
      const offer = s.status === "offered";
      return h("a", { class: `hc-event${offer ? " is-offer" : ""}${s.status === "in_progress" ? " is-now" : ""}`, href: offer ? "#/convites" : "#/hoje" },
        h("strong", {}, s.patient_name),
        h("span", { class: "hc-event-time" }, icon(offer ? "timer" : "clock"), `${time(s.starts_at)}–${time(s.ends_at)}`, offer ? " · convite" : ""));
    };
    const busy = days.filter((day) => (d.days[day] || []).length);
    clear(view, h("h1", {}, "Sua semana"),
      h("div", { class: "hc-metas hc-metas-row" }, meta("calendar", `${all.length} ${all.length === 1 ? "plantão" : "plantões"}`), meta("clock", `${hours} h`)),
      strip,
      busy.length ? h("ol", { class: "hc-schedule" }, busy.map((day) =>
        h("li", { id: `dia-${day}`, class: day === days[0] ? "is-today" : "" },
          h("div", { class: "hc-sched-date" }, h("span", {}, at(day, { weekday: "short" }).slice(0, 3)), h("strong", {}, at(day, { day: "numeric" }))),
          h("div", { class: "hc-sched-events" }, d.days[day].map(block))))) :
        h("section", { class: "hc-card hc-quiet" }, meta("calendar", "Semana livre")));
  }

  async function profile() {
    const v = view.dataset;
    const loc = await locationCard();
    const row = (ic, label, href, small) => h("li", {}, h("a", { class: "hc-rowlink", href }, icon(ic), h("span", {}, label, small ? h("small", {}, small) : null)));
    clear(view, h("h1", {}, v.name),
      h("div", { class: "hc-metas" }, v.phone ? meta("phone", v.phone) : null, v.email ? meta("mail", v.email) : null),
      loc,
      h("ul", { class: "hc-rows" },
        row("user", "Minha conta", "/conta", "Dados e excluir conta"),
        row("help", "Suporte", "/suporte"),
        row("shield", "Privacidade", "/privacidade"),
        row("doc", "Termos de uso", "/termos")),
      h("form", { method: "post", action: "/logout" }, h("button", { class: "hc-btn hc-ghost hc-block", type: "submit" }, icon("logout"), "Sair")));
  }

  async function statement() {
    const d = await get("/api/v1/my/statement");
    const total = (k) => money(d.totals[k] || 0);
    clear(view, h("h1", {}, "Ganhos"),
      h("div", { class: "hc-tiles hc-tiles-money" },
        h("div", { class: "hc-tile" }, icon("timer"), h("strong", {}, total("pending")), h("span", {}, "A aprovar")),
        h("div", { class: "hc-tile" }, icon("check"), h("strong", {}, total("approved")), h("span", {}, "A receber")),
        h("div", { class: "hc-tile" }, icon("wallet"), h("strong", {}, total("paid")), h("span", {}, "Pago, 90 dias"))),
      h("details", {}, h("summary", {}, icon("help"), h("span", {}, "Como calculamos")),
        h("p", { class: "hc-small hc-muted" }, "Valores brutos com férias, 1/3, 13º e DSR do contrato intermitente. O valor pago é o líquido da folha.")),
      h("h2", {}, "Pagamentos"),
      d.payouts.length ? h("ul", { class: "hc-agenda" }, d.payouts.map((p) => h("li", {},
        h("span", { class: "hc-day" }, `${date(p.starts_on)} a ${date(p.ends_on)}`),
        h("span", {}, h("strong", {}, money(p.net_cents)), " ", chip(p.status)),
        p.receipt_url ? h("a", { class: "hc-iconbtn", href: p.receipt_url, target: "_blank", rel: "noopener", "aria-label": "Comprovante" }, icon("doc")) : h("span")))) : empty("Nenhum pagamento ainda."),
      h("h2", {}, "Plantões"),
      d.items.length ? h("ul", { class: "hc-agenda" }, d.items.map((i) => h("li", {},
        h("span", { class: "hc-day" }, `${range(i.starts_at, i.ends_at)} · ${(i.minutes / 60).toFixed(1).replace(".", ",")} h`),
        h("span", {}, i.patient_name || "Plantão", " ", chip(i.status)),
        h("span", { class: "hc-when" }, money(i.total_cents)),
        ["pending", "approved"].includes(i.status) && !i.payout_id ? h("button", { class: "hc-iconbtn", type: "button", "aria-label": "Contestar", title: "Contestar", onclick: (e) => {
          const reason = window.prompt("O que está errado neste plantão? (horas, valor…)");
          if (!reason) return;
          act(e.target, () => post("/api/v1/disputes", { pay_item_id: i.id, reason }).then(statement), "Contestação enviada à coordenação");
        } }, icon("alert")) : null))) : empty("Nenhum plantão realizado nos últimos 90 dias."));
  }

  render();
})();
