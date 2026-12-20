# Ficha do Eça no Google Play

Rascunho de 19/12/2026. Os textos seguem os do iPhone (`ios/AppStore/listing.md`), ajustados aos campos do Play
Console. Linhas marcadas **Você** pedem algo que só você tem.

## Antes de qualquer teste ou envio: contas de teste

O app 1.0.1 mostra todas as contas de teste na tela de entrada, inclusive a de admin, enquanto o Heroku tiver
`DEMO_MODE=1`. Desligue (`DEMO_MODE=0`) antes de convidar testadores ou enviar à revisão do Google.

## Antes de tudo: o tipo da conta

O Google exige um **teste fechado com pelo menos 12 testadores, por 14 dias seguidos**, antes de liberar a
produção para **contas pessoais criadas depois de 13/11/2023**. Contas de organização (com D-U-N-S da empresa)
não têm essa regra. Fonte: https://support.google.com/googleplay/android-developer/answer/14151465

- **Conta de organização ou pessoal antiga**: dá para enviar para produção direto; a revisão costuma levar de
  algumas horas a alguns dias.
- **Conta pessoal nova**: suba o mesmo build no teste fechado já, com 12 ou mais pessoas (cuidadoras, diaristas,
  família, amigos) que instalem pelo link do teste e mantenham o app por 14 dias. Depois disso, peça acesso à
  produção no Play Console. Começando em 20/12, a produção abre por volta de 3/1/2027.

**Você**: confira em Play Console → Configurações → Detalhes da conta qual é o tipo e a data.

## Detalhes do app

| Campo | Valor | Limite |
|---|---|---|
| Nome do app | `Eça Home Care` | 30 |
| Descrição curta | `Plantões, visitas e cuidado em casa: escala, check-in e o dia de quem você ama.` | 80 |
| Pacote | `com.somoseca.app` | Permanente depois do primeiro envio |
| Categoria | Medicina | |
| Tags | Cuidados com a saúde, Negócios | |
| E-mail de contato | **Você** (o mesmo de `SUPPORT_EMAIL`) | |
| Site | `https://somoseca.com` | |
| Política de privacidade | `https://somoseca.com/privacidade` | |
| Preço | Gratuito, sem anúncios, sem compras no app | |
| Países | Só Brasil | |

## Descrição completa

```description
A Eça é o app dos serviços na sua casa: quem cuida, quem limpa, quem coordena e quem é da família acompanham o mesmo dia, em tempo real.

PARA CUIDADORES, ENFERMAGEM E DIARISTAS

- Hoje: o plantão ou a visita do dia, com endereço, horário e as tarefas.
- Check-in e check-out com um toque. A chegada fica registrada.
- Tarefas, anotações com foto e ocorrências.
- Agenda da semana e convocações para aceitar ou recusar.
- Ganhos: horas feitas, valores a aprovar e pagamentos recebidos, com comprovante.

PARA A FAMÍLIA E O CLIENTE

- O dia do idoso ou da casa: quem está lá agora, o que foi feito e as anotações.
- Resumo diário também pelo WhatsApp.

LOCALIZAÇÃO, SÓ NO PLANTÃO

Durante um plantão ou visita em andamento, do check-in ao check-out, o app envia a localização à coordenação, mesmo com o celular bloqueado, e mostra a notificação "Plantão em andamento" o tempo todo. Fora disso, a localização só é usada se você ligar o compartilhamento no Perfil.

PRIVACIDADE

Sem anúncios e sem rastreamento. Os dados de saúde do idoso são vistos só pela equipe, pelos profissionais escalados e pela família autorizada. Você exclui a sua conta no próprio app, em Perfil, Minha conta.

O acesso é por convite da empresa: você entra com o celular e recebe um código pelo WhatsApp ou e-mail.

A Eça não é um serviço de emergência. Em caso de urgência, ligue 192.
```

## Arte

| Item | Tamanho | Situação |
|---|---|---|
| Ícone | 512 x 512 PNG | Pronto: `media/icone-512.png` |
| Imagem de destaque | 1024 x 500 | Pronta: `media/destaque-1024x500.png` |
| Capturas do celular | 2 a 8, 1080 x 1920 ou maiores | Prontas, 1080 x 1920, dados fictícios: `media/1-hoje.png` a `media/5-familia.png` |

## Conteúdo do app (Play Console → Política → Conteúdo do app)

| Seção | Resposta |
|---|---|
| Política de privacidade | `https://somoseca.com/privacidade` |
| Anúncios | Não contém anúncios |
| Acesso ao app | Partes restritas. Instruções: na tela de entrada, toque em "Entrada para a revisão da loja" no fim da página e use o código (o mesmo `REVIEW_CODE` do iPhone). |
| Classificação de conteúdo (IARC) | Categoria "Utilitário, produtividade, comunicação ou outro". Sem violência, sexo, linguagem, drogas, jogos de azar. Usuários não interagem em público; compartilha localização com a empresa: Sim. |
| Público-alvo | 18 anos ou mais |
| Apps de notícias | Não |
| Apps de saúde | Sim. Marque "Gerenciamento de cuidados / prestação de serviços de saúde" (ou o mais próximo na lista). Não é dispositivo médico. |
| Segurança dos dados | Tabela abaixo |
| Exclusão de conta | No app: Perfil → Minha conta → Excluir minha conta. Link na web: `https://somoseca.com/conta` (pede entrar e mostra o botão) |
| Apps governamentais | Não |
| Recursos financeiros | Não |
| Serviço em primeiro plano | Tipo `location`. Justificativa abaixo. O Google pede um vídeo curto mostrando o uso |

### Serviço em primeiro plano (localização)

```fgs
O app registra a presença do cuidador ou da diarista na casa atendida. Do check-in ao check-out de um plantão, um serviço em primeiro plano do tipo localização envia a posição à coordenação a cada 5 minutos ou 300 metros, com a notificação "Plantão em andamento" visível o tempo todo. O serviço começa quando a pessoa toca em check-in com o app aberto e termina no check-out. O app não pede acesso à localização em segundo plano.
```

Vídeo: `media/video-localizacao.mp4` (57 s, dados fictícios): check-in, pedido de localização, app em segundo plano com
a notificação "Plantão em andamento" e check-out. O Play Console pede um link: suba no YouTube como "não listado".

### Segurança dos dados

Coletado, não compartilhado com terceiros para fins próprios deles (os fornecedores que rodam o serviço não
contam como compartilhamento), criptografado em trânsito, com pedido de exclusão.

| Tipo | Obrigatório? | Finalidade |
|---|---|---|
| Localização precisa | Sim, para profissionais | Funcionalidade do app |
| Nome, e-mail, telefone | Sim | Funcionalidade do app, gerenciamento da conta |
| IDs do usuário | Sim | Funcionalidade do app |
| Informações de saúde | Sim, quando há cuidado | Funcionalidade do app |
| Fotos | Não (opcional) | Funcionalidade do app |
| Outro conteúdo gerado pelo usuário (anotações) | Não | Funcionalidade do app |
| Outras informações financeiras (chave Pix, valores) | Sim, para profissionais | Funcionalidade do app |
| Outros IDs (CPF, Coren) | Sim, para profissionais | Funcionalidade do app |

## Envio

1. `./gradlew bundleRelease` com a chave de envio (ver `android/README.md`).
2. Play Console → Criar app → nome, idioma Português (Brasil), App, Gratuito.
3. Preencha "Conteúdo do app" e a ficha acima.
4. Teste → Teste fechado (conta pessoal nova) ou Produção → Criar versão → suba o `.aab`.
5. Envie para revisão (só com o seu OK).
