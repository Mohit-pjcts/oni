#!/usr/bin/env bash
# Build Stage's overlay (overlay/*.swift: Onstage's voice and drawings, Backstage's card) into a menu-bar app:
#   overlay/build/Stage Overlay.app
# A real app bundle is needed so macOS can ask for Microphone + Speech Recognition permission (hold ⌃⌥ to talk), and
# Screen Recording (the live previews of the agents' windows in their widgets).
# The bundle is signed ad hoc; after a rebuild macOS may ask for those permissions again.
set -euo pipefail
cd "$(dirname "$0")/.."
APP="${1:-overlay/build/Stage Overlay.app}" # another path: a build to look at, beside the one that runs
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp ../dashboard/src/assets/fonts/commissioner-latin-full-normal.woff2 "$APP/Contents/Resources/commissioner.woff2" # Oni's type (OFL)
swiftc -O -swift-version 5 -parse-as-library overlay/*.swift -o "$APP/Contents/MacOS/StageOverlay" \
  -framework AppKit -framework SwiftUI -framework AVFoundation -framework Speech -framework NaturalLanguage -framework ScreenCaptureKit -framework CoreAudio -framework AudioToolbox
cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleIdentifier</key><string>dev.stage.overlay</string>
  <key>CFBundleName</key><string>Stage Overlay</string>
  <key>CFBundleExecutable</key><string>StageOverlay</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>0.1</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSUIElement</key><true/>
  <key>NSMicrophoneUsageDescription</key><string>Stage listens while you hold Control + Option, and for the word “Oni” if you leave that on in its menu.</string>
  <key>NSSpeechRecognitionUsageDescription</key><string>Stage uses this Mac to write out what you say when ElevenLabs cannot be reached.</string>
</dict>
</plist>
PLIST
# Sign with a stable identity, so macOS keeps the permissions (Screen Recording, Microphone, Speech) across
# rebuilds: with an ad-hoc signature every build is a new app to macOS and the old grant silently stops applying.
# `bash scripts/make-signing-identity.sh` creates "Stage Local Signing" (a local certificate, once per Mac).
ID="${STAGE_SIGN_ID:-Stage Local Signing}"
# an identity made before the rename still works
if ! security find-identity -p codesigning 2>/dev/null | grep -q "\"$ID\"" && security find-identity -p codesigning 2>/dev/null | grep -q '"Backstage Local Signing"'; then ID="Backstage Local Signing"; fi
if security find-identity -p codesigning 2>/dev/null | grep -q "\"$ID\""; then
  codesign --force --sign "$ID" "$APP" >/dev/null 2>&1 && echo "signed with \"$ID\" (permissions survive rebuilds)"
else
  codesign --force --sign - "$APP" >/dev/null
  echo "signed ad hoc: macOS will ask for its permissions again after every rebuild (run scripts/make-signing-identity.sh once)"
fi
echo "built: $APP"
