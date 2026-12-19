/* Eça Família: "tem alguém aí?" respondido em uma linha, com a luz do símbolo; depois o dia em linguagem de casa. */
"use strict";
(() => {
  const { h, clear, get, time, date, dayTime, money, toast, chip } = HC;
  const view = document.getElementById("view");
  const KIND = { chegada: "Chegada", saida: "Saída", tarefa: "Feito", nota: "Recado", ocorrencia: "Atenção" };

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
            h("div", { class: "hc-mono hc-small" }, `desde ${time(d.here.check_in_at)} · até ${time(d.here.ends_at)}`))));
    } else {
      parts.push(h("h1", { class: "hc-family-title" }, shortName(p.name)),
        h("section", { class: "hc-card" },
          h("strong", {}, "Ninguém da Eça na casa agora."),
          d.next ? h("div", { class: "hc-small hc-muted" },
            d.next.caregiver_name ? `Próxima visita: ${d.next.caregiver_name}, ${dayTime(d.next.starts_at)} às ${time(d.next.ends_at)}.`
              : `Próxima visita: ${dayTime(d.next.starts_at)}. A coordenação está escolhendo quem vai.`) : null));
    }
    parts.push(h("h2", {}, "Hoje"));
    parts.push(d.events.length ? h("ol", { class: "hc-timeline" }, d.events.map((e) =>
      h("li", { class: `hc-tl-${e.kind}` }, h("span", { class: "hc-mono hc-tl-time" }, time(e.at)),
        h("span", {}, h("span", { class: "hc-sr" }, `${KIND[e.kind]}: `), e.text))))
      : h("p", { class: "hc-muted" }, "Ainda nada registrado hoje."));
    parts.push(h("p", { class: "hc-small hc-muted hc-center" }, "O resumo completo do dia chega pelo WhatsApp, com a Dona Claudia."));
    parts.push(h("section", { class: "hc-card hc-report" },
      h("div", { class: "hc-eyebrow" }, `Semana · ${date(w.from)} a ${date(w.to)}`),
      h("h2", {}, `Semana de ${shortName(p.name)}`),
      h("dl", { class: "hc-dl" },
        h("dt", {}, "Plantões realizados"), h("dd", { class: "hc-mono" }, `${w.done} de ${w.planned_so_far}`),
        h("dt", {}, "Previstos na semana"), h("dd", { class: "hc-mono" }, String(w.planned_week)),
        h("dt", {}, "Ocorrências"), h("dd", {}, w.incidents ? String(w.incidents) : "nenhuma"),
        h("dt", {}, "Quem cuidou"), h("dd", {}, w.caregivers.join(", ") || "—"))));
    return parts;
  }

  // Faturas: a família paga pela página do Asaas (Pix, boleto ou cartão) ou pelo Pix copia e cola.
  const INVOICE = { pending: "a pagar", overdue: "vencida", paid: "paga", refunded: "estornada" };
  function invoicesCard(list) {
    if (!list.length) return null;
    const copy = (text) => navigator.clipboard.writeText(text).then(() => toast("Pix copiado"), () => toast("Não deu para copiar", "err"));
    return h("section", { class: "hc-card hc-stack" }, h("div", { class: "hc-eyebrow" }, "Faturas"),
      h("ul", { class: "hc-invoices" }, list.map((i) => {
        const open = ["pending", "overdue"].includes(i.status);
        return h("li", {},
          h("div", { class: "hc-row hc-between" },
            h("div", {}, h("strong", { class: "hc-mono" }, money(i.amount_cents)),
              h("div", { class: "hc-small hc-muted" }, `${i.patient_name} · ${date(i.starts_on)} a ${date(i.ends_on)} · ${Math.floor(i.minutes / 60)}h${String(i.minutes % 60).padStart(2, "0")}`)),
            chip(i.status === "pending" ? "pending" : i.status, INVOICE[i.status] || i.status)),
          open ? h("div", { class: "hc-small" }, `Vence em ${date(i.due_date)}`) : i.paid_at ? h("div", { class: "hc-small hc-muted" }, `Paga em ${dayTime(i.paid_at)}`) : null,
          open ? h("div", { class: "hc-row" },
            i.invoice_url ? h("a", { class: "hc-btn hc-sm", href: i.invoice_url, target: "_blank", rel: "noopener" }, "Pagar") : null,
            i.pix_payload ? h("button", { class: "hc-btn hc-ghost hc-sm", type: "button", onclick: () => copy(i.pix_payload) }, "Copiar Pix") : null,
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
