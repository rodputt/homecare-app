/* Ponte com o app nativo (pastas ios/ e android/). Carregado só quando o User-Agent traz EcaApp-iOS ou
   EcaApp-Android. O app escuta em window.webkit.messageHandlers.eca (iPhone) ou window.EcaAndroid (Android):
   - {action: "page", path, section}: onde a pessoa está, para a barra de abas nativa acompanhar;
   - {action: "plantao"}: um check-in ou check-out acabou de acontecer; o app confere em /api/v1/my/today
     se há plantão em andamento e liga ou desliga a localização em segundo plano.
   O app chama window.ecaSection("agenda") para trocar de seção sem recarregar a página. */
"use strict";
(() => {
  const ios = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.eca;
  const android = window.EcaAndroid;  // android/: MainActivity.Bridge recebe o JSON em texto
  const tell = (msg) => {
    try {
      if (ios) ios.postMessage(msg);
      else if (android) android.postMessage(JSON.stringify(msg));
    } catch (_) { /* fora do app */ }
  };
  const section = () => location.hash.replace(/^#\/?/, "").split("/")[0] || "";

  const report = () => tell({ action: "page", path: location.pathname, section: section() });
  window.addEventListener("hashchange", report);
  report();

  window.ecaSection = (name) => {
    if (section() === name) { window.scrollTo({ top: 0, behavior: "smooth" }); return; }
    location.hash = `#/${name}`;
  };

  // Check-in, check-out e desligar a localização mudam o que o app faz em segundo plano.
  const SHIFT_CHANGE = /\/api\/v1\/shifts\/\d+\/check-(in|out)$/;
  const fetch0 = window.fetch.bind(window);
  window.fetch = async (input, init) => {
    const res = await fetch0(input, init);
    try {
      const url = typeof input === "string" ? input : input.url;
      const method = ((init && init.method) || (typeof input === "object" && input.method) || "GET").toUpperCase();
      const path = new URL(url, location.href).pathname;
      if (res.ok && ((method === "POST" && SHIFT_CHANGE.test(path)) || (method === "DELETE" && path === "/api/v1/my/location"))) {
        tell({ action: "plantao" });
      }
    } catch (_) { /* nada */ }
    return res;
  };
})();
