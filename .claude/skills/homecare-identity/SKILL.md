---
name: homecare-identity
description: Regras visuais do app Home Care. Use em qualquer página, template, CSS, JS de interface, e-mail ou imagem deste repositório.
---

# Identidade visual da Eça

Marca aprovada em 18/12/2026 (guia `Eca-Identidade-Visual-Vs02.pdf`, direção Porta). Valores em
`homecare/static/brand/tokens.json` e no `:root` de `homecare/static/brand/hc.css`. Logos em `static/brand/eca-*.svg`,
a Dona Claudia (assistente do WhatsApp) em `static/brand/claudia-*.svg`.

- **Uma folha de estilo**: `homecare/static/brand/hc.css`. Toda página estende `templates/base.html`, que a carrega.
  Componente novo entra nela, nunca numa página só. Sem `style=` inline (a CSP bloqueia).
- **Branco manda, azul fala, pêssego aquece.** Cores só pelos tokens `--hc-*`, nunca hex no template ou no JS.
  - `primary` (Azul Eça #1F4FC8): marca, botões, links. `deep` (#0B2A5B): cabeçalho do painel.
  - Status, sempre com palavra além da cor: `ok` confirmado, `info` em andamento, `warn` atenção, `alert` urgente.
  - `presence` / `presence-soft` / `light` (pêssego): só "tem alguém cuidando na casa agora". `light` nunca é texto.
  - `line` é só borda: nunca texto.
- **Fontes**: Onest (títulos 500, corpo 400) e Geist Mono só para números, horários e códigos. No app, texto de 16 px ou mais.
- **Voz da Dona Claudia**: vó organizada, frases curtas, sempre pelo nome, uma ação por mensagem, no máximo 1 emoji,
  diz que é assistente, nunca dá diagnóstico.
- **Tom**: português simples, frases curtas, tratando por "você". Cuidadores leem no celular, em pé: botões grandes
  (44 px), uma ação principal por cartão.
- **Acessibilidade**: `<button>` e `<a href>` de verdade, rótulo em todo campo, foco visível, 375 px sem rolagem lateral.
- **Segurança**: texto vindo da API entra com `textContent` (helper `HC.h`), nunca `innerHTML`.
- Antes de entregar: `python scripts/check_identity.py --tokens homecare/static/brand/tokens.json` e `pytest tests/test_web.py`.
- **Eça Cleaner (limpeza, 19/12/2026)**: mesma identidade, amarelo no lugar do azul. O tema entra sozinho
  (`body.hc-line-cleaning`, posto pelo `common.js` quando `#view[data-line="cleaning"]`). Amarelo `--hc-cleaning`
  só como preenchimento com texto preto (selo "Cleaner", barra de presença, bolinhas); em texto e links,
  `--hc-cleaning-ink`. Símbolo e logo com a luz amarela: `eca-*-cleaner.svg`. O bot continua sendo a Dona Claudia.
  Telas escritas para o cuidado viram "visita" e "cliente" na limpeza (`HC.speak` no JS, `lines.speak` no Python).
