"use strict";
(() => {
  const { h, get, post, act, clear } = HC;
  const token = document.getElementById("invite").dataset.token;
  const box = document.getElementById("invite-body");
  const ROLE = { admin: "administração", coordinator: "coordenação", caregiver: "equipe de cuidado" };
  get(`/auth/invite/${encodeURIComponent(token)}`).then((inv) => {
    const check = h("input", { type: "checkbox", id: "terms" });
    const btn = h("button", { class: "hc-btn hc-block", type: "button" }, "Aceitar e entrar");
    btn.addEventListener("click", () => act(btn, async () => {
      if (!check.checked) throw new Error("marque que leu e aceita os termos");
      await post(`/auth/invite/${encodeURIComponent(token)}/accept`, { accept_terms: true });
      location.href = "/";
    }));
    clear(box,
      h("p", {}, `Olá, ${inv.name}! A ${inv.agency} convidou você para a ${ROLE[inv.role] || "equipe"}.`),
      h("p", { class: "hc-muted" }, inv.role === "caregiver"
        ? "Ao aceitar, você concorda com o contrato de trabalho intermitente e com o termo de privacidade (LGPD): usamos " +
          "seus dados de contato para escala e pagamento, e a localização só no check-in e no check-out. " +
          `Versão do termo: ${inv.terms_version}.`
        : "Ao aceitar, você concorda com o termo de uso e de privacidade (LGPD) do sistema, incluindo o sigilo sobre os " +
          `dados de saúde dos pacientes. Versão do termo: ${inv.terms_version}.`),
      h("label", { class: "hc-check", for: "terms" }, check, "Li e aceito o contrato e o termo de privacidade"),
      btn);
  }).catch((e) => clear(box, h("p", { class: "hc-msg hc-err" }, e.message)));
})();
