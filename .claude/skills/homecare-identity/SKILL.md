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
- **Padrão I'm AFK (Rodrigo, 19/12/2026)**: botões, onboarding e todo o app seguem o I'm AFK (repo `rodputt/tcdeonde`,
  `tc/static/brand/tcdeonde.css`), com o azul Eça só como marca. Substitui o vidro (liquid glass) e as cores de 18/12.
  Página branca, sem vidro e sem sombra no fluxo. Uma tela, uma pergunta: título grande (`h1`), no máximo uma linha cinza,
  a resposta e **uma cápsula preta** (`.hc-btn.hc-block`) com o próximo passo; a outra escolha é cápsula branca com contorno
  (`.hc-ghost`), o resto é texto sublinhado (`.hc-linkbtn`). Decisão com dois botões: `.hc-decide` (um embaixo do outro).
  Campo: `.hc-field` é a caixa, com o rótulo pequeno dentro. Linha que leva a outra tela: `.hc-rows` > `.hc-rowlink`
  (cinza-claro com seta). Linha que abre aqui: `<details>`. Status: `.hc-chip` com bolinha e palavra.
- **Mais ícones, menos texto (Rodrigo, 19/12/2026)**: só as palavras que importam. Ícones de traço fino por
  `HC.icon(nome)` (lista em `common.js`, 24 x 24, traço 1.6, herdam a cor do texto); `HC.meta(ícone, texto)` faz a linha
  curta com ícone na frente. Links de menu com `data-icon="nome"` ganham o ícone sozinhos. Explicação longa vai para um
  `<details>`. Ícone sem palavra só quando a ação é óbvia, com `aria-label`. Termos, privacidade, suporte, excluir conta e a
  entrada do revisor continuam escritos e à vista (revisão da Apple).
- (Histórico, guia Vs02) **Branco manda, azul fala, pêssego aquece.** Cores só pelos tokens `--hc-*`, nunca hex no template ou no JS.
  - `primary` (Azul Eça #1F4FC8): marca, botões, links. `deep` (#0B2A5B): cabeçalho do painel.
  - Status, sempre com palavra além da cor: `ok` confirmado, `info` em andamento, `warn` atenção, `alert` urgente.
  - `presence` / `presence-soft` / `light` (pêssego): só "tem alguém cuidando na casa agora". `light` nunca é texto.
  - `line` é só borda: nunca texto.
- **Fontes**: Hanken Grotesk em tudo (títulos 500, corpo 400, botões 600), números com `tabular-nums`; mono do sistema só em código Pix. No app, texto de 16 px ou mais.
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
