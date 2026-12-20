/* Eça Família: "tem alguém aí?" respondido em uma linha, com a luz do símbolo; depois o dia em linguagem de casa. */
"use strict";
(() => {
  const { h, clear, get, time, date, dayTime, money, toast, chip, icon, meta, avatar, profileCard } = HC;
  const view = document.getElementById("view");
  const KIND = { chegada: "Chegada", saida: "Saída", tarefa: "Feito", nota: "Recado", ocorrencia: "Atenção" };
  const KIND_ICON = { chegada: "arrow", saida: "logout", tarefa: "check", nota: "note", ocorrencia: "alert" };

  // "Mãe está bem acompanhada hoje": usa a relação do contato (filha -> mãe/pai não dá pra saber; usamos o nome).
  const shortName = (full) => full.replace(/^(Dona|Seu|Sr\.|Sra\.)\s+/i, (m) => m).split(" ").slice(0, 2).join(" ");

  function patientCard(p) {
    const d = p.day, w = p.week;
    const parts = [];
    if (d.here) {
      parts.push(h("h1", { class: "hc-family-title" }, `${shortName(p.name)} está bem acompanhada agora`),
        h("section", { class: "hc-card hc-presence hc-presence-card", role: "status" },
          h("img", { src: "/static/brand/eca-simbolo.svg", alt: "", class: "hc-presence-sym", "aria-hidden": "true" }),
          h("div", {}, h("strong", {}, `${d.here.caregiver_name} está lá`),
            h("div", { class: "hc-small" }, `${time(d.here.check_in_at)}–${time(d.here.ends_at)}`))));
    } else {
      parts.push(h("h1", { class: "hc-family-title" }, shortName(p.name)),
        h("section", { class: "hc-card hc-quiet" },
          meta("home", "Ninguém na casa agora"),
          d.next ? meta("calendar", d.next.caregiver_name ? `${d.next.caregiver_name} · ${dayTime(d.next.starts_at)}–${time(d.next.ends_at)}`
            : `${dayTime(d.next.starts_at)} · escolhendo quem vai`) : null));
    }
    parts.push(h("h2", {}, "Hoje"));
    parts.push(d.events.length ? h("ol", { class: "hc-timeline" }, d.events.map((e) =>
      h("li", { class: `hc-tl-${e.kind}` }, h("span", { class: "hc-tl-time" }, time(e.at)),
        h("span", { class: "hc-meta" }, icon(KIND_ICON[e.kind] || "note"), h("span", {}, h("span", { class: "hc-sr" }, `${KIND[e.kind]}: `), e.text)))))
      : h("p", { class: "hc-muted" }, "Nada registrado ainda."));
    parts.push(h("h2", {}, "Semana"),
      h("div", { class: "hc-tiles" },
        h("div", { class: "hc-tile" }, icon("check"), h("strong", {}, `${w.done}/${w.planned_so_far}`), h("span", {}, "Plantões")),
        h("div", { class: "hc-tile" }, icon("calendar"), h("strong", {}, String(w.planned_week)), h("span", {}, "Previstos")),
        h("div", { class: "hc-tile" }, icon("alert"), h("strong", {}, String(w.incidents || 0)), h("span", {}, "Ocorrências"))),
      w.caregivers.length && !(w.team || []).length ? meta("people", w.caregivers.join(", ")) : null);
    // Quem cuida nesta semana: o rosto de cada um; tocar abre o perfil (foto, apresentação e experiência).
    if ((w.team || []).length) {
      parts.push(h("h2", {}, "Quem cuida"),
        h("ul", { class: "hc-team" }, w.team.map((t) => h("li", {},
          h("button", { type: "button", onclick: () => openProfile(t.id) }, avatar(t, "md"), t.name.split(" ")[0])))));
    }
    return parts;
  }

  // Perfil numa folha por cima da página (fecha no botão, no fundo ou com Esc).
  const sheet = h("div");
  document.body.append(sheet);
  const closeSheet = () => sheet.replaceChildren();
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeSheet(); });
  async function openProfile(id) {
    const c = await get(`/api/v1/caregivers/${id}/profile`).catch((e) => toast(e.message, "err"));
    if (!c) return;
    const close = h("button", { class: "hc-btn hc-ghost hc-sm", type: "button", onclick: closeSheet }, "Fechar");
    sheet.replaceChildren(h("div", { class: "hc-drawer-bg", onclick: closeSheet }),
      h("aside", { class: "hc-drawer hc-stack", role: "dialog", "aria-modal": "true", "aria-label": `Perfil de ${c.name}` },
        h("div", { class: "hc-row hc-between" }, h("span"), close), profileCard(c)));
    close.focus();
  }

  // Faturas: a família paga pela página do Asaas (Pix, boleto ou cartão) ou pelo Pix copia e cola.
  const INVOICE = { pending: "a pagar", overdue: "vencida", paid: "paga", refunded: "estornada" };
  function invoicesCard(list) {
    if (!list.length) return null;
    const copy = (text) => navigator.clipboard.writeText(text).then(() => toast("Pix copiado"), () => toast("Não deu para copiar", "err"));
    return h("section", { class: "hc-stack" }, h("h2", {}, "Faturas"),
      h("ul", { class: "hc-invoices" }, list.map((i) => {
        const open = ["pending", "overdue"].includes(i.status);
        return h("li", {},
          h("div", { class: "hc-row hc-between" },
            h("div", {}, h("strong", { class: "hc-mono" }, money(i.amount_cents)),
              h("div", { class: "hc-small hc-muted" }, `${date(i.starts_on)} a ${date(i.ends_on)} · ${Math.floor(i.minutes / 60)}h${String(i.minutes % 60).padStart(2, "0")}`)),
            chip(i.status === "pending" ? "pending" : i.status, INVOICE[i.status] || i.status)),
          open ? meta("timer", `vence ${date(i.due_date)}`) : i.paid_at ? meta("check", `paga ${dayTime(i.paid_at)}`) : null,
          open ? h("div", { class: "hc-pair" },
            i.pix_payload ? h("button", { class: "hc-btn hc-ghost", type: "button", onclick: () => copy(i.pix_payload) }, icon("copy"), "Pix") : null,
            i.invoice_url ? h("a", { class: "hc-btn", href: i.invoice_url, target: "_blank", rel: "noopener" }, icon("wallet"), "Pagar") : null,
            !i.invoice_url && !i.pix_payload ? h("span", { class: "hc-small hc-muted" }, "Pague pelo Pix que a coordenação enviou.") : null) : null);
      })));
  }

  async function render() {
    try {
      const [d, inv] = await Promise.all([get("/api/v1/family/overview"), get("/api/v1/family/invoices").catch(() => ({ invoices: [] }))]);
      clear(view, ...d.patients.flatMap(patientCard), invoicesCard(inv.invoices));
    } catch (e) {
      clear(view, h("div", { class: "hc-msg hc-err", role: "alert" }, e.message));
    }
  }
  render();
  setInterval(render, 120000);
})();
