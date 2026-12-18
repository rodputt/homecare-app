/* Eça Família: "tem alguém aí?" respondido em uma linha, com a luz do símbolo; depois o dia em linguagem de casa. */
"use strict";
(() => {
  const { h, clear, get, time, date, dayTime } = HC;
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

  async function render() {
    try {
      const d = await get("/api/v1/family/overview");
      clear(view, ...d.patients.flatMap(patientCard));
    } catch (e) {
      clear(view, h("div", { class: "hc-msg hc-err", role: "alert" }, e.message));
    }
  }
  render();
  setInterval(render, 120000);
})();
