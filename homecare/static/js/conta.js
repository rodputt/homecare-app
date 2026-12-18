/* Minha conta: excluir a conta (cuidador e família). Exigência das lojas: dá para excluir pelo próprio app. */
"use strict";
(() => {
  const { post, act } = HC;
  const form = document.getElementById("delete-form");
  if (!form) return;
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    if (!window.confirm("Excluir sua conta agora? Não dá para desfazer.")) return;
    act(form.querySelector("button"), async () => {
      const r = await post("/conta/excluir", { confirm: form.elements.confirm.value });
      location.href = r.next;
    });
  });
})();
