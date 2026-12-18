---
name: homecare-identity
description: Regras visuais do app Home Care. Use em qualquer página, template, CSS, JS de interface, e-mail ou imagem deste repositório.
---

# Identidade visual do Home Care (RASCUNHO)

Ainda não existe marca oficial: esta é uma identidade provisória proposta em 18/12/2026. Quando a empresa tiver
marca, troque os valores em `homecare/static/brand/tokens.json` e no `:root` de `homecare/static/brand/hc.css`.

- **Uma folha de estilo**: `homecare/static/brand/hc.css`. Toda página estende `templates/base.html`, que a carrega.
  Componente novo entra nela, nunca numa página só. Sem `style=` inline (a CSP bloqueia).
- **Cores só pelos tokens `--hc-*`**, nunca hex no template ou no JS.
  - `primary` (verde-petróleo): ação principal, links, plantão confirmado.
  - `alert` (terracota): buraco na escala, ocorrência, erro, ação destrutiva.
  - `warn` (âmbar escuro): convocação pendente, atenção.
  - `info` (azul): em andamento ou realizado.
  - Cada cor tem uma versão `-soft` só para fundo; o texto sobre ela usa a cor forte ou `text`.
  - `line` é só borda: nunca texto.
- **Fonte**: Inter (400 a 700). Nada mais.
- **Tom**: português simples, frases curtas, tratando por "você". Cuidadores leem no celular, em pé: botões grandes
  (44 px), uma ação principal por cartão.
- **Acessibilidade**: `<button>` e `<a href>` de verdade, rótulo em todo campo, foco visível, 375 px sem rolagem lateral.
- **Segurança**: texto vindo da API entra com `textContent` (helper `HC.h`), nunca `innerHTML`.
- Antes de entregar: `python scripts/check_identity.py --tokens homecare/static/brand/tokens.json` e `pytest tests/test_web.py`.
