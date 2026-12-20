# Ficha do Eça Home Care na App Store

Rascunho de 18/12/2026, no molde do I'm AFK (`rodputt/imafk-ios`, enviado à Apple em 13/12/2026) e com as
lições da rejeição do Tolmi em junho (`rodputt/tolmi`, `docs/ios-app-store.md`). Cole cada bloco no App Store
Connect. Linhas marcadas **Você** pedem algo que só você tem.

Os blocos cercados são o que se cola. `python3 scripts/check_listing.py` confere os tamanhos.

## Informações do app

| Campo | Valor | Limite |
|---|---|---|
| Name | `Eça Home Care` | 30 |
| Subtitle | `Plantões e cuidado em casa` | 30 |
| Bundle ID | `com.somoseca.app` | Escolhido pelo Rodrigo em 19/12/2026; não muda depois de criado |
| SKU | `eca-homecare-ios` | |
| Idioma principal | Português (Brasil) | |
| Categoria principal | Medicina (Medical) | |
| Categoria secundária | Negócios (Business) | |
| Preço | Grátis, sem compras no app | |
| Disponibilidade | Só Brasil | **Você**: amplie se quiser |
| Copyright | `2026 Putt Ideas` | Decidido pelo Rodrigo em 18/12/2026 |
| Time | A6XSGA9V3N (Rodrigo Amaral, o mesmo do Tolmi e do AFK) | Conta individual: a loja mostra "Rodrigo Amaral" como vendedor |

Se "Eça Home Care" já existir na loja, use `Eça Home Care: Plantões`.

## URLs

Domínio próprio desde 19/12/2026: somoseca.com (com SSL, servindo o mesmo app do Heroku).

| Campo | Valor |
|---|---|
| Privacy Policy URL | `https://somoseca.com/privacidade` |
| Support URL | `https://somoseca.com/suporte` |
| Marketing URL | `https://somoseca.com` (opcional; hoje abre a tela de entrada) |

## Texto promocional

Muda a qualquer hora, sem build novo.

```promo
A escala, o check-in e o dia de cada idoso num lugar só. Para cuidadores, profissionais de enfermagem e famílias atendidas pela Eça.
```

## Descrição

```description
A Eça é o app do cuidado domiciliar: quem cuida, quem coordena e quem é da família acompanham o mesmo dia, em tempo real.

PARA CUIDADORES E PROFISSIONAIS DE ENFERMAGEM

- Hoje: o plantão do dia, com endereço, horário e as tarefas do plano de cuidado.
- Check-in e check-out com um toque. A chegada à casa do idoso fica registrada.
- Tarefas, anotações com foto e ocorrências durante o plantão.
- Agenda da semana e convocações para aceitar ou recusar.
- Ganhos: horas feitas, valores a aprovar e pagamentos recebidos, com comprovante.

PARA A FAMÍLIA

- O dia do idoso: quem está com ele agora, o que foi feito e as anotações do plantão.
- Resumo diário também pelo WhatsApp.

LOCALIZAÇÃO, SÓ NO PLANTÃO

Durante um plantão em andamento, do check-in ao check-out, o app envia a localização à coordenação, mesmo em segundo plano, com o indicador de localização do iPhone visível. Fora do plantão, a localização só é usada se você ligar o compartilhamento no Perfil.

PRIVACIDADE

Sem anúncios e sem rastreamento. Os dados de saúde do idoso são vistos só pela equipe, pelos profissionais escalados e pela família autorizada. Você exclui a sua conta no próprio app, em Perfil, Minha conta.

O acesso é por convite da empresa: você entra com o celular e recebe um código pelo WhatsApp ou e-mail.

A Eça não é um serviço de emergência. Em caso de urgência, ligue 192.
```

## Palavras-chave

Separadas por vírgula, sem espaço. Palavras do nome e do subtítulo já contam, então ficam de fora.

```keywords
cuidador,idoso,enfermagem,escala,check-in,cuidadora,homecare,domiciliar,técnico,família,acompanhante
```

## Novidades (versão 1.0.0)

```whatsnew
Primeira versão da Eça para iPhone.
```

## Capturas de tela

