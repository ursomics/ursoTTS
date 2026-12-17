#!/usr/bin/env bash
# Build ursoTTS.app and a .dmg on a Mac (Apple Silicon or Intel).
# Run from the project folder:  bash packaging/build_mac.sh
#
# Output: dist/ursoTTS-<version>-mac-arm64.dmg  (Apple Silicon)
#         dist/ursoTTS-<version>-mac-intel.dmg  (Intel)
#
# Signing and notarization are optional. They run only when these environment
# variables are set (GitHub Actions sets them from the repository's secrets):
#   MAC_SIGN_IDENTITY   e.g. "Developer ID Application: Your Name (TEAMID)"
#                       (the certificate must be in your keychain)
#   APPLE_ID, APPLE_TEAM_ID, APPLE_APP_PASSWORD
#                       your Apple ID email, 10-character Team ID and an
#                       app-specific password, for notarization
# Without them you get an unsigned .dmg (users confirm once in Privacy & Security).
set -euo pipefail
VERSION=$(python3 -c "import re;print(re.search(r'__version__ = \"([^\"]+)\"', open('ursotts/__init__.py').read()).group(1))")
ARCH=$(uname -m)

# REQUIRE_NOTARIZE=1 (set by the release workflow for version tags): stop unless
# everything needed to sign and notarize is there, so no unsigned .dmg is published.
if [ "${REQUIRE_NOTARIZE:-0}" = "1" ]; then
  for v in MAC_SIGN_IDENTITY APPLE_ID APPLE_TEAM_ID APPLE_APP_PASSWORD; do
    if [ -z "${!v:-}" ]; then echo "::error::$v is not set: add the Mac signing secrets (packaging/README.md)."; exit 1; fi
  done
fi

python3 -m pip install --upgrade pip
if [ "$ARCH" = "arm64" ]; then
  LABEL=mac-arm64
  python3 -m pip install ".[chatterbox,app]" pyinstaller
else
  # Intel Macs: PyTorch stopped publishing Intel macOS builds after 2.2.2, while
  # Chatterbox asks for 2.6.0. Install Chatterbox's code without that pin and its
  # other requirements against PyTorch 2.2.2.
  LABEL=mac-intel
  # llvmlite/numba: newer releases have no Intel Mac wheels and fail to build from source.
  printf 'torch==2.2.2\ntorchaudio==2.2.2\nnumpy<2\nllvmlite==0.43.0\nnumba==0.60.0\n' > /tmp/ursotts-intel-constraints.txt
  C="-c /tmp/ursotts-intel-constraints.txt"
  python3 -m pip install $C torch torchaudio numpy
  python3 -m pip install --no-deps chatterbox-tts
  python3 -m pip install $C "librosa==0.11.0" s3tokenizer "transformers==5.2.0" "diffusers==0.29.0" \
    resemble-perth "conformer==0.3.2" "safetensors==0.5.3" spacy-pkuseg "pykakasi==2.3.0" pyloudnorm \
    omegaconf "setuptools<81" soundfile pyyaml imageio-ffmpeg "sounddevice>=0.4.6" "PySide6-Essentials>=6.6" pyinstaller
  python3 -m pip install --no-deps .
fi

pyinstaller packaging/ursotts.spec --noconfirm --clean
APP=dist/ursoTTS.app

if [ -n "${MAC_SIGN_IDENTITY:-}" ]; then
  echo "Signing with: $MAC_SIGN_IDENTITY"
  ENT=packaging/entitlements.plist
  sign() { codesign --force --timestamp --options runtime --entitlements "$ENT" --sign "$MAC_SIGN_IDENTITY" "$1"; }
  # Inside out: every native library and executable first, then the app itself.
  while IFS= read -r -d '' f; do
    if file -b "$f" | grep -q "Mach-O"; then sign "$f"; fi
  done < <(find "$APP/Contents" -type f -print0)
  # Qt (PySide6) comes as .framework bundles; each bundle is signed too, innermost first
  while IFS= read -r -d '' fw; do sign "$fw"; done < <(find "$APP/Contents" -depth -type d -name "*.framework" -print0)
  sign "$APP"
  codesign --verify --deep --strict --verbose=2 "$APP"
fi

STAGE=dist/dmg && rm -rf "$STAGE" && mkdir -p "$STAGE"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"          # drag-to-install shortcut
DMG="dist/ursoTTS-${VERSION}-${LABEL}.dmg"
# hdiutil sometimes fails with "Resource busy" on build machines; try a few times.
for attempt in 1 2 3 4 5; do
  if hdiutil create -volname "ursoTTS ${VERSION}" -srcfolder "$STAGE" -ov -format UDZO "$DMG"; then break; fi
  if [ "$attempt" = 5 ]; then echo "hdiutil failed 5 times"; exit 1; fi
  echo "hdiutil failed (attempt $attempt); retrying in 15 s…"; sleep 15
done

if [ -n "${MAC_SIGN_IDENTITY:-}" ]; then
  codesign --force --timestamp --sign "$MAC_SIGN_IDENTITY" "$DMG"
  if [ -n "${APPLE_ID:-}" ] && [ -n "${APPLE_TEAM_ID:-}" ] && [ -n "${APPLE_APP_PASSWORD:-}" ]; then
    echo "Sending to Apple for notarization (usually 5–30 minutes)…"
    xcrun notarytool submit "$DMG" --apple-id "$APPLE_ID" --team-id "$APPLE_TEAM_ID" \
      --password "$APPLE_APP_PASSWORD" --wait --timeout 2h
    xcrun stapler staple "$DMG"
    spctl --assess --type open --context context:primary-signature --verbose=2 "$DMG"
  else
    echo "Signed, but not notarized (APPLE_ID / APPLE_TEAM_ID / APPLE_APP_PASSWORD not set)."
  fi
fi
echo "Built $DMG"
