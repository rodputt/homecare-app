"use strict";
(() => {
  const { h, post, get, toast, act } = HC;
  const req = document.getElementById("code-request");
  const ver = document.getElementById("code-verify");
  const title = document.getElementById("code-title");
  const lead = document.getElementById("code-lead");
  const first = [title.textContent, lead.textContent];
  let destination = "";
  req.addEventListener("submit", (e) => {
    e.preventDefault();
    destination = req.elements.destination.value.trim();
    act(req.querySelector("button"), async () => {
      const r = await post("/auth/code/request", { destination });
      title.textContent = "Digite o código";
      lead.textContent = r.message;
      req.hidden = true; ver.hidden = false; ver.elements.code.focus();
    });
  });
  ver.addEventListener("submit", (e) => {
    e.preventDefault();
    act(ver.querySelector("button"), async () => {
      await post("/auth/code/verify", { destination, code: ver.elements.code.value.trim() });
      location.href = "/";
    });
  });
  document.getElementById("code-back").addEventListener("click", () => {
    ver.hidden = true; req.hidden = false;
    [title.textContent, lead.textContent] = first;
    req.elements.destination.focus();
  });

  // Só no app: o código das notas da revisão da Apple/Google abre a conta de demonstração.
  const review = document.getElementById("review-form");
  if (review) {
    review.addEventListener("submit", (e) => {
      e.preventDefault();
      act(review.querySelector("button"), async () => {
        const r = await post("/app/revisao", { code: review.elements.code.value });
        location.href = r.next;
      });
    });
  }

  const list = document.getElementById("demo-list");
  if (list) {
    const ROLE = { admin: "Admin", coordinator: "Coordenação", caregiver: "Cuidador(a)", family: "Família" };
    get("/entrar/demo").then((rows) => {
      if (!rows.length) list.append(h("li", { class: "hc-muted" }, "Nenhuma conta de teste. Rode python seed.py."));
      for (const u of rows) {
        const btn = h("button", { class: "hc-rowlink", type: "button" }, h("span", {}, u.name, h("small", {}, ROLE[u.role] || u.role)));
        btn.addEventListener("click", () => act(btn, async () => {
          const r = await post(`/entrar/demo/${u.id}`);
          location.href = r.next;
        }));
        list.append(h("li", {}, btn));
      }
    }).catch((e) => toast(e.message, "err"));
  }
})();
