# Eça para iPhone

Uma casca nativa em volta do site (`homecare/`). Tudo o que a pessoa vê vem do Flask, então conteúdo e visual
saem com um deploy normal do Heroku. Build novo na App Store só quando a casca muda: nome, ícone, permissões,
recursos nativos.

Mesmo modelo do I'm AFK (`rodputt/imafk-ios`): Swift puro, sem pacotes, sem `npm install`.

## O que é nativo

| Parte | Onde | Por quê |
|---|---|---|
| Barra de abas: Hoje, Agenda, Ganhos, Perfil (cuidador); Hoje, Conta (família) | `EcaApp.swift`, `AppModel.swift` | Parece app, não página (diretriz 4.2) |
| Localização em segundo plano durante o plantão | `ShiftTracker.swift` | O motivo do app: pelo navegador a posição só sai com a página aberta |
| Localização das páginas (check-in, compartilhar) | `LocationBridge.swift` | Um aviso só, o do iPhone, em vez de dois |
| Câmera e fotos nas anotações | `Config/Info.plist` | Sem os textos de permissão o app fecha (foi o que derrubou o Tolmi em junho) |
| Diálogos do site (confirmar check-out, motivo da contestação), arquivos, sem conexão, puxar para atualizar | `WebPage.swift` | |

A equipe (admin e coordenação) também pode entrar: vê o painel, sem abas nativas.

## Contrato com o site (`homecare/nativo.py`)

- O app põe `EcaApp-iOS/<versão>` no User-Agent. O site então carrega `static/brand/nativo.css` (esconde a
  barra de abas da web) e `static/js/nativo.js` (a ponte), tira o botão do Google da tela de entrada (o Google
  recusa login dentro de app) e o login de um clique do modo demonstração, e mostra a entrada da revisão.
- Ponte, de lá para cá (`window.webkit.messageHandlers.eca`): `{action: "page", path, section}` a cada página
  ou seção; `{action: "plantao"}` depois de um check-in, check-out ou de desligar a localização.
- Daqui para lá: `window.ecaSection("agenda")` troca a seção do app do cuidador.
- Localização: o app troca o `navigator.geolocation` da página pelo do iPhone (`ecaGeo`).
- Segundo plano: o app chama `/api/v1/my/today` e `/api/v1/my/location` com o cookie da web view.
  Plantão `in_progress` liga o envio; qualquer outro estado desliga.
- Páginas exigidas pelas lojas: `/privacidade`, `/termos`, `/suporte`, `/conta` (excluir a conta) e
  `POST /app/revisao` (código `REVIEW_CODE` abre a cuidadora de demonstração com um plantão agora).

## Rodar no simulador

```bash
cd ios
xcodebuild -project Eca.xcodeproj -scheme Eca -configuration Debug \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro Max' -derivedDataPath build build
```

Para apontar para um Flask local, troque `ECA_BASE_URL` no projeto (por exemplo `http://localhost:5000`).

## Identidade

| Campo | Valor | Nota |
|---|---|---|
| Bundle ID | `com.puttideas.eca` | Permanente depois que o registro na App Store existir |
| Time | `A6XSGA9V3N` | O mesmo do Tolmi e do AFK (conta do Rodrigo Amaral) |
| Nome na tela inicial | Eça | Na loja: Eça Home Care |
| Versão | 1.0.0 (1) | Suba o número do build antes de cada envio |
| Aparelhos | Só iPhone | |
| iOS mínimo | 17.0 | |
| Endereço do site | `ECA_BASE_URL` = endereço do Heroku | Quando houver domínio, troque e gere um build novo |

## Envio

`scripts/release.sh` arquiva e envia (com a chave da API do App Store Connect, como no AFK). A ficha, as
respostas de privacidade e as notas para a revisão estão em `AppStore/listing.md`, com a lista do que falta
antes de enviar.
