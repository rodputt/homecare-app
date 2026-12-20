/* Landing de somoseca.com: barra que ganha linha ao rolar, Hoje x Com a Eça, abas dos apps,
   peças que aparecem ao entrar na tela e números que contam. Sem dependências. */
(() => {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;

  const nav = $(".lp-nav");
  const onScroll = () => nav && nav.classList.toggle("is-stuck", scrollY > 8);
  addEventListener("scroll", onScroll, { passive: true });
  onScroll();

  // Hoje x Com a Eça: troca sozinha a cada 4 s até a pessoa tocar.
  const pains = $(".lp-pains");
  const switches = $$(".lp-switch-btn");
  let auto = null;
  const setMode = (mode) => {
    pains.dataset.mode = mode;
    for (const b of switches) b.setAttribute("aria-pressed", String(b.dataset.mode === mode));
  };
  for (const b of switches) b.addEventListener("click", () => { clearInterval(auto); auto = null; setMode(b.dataset.mode); });

  // Abas dos apps (padrão de abas do WAI-ARIA, com setas).
  const tabs = $$(".lp-tabs [role=tab]");
  const select = (tab, focus) => {
    for (const t of tabs) {
      const on = t === tab;
      t.setAttribute("aria-selected", String(on));
      t.tabIndex = on ? 0 : -1;
      document.getElementById(t.getAttribute("aria-controls")).hidden = !on;
    }
    if (focus) tab.focus();
  };
  tabs.forEach((t, i) => {
    t.addEventListener("click", () => select(t));
    t.addEventListener("keydown", (e) => {
      const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
      if (step) { e.preventDefault(); select(tabs[(i + step + tabs.length) % tabs.length], true); }
    });
  });

  // Números que contam até o valor.
  const fmt = (n, dec) => n.toLocaleString("pt-BR", { minimumFractionDigits: dec, maximumFractionDigits: dec });
  const count = (dd) => {
    const end = parseFloat(dd.dataset.count), dec = +(dd.dataset.dec || 0);
    const pre = dd.dataset.prefix || "", suf = dd.dataset.suffix || "";
    const t0 = performance.now(), dur = 1400;
    const tick = (t) => {
      const k = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - k, 3);
      dd.textContent = pre + fmt(end * e, dec) + suf;
      if (k < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  };

  // Peças que entram ao aparecer.
  for (const el of $$(".lp-sec .lp-head, .lp-panel-copy, .lp-laptop, .lp-line, .lp-money, .lp-story > div, .lp-numbers")) el.classList.add("lp-reveal");
  const seen = (el) => {
    el.classList.add("is-in");
    if (el.classList.contains("lp-numbers") && !calm) $$("dd[data-count]", el).forEach(count);
    if (el === pains && !calm && !auto) {
      auto = setInterval(() => setMode(pains.dataset.mode === "sem" ? "com" : "sem"), 4000);
    }
  };
  const targets = [...$$(".lp-reveal"), $(".lp-flow"), $(".lp-wa-chat"), pains].filter(Boolean);
  if (!("IntersectionObserver" in window) || calm) { targets.forEach((el) => el.classList.add("is-in")); return; }
  const io = new IntersectionObserver((entries) => {
    for (const en of entries) if (en.isIntersecting) { seen(en.target); io.unobserve(en.target); }
  }, { threshold: 0.25 });
  targets.forEach((el) => io.observe(el));
})();