Só iPhone (o projeto é `TARGETED_DEVICE_FAMILY = 1`; no iPad roda em tamanho de iPhone, sem capturas de iPad).
A Apple pede o conjunto de 6,9 polegadas, 1320 x 2868. Prontas em `screenshots/`, tiradas em 19/12/2026 no
simulador do iPhone 17 Pro Max, só com dados fictícios. Suba nesta ordem:

1. `1-hoje.png`: plantão em andamento, com o horário do check-in e as tarefas.
2. `2-check-in.png`: o próximo plantão, o botão de check-in e os convites.
3. `3-agenda.png`: a semana.
4. `4-ganhos.png`: valores e plantões.
5. `5-familia.png`: o dia da Dona Lúcia, visto pela família.

Deixe a tela de entrada de fora: a Apple quer o app em uso.

## Classificação etária

O formulário muda com frequência (a Apple mudou em 2025 e acrescentou perguntas em novembro de 2026). Leia a
definição de cada item na tela. Referência: https://developer.apple.com/help/app-store-connect/reference/age-ratings

| Tema | Resposta |
|---|---|
| Violência, sexo, nudez, palavrões, terror, drogas, álcool, tabaco, jogos de azar, concursos | Nenhum |
| Informação médica ou de tratamento | Pouca/ocasional (o app registra o cuidado; não dá orientação médica) |
| Acesso irrestrito à web | Não. O app só mostra o site da Eça; outros links abrem numa folha do Safari por cima. |
| Conteúdo gerado por usuários | **Decisão sua**, ver abaixo. Recomendo **Não**. |
| Mensagens entre usuários | Não. Não há chat no app. |
| Recursos de rede social | Não |
| Localização compartilhada | Sim. A posição do profissional durante o plantão é vista pela coordenação. |
| Publicidade | Não |

Sobre conteúdo gerado por usuários: as anotações e fotos do plantão são registros profissionais, vistos só pela
empresa e pela família daquele idoso, não por estranhos. Por isso a recomendação é "Não". Se a Apple discordar,
ela pede o que pediu ao Tolmi em junho (diretriz 1.2: denunciar, bloquear, filtro e termos com regras). Os
termos já trazem as regras de conteúdo (seção 3).

## App Privacy ("rótulo nutricional")

Rastreamento: **Não**. Nada é usado para seguir a pessoa em apps ou sites de outras empresas, e não há anúncios.

Todos os itens abaixo são **ligados à pessoa**, **não usados para rastreamento**, finalidade **Funcionalidade do app**.

| Tipo de dado | O que é aqui |
|---|---|
| Informações de contato: Nome | Nome do profissional e do familiar |
| Informações de contato: E-mail | E-mail da conta (opcional; o código de entrada pode ir por e-mail) |
| Informações de contato: Telefone | Celular da conta, para o código e o WhatsApp |
| Localização: Precisa | Check-in, check-out e posição durante o plantão |
| Saúde e condicionamento: Saúde | Plano de cuidado, tarefas, anotações e ocorrências do idoso |
| Conteúdo do usuário: Fotos ou vídeos | Fotos anexadas às anotações do plantão |
| Conteúdo do usuário: Outro conteúdo | Anotações, ocorrências e contestações |
| Identificadores: ID do usuário | Número da conta |
| Informações financeiras: Outras | Chave Pix e valores a receber do profissional |
| Outros tipos de dados | CPF e Coren do profissional (contrato de trabalho) |

Não coletado: contatos, histórico de navegação, histórico de busca, compras, diagnósticos, ID do dispositivo,
dados de uso (não há medição de uso no app).

O arquivo `Eca/PrivacyInfo.xcprivacy` declara os mesmos tipos.

## Conformidade de exportação

Só a criptografia do iOS (HTTPS). `ITSAppUsesNonExemptEncryption` já está `NO` em `Config/Info.plist`.

## Direitos de conteúdo

O app não mostra conteúdo de terceiros.

## Informações para a revisão

