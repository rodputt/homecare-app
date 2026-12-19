#!/bin/bash
# Archives the app and sends the build to App Store Connect (TestFlight and the App Store use the same upload).
#
#   scripts/release.sh archive   ~/Library/Developer/Xcode/Eca-release/Eca.xcarchive, signed for the team
#   scripts/release.sh upload    sends that archive to App Store Connect
#   scripts/release.sh           both
#
# Raise CURRENT_PROJECT_VERSION in the project before every upload: App Store Connect refuses a build
# number it has already seen. Signing is automatic, with the Apple account signed in to Xcode on this Mac.
# With no account in Xcode ("No Accounts" in the archive log), sign with an App Store Connect API key
# instead: set ASC_KEY_ID and ASC_ISSUER_ID, and ASC_KEY_PATH if the key file is not in
# ~/.appstoreconnect/private_keys/AuthKey_<id>.p8. The key needs Admin access to create signing assets.
# "PLA Update available" in the upload log means a new developer agreement is waiting for the Account
# Holder at developer.apple.com/account.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
# Fora da pasta do projeto: dentro de Documentos (iCloud) o macOS marca os arquivos gerados e a assinatura recusa.
OUT="$HOME/Library/Developer/Xcode/Eca-release"
ARCHIVE="$OUT/Eca.xcarchive"
STEP="${1:-all}"

AUTH=()
if [ -n "${ASC_KEY_ID:-}" ] && [ -n "${ASC_ISSUER_ID:-}" ]; then
  AUTH=(-authenticationKeyPath "${ASC_KEY_PATH:-$HOME/.appstoreconnect/private_keys/AuthKey_$ASC_KEY_ID.p8}"
        -authenticationKeyID "$ASC_KEY_ID" -authenticationKeyIssuerID "$ASC_ISSUER_ID")
fi
mkdir -p "$OUT"

if [ "$STEP" = archive ] || [ "$STEP" = all ]; then
  rm -rf "$ARCHIVE"
  xcodebuild -project Eca.xcodeproj -scheme Eca -configuration Release \
    -destination 'generic/platform=iOS' -archivePath "$ARCHIVE" -derivedDataPath "$OUT/DerivedData" \
    -allowProvisioningUpdates ${AUTH[@]+"${AUTH[@]}"} archive > "$OUT/archive.log" 2>&1 || { grep -E "error:|ARCHIVE" "$OUT/archive.log" | tail -20; exit 1; }
  echo "archived $(/usr/libexec/PlistBuddy -c 'Print :ApplicationProperties:CFBundleShortVersionString' "$ARCHIVE/Info.plist") ($(/usr/libexec/PlistBuddy -c 'Print :ApplicationProperties:CFBundleVersion' "$ARCHIVE/Info.plist"))"
fi

if [ "$STEP" = upload ] || [ "$STEP" = all ]; then
  rm -rf "$OUT/export-appstore"
  xcodebuild -exportArchive -archivePath "$ARCHIVE" -exportOptionsPlist Config/ExportOptions-appstore.plist \
    -exportPath "$OUT/export-appstore" -allowProvisioningUpdates ${AUTH[@]+"${AUTH[@]}"} > "$OUT/upload.log" 2>&1 || { grep -E "error|PLA|EXPORT" "$OUT/upload.log" | tail -20; exit 1; }
  grep -E "Upload succeeded|EXPORT SUCCEEDED" "$OUT/upload.log" | tail -2
fi
