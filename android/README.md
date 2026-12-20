# Eça para Android

O mesmo desenho do app do iPhone (`ios/`): uma WebView com o site, abas nativas por papel e localização durante
o plantão. Conteúdo e visual saem com o deploy do site; build novo só quando a casca muda.

## O que é nativo

| Parte | Onde | Por quê |
|---|---|---|
| Barra de abas. A lista vem do site (`GET /app/abas`); o app guarda a última e tem uma reserva embutida | `MainActivity.kt`, `Tabs.kt` | Parece app; o site esconde as abas dele |
| Localização durante o plantão, com o app em segundo plano | `ShiftService.kt` | Serviço em primeiro plano do tipo `location`, com a notificação "Plantão em andamento". Começa no check-in com o app aberto, então **não** pede `ACCESS_BACKGROUND_LOCATION` |
| Localização das páginas (check-in) | `MainActivity.Chrome.onGeolocationPermissionsShowPrompt` | Pede a permissão do Android e responde à página |
| Câmera e galeria nas anotações | `onShowFileChooser` + `FileProvider` | |
| Diálogos do site, links externos (aba do navegador), voltar, puxar para atualizar, sem conexão | `MainActivity.kt` | |
| Links de somoseca.com abrem no app | `AndroidManifest.xml` | Precisa de `/.well-known/assetlinks.json` no site para abrir sem perguntar |

## Contrato com o site

O mesmo do iPhone (`homecare/nativo.py`), com `EcaApp-Android/<versão>` no User-Agent e a ponte em
`window.EcaAndroid.postMessage(JSON)` (`static/js/nativo.js` aceita as duas).

## Compilar

Precisa do Android Studio (ou do SDK com a plataforma 36 e o JDK 17).

```bash
cd android
./gradlew assembleDebug   # app/build/outputs/apk/debug/app-debug.apk
./gradlew bundleRelease   # app/build/outputs/bundle/release/app-release.aab (para o Google Play)
```

Assinatura do envio: a chave foi criada em 19/12/2026 e mora fora do git, em `~/Library/Eca-android/` no Mac do
Rodrigo (`eca-upload.jks`, alias `eca-upload`, e `keystore.properties` com a senha). Guarde uma cópia da pasta num
cofre de senhas. Em outro computador, copie a pasta, ajuste `storeFile` e ligue o arquivo ao projeto:

```bash
ln -s ~/Library/Eca-android/keystore.properties android/keystore.properties   # ignorado pelo git
```

No Google Play, deixe o Google guardar a chave do app (Play App Signing, padrão); esta é só a chave de envio (se for perdida, dá para pedir a troca ao Google).

## Identidade

| Campo | Valor | Nota |
|---|---|---|
| Pacote | `com.somoseca.app` | Permanente depois do primeiro envio. O mesmo ID do iPhone. |
| Nome | Eça | Na loja: Eça Home Care |
| Versão | 1.0.1 (versionCode 2) | Suba o versionCode a cada envio |
| Android mínimo | 8.0 (API 26) | |
| Alvo | API 36 | O Google exige o alvo recente para apps novos |

A ficha da loja e o passo a passo do Google Play estão em `store/listing.md`.