| Campo | Valor |
|---|---|
| Sign-in required | Sim |
| User name | `Entrada para a revisão da loja` (ver as notas) |
| Password | **Você**: o código de revisão. Crie com `heroku config:set REVIEW_CODE=<código> -a eca-homecare` (só letras e números, 8 ou mais; traços e caixa não importam). Nunca no repositório. |
| Contato (nome, sobrenome, telefone, e-mail) | **Você** (copie do registro do I'm AFK) |

### Notas

As notas não trazem o código: ele vai só no campo Password, e as notas apontam para lá. Em inglês, porque é o
que a revisão lê; o app é em português.

```notes
HOW TO SIGN IN

Eça accounts are created by the home care company and sign in with a one-time code sent by WhatsApp, so we made a review account.
1. On the sign-in screen, scroll to the bottom and tap "Entrada para a revisão da loja" (store review sign-in).
2. Enter the code from the Password field of the sign-in information above and tap "Entrar".
The code is not case sensitive and dashes or spaces are optional.

You are signed in as Ana, a demo caregiver. Every sign-in with the code gives her a shift that starts now, so the whole flow can be tried. All names and data in this account are fictional.

WHAT THE APP IS

Eça is the operations app of a home care company in Brazil. Caregivers and nursing professionals are employees of the company: they see their shifts, check in and out at the patient's home, record care tasks, notes and incidents, and see their earnings. Family members of the patient follow the patient's day. The company's coordinators use the same service to build the schedule. The app is in Brazilian Portuguese.

WHAT TO TRY

1. "Hoje" (Today) tab: tap "Cheguei: fazer check-in" (I arrived: check in). Allow location when asked.
2. Mark a task as done, add a note with a photo, then tap "Saí: fazer check-out" (I left: check out).
3. "Agenda" shows the week; "Ganhos" shows hours and payments; "Perfil" has location sharing and the account.

BACKGROUND LOCATION (UIBackgroundModes: location)

Location is used in the background only during a shift in progress, from check-in to check-out, so the coordinator knows the visit is happening. The app asks only for "While Using" permission and keeps the blue location indicator visible while it sends the position. After check-out, background location stops. To see it: check in, send the app to the background, and the location indicator stays on; check out and it goes away. Outside a shift, location is used only if the caregiver turns on sharing in "Perfil".

ACCOUNT DELETION

"Perfil" tab, "Minha conta", "Excluir minha conta": type EXCLUIR and confirm. Access ends at once and the phone number and email are removed. Records the law requires us to keep (employment time records and payments, the patient's care record) are kept without access. For the review account, deletion only signs out, so the account keeps working for the next reviewer.

PAYMENTS (GUIDELINE 2.1(b) / 3.1)

There is nothing to buy in the app. Caregivers' wages are paid by the employer by bank transfer (Pix). Families pay the company for home care, a physical service delivered in person, outside the app.

NOT AN EMERGENCY SERVICE

The terms tell people to call 192 (ambulance) in an emergency.
```

## Antes de enviar

**A partir da 1.0.1, desligue as contas de teste antes de mandar à revisão**: `DEMO_MODE=0` no Heroku. Com ele ligado,
a tela de entrada do app 1.0.1 mostra todas as contas de teste, inclusive a de admin, para o revisor e para qualquer
pessoa que baixar o app. A 1.0.0 nunca mostra a lista.

1. **Publicar o site com as páginas novas** (privacidade, termos, suporte, excluir conta, entrada da revisão):
   juntar o PR no main, que o Heroku publica sozinho.
2. **Config vars no Heroku**: `REVIEW_CODE` (o código da revisão), `SUPPORT_EMAIL` (um e-mail de contato, que
   aparece no suporte e na privacidade) e, se houver, `COMPANY_LEGAL_NAME` (razão social, que aparece nos
   termos e na privacidade).
3. **Conta da revisão**: a cuidadora Ana do `seed.py` (`ana@homecare.test`). Já existe no Heroku. Confira que
   a entrada com o código abre a Ana com um plantão agora.
4. **Registro na Apple**: o App ID `com.somoseca.app` e o registro no App Store Connect (só pelo site da Apple).
5. **Build**: `scripts/release.sh` no Mac (com a chave da API, como no AFK). Suba o build, espere processar,
   ligue-o à versão.
6. **Capturas de tela**: prontas em `screenshots/` (ver acima).
7. **Liberação manual**: escolha "Manually release this version", para a data ser sua.
8. **iPhone de verdade pelo TestFlight**: check-in com localização, app em segundo plano durante o plantão
   (o indicador azul deve aparecer) e check-out. No simulador isso não se testa direito.
9. **Leitura de advogado** dos termos e da privacidade, escritos aqui em linguagem simples.
