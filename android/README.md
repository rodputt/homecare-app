# Eça para Android

O mesmo desenho do app do iPhone (`ios/`): uma WebView com o site, abas nativas por papel e localização durante
o plantão. Conteúdo e visual saem com o deploy do site; build novo só quando a casca muda.

## O que é nativo

| Parte | Onde | Por quê |
|---|---|---|
| Abas: Hoje, Agenda, Ganhos, Perfil (profissional); Hoje, Conta (família ou cliente) | `MainActivity.kt` | Parece app; o site esconde as abas dele |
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
gradle wrapper            # uma vez, se não houver gradlew
./gradlew assembleDebug   # app/build/outputs/apk/debug/app-debug.apk
./gradlew bundleRelease   # app/build/outputs/bundle/release/app-release.aab (para o Google Play)
```

Assinatura do envio: crie a chave uma vez e guarde fora do git (sem ela não dá para atualizar o app):

```bash
keytool -genkey -v -keystore ~/eca-upload.jks -keyalg RSA -keysize 2048 -validity 10000 -alias eca
```

e um `android/keystore.properties` (ignorado pelo git):

```
storeFile=/Users/<você>/eca-upload.jks
storePassword=...
keyAlias=eca
keyPassword=...
```

No Google Play, deixe o Google guardar a chave do app (Play App Signing, padrão); esta é só a chave de envio.

## Identidade

| Campo | Valor | Nota |
|---|---|---|
| Pacote | `com.somoseca.app` | Permanente depois do primeiro envio. O iPhone usa o ID escolhido no card. |
| Nome | Eça | Na loja: Eça Home Care |
| Versão | 1.0.0 (versionCode 1) | Suba o versionCode a cada envio |
| Android mínimo | 8.0 (API 26) | |
| Alvo | API 36 | O Google exige o alvo recente para apps novos |

A ficha da loja e o passo a passo do Google Play estão em `store/listing.md`.
