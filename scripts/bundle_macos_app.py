"""Assemble a signed-ad-hoc ``Oni.app`` around the release binary (the Tauri CLI is not installed here).

    cd dashboard && npm run tauri:build      # builds the dashboard + the Rust release binary
    .venv/bin/python scripts/bundle_macos_app.py

Why a bundle at all: a bare binary has no Info.plist, so macOS gives its webview no microphone permission string
and the Voice tab cannot ask for the mic. The plist below adds NSMicrophoneUsageDescription (and a Documents-folder
explanation, since the backend the app starts reads the Vault in ~/Documents). Output:
``dashboard/src-tauri/target/release/bundle/macos/Oni.app``. This script does NOT launch or install it: the first
launch shows macOS permission prompts that need a person to click Allow.
"""

from __future__ import annotations

import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TAURI = ROOT / "dashboard" / "src-tauri"
BIN = TAURI / "target" / "release" / "oni-dashboard"
OUT = TAURI / "target" / "release" / "bundle" / "macos" / "Oni.app"
ICON = TAURI / "icons" / "icon.icns"

INFO = {
    "CFBundleName": "Oni", "CFBundleDisplayName": "Oni", "CFBundleIdentifier": "com.mohitvuyyuru.oni",
    "CFBundleExecutable": "oni-dashboard", "CFBundleIconFile": "icon.icns", "CFBundlePackageType": "APPL",
    "CFBundleShortVersionString": "0.1.0", "CFBundleVersion": "0.1.0", "LSMinimumSystemVersion": "12.0",
    "NSHighResolutionCapable": True,
    "NSMicrophoneUsageDescription": "Oni uses the microphone for voice conversations, only while you press Start talking.",
    "NSDocumentsFolderUsageDescription": "Oni reads your Vault (~/Documents/OniVault) and saves media to ~/Documents/OniMedia.",
}
ENTITLEMENTS = {"com.apple.security.device.audio-input": True}


def main() -> int:
    if not BIN.exists():
        print(f"missing {BIN}: run `npm run tauri:build` in dashboard/ first")
        return 1
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "Contents" / "MacOS").mkdir(parents=True)
    (OUT / "Contents" / "Resources").mkdir()
    shutil.copy2(BIN, OUT / "Contents" / "MacOS" / "oni-dashboard")
    shutil.copy2(ICON, OUT / "Contents" / "Resources" / "icon.icns")
    (OUT / "Contents" / "Info.plist").write_bytes(plistlib.dumps(INFO))
    ent = OUT.parent / "Oni.entitlements"
    ent.write_bytes(plistlib.dumps(ENTITLEMENTS))
    subprocess.run(["codesign", "--force", "--deep", "--sign", "-", "--entitlements", str(ent), str(OUT)], check=True)
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(OUT)], check=True)
    print(f"built and ad-hoc signed {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
