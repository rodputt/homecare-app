# Templates de WhatsApp para aprovar na Meta

Fora da janela de 24 horas depois da última mensagem da pessoa, o WhatsApp só entrega **templates
aprovados**. Os modelos estão definidos em `homecare/wa_templates.py` e são cadastrados pela API:
`python -m homecare.wa_templates --sync` (no Heroku: More > Run console). Sem `--sync`, o comando só mostra o
status de cada um na Meta. Precisa de `WA_TOKEN` permanente e `WA_WABA_ID`. A tabela abaixo é um resumo. Dentro da
janela, o app manda o mesmo conteúdo como texto com botões, sem custo de template.

Os botões são de **resposta rápida**; o app preenche o payload de cada um no envio.

| Nome | Categoria | Texto (variáveis em ordem) | Botões |
| --- | --- | --- | --- |
| `convite_cuidador` | Utilidade | Olá, {{1}}! A {{2}} convidou você para a equipe de cuidado. Leia o contrato e o termo de privacidade: {{3}}. Se concordar, toque em Aceito. | Aceito · Tenho dúvidas |
| `codigo_acesso` | Autenticação | (modelo padrão de código da Meta, com botão "Copiar código") | Copiar código |
| `convocacao_plantao` | Utilidade | Convocação de plantão ({{1}}): {{2}}, {{3}}. {{4}} até {{5}}. Responda até {{6}}. Sem resposta, a convocação conta como recusa. | Aceitar · Recusar |
| `lembrete_plantao` | Utilidade | Lembrete: plantão com {{1}} {{2}} ({{3}}). | Confirmo · Não vou conseguir |
| `plantao_sem_checkin` | Utilidade | Seu plantão com {{1}} começou às {{2}} e ainda não tem check-in. | Cheguei · Vou atrasar |
| `alerta_coordenacao` | Utilidade | Alerta da operação: {{1}} | (nenhum) |
| `resumo_dia` | Utilidade | Resumo do dia de {{1}}: {{2}} | (nenhum) |
| `atualizacao_pagamento` | Utilidade | {{1}} | Ver extrato |

Enquanto os templates não são aprovados (ou sem conta da Meta), o app funciona em **modo simulado**:
as mensagens ficam registradas em `GET /api/v1/whatsapp/outbox` com status `simulated`, e o admin pode
fingir respostas pelo simulador `POST /api/v1/whatsapp/simulate`.

## Configuração (config vars)

| Variável | O que é |
| --- | --- |
| `WA_TOKEN` | Token permanente do usuário do sistema (Business Manager). Sem ele, modo simulado. |
| `WA_PHONE_ID` | ID do número no WhatsApp Cloud API. |
| `WA_WABA_ID` | ID da conta do WhatsApp Business (para cadastrar os modelos). |
| `WA_SECRET` | App secret da Meta, para conferir a assinatura do webhook. |
| `WA_VERIFY_TOKEN` | Texto qualquer, igual ao informado na configuração do webhook. |
| `WA_MODE` | `pilot` (padrão: só números em `WA_ALLOWED_PEERS`) ou `public`. |
| `WA_ALLOWED_PEERS` | Números do piloto, sem `+`, separados por vírgula. |
| `WA_GRAPH_VERSION` | Versão da Graph API (padrão `v23.0`). |

Webhook: `https://SEU-APP/webhooks/whatsapp`, campo `messages`.
