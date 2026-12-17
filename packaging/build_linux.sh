#!/usr/bin/env bash
# Build ursoTTS for Linux (x86_64) as a single AppImage file.
# Run from the project folder:  bash packaging/build_linux.sh
# Needs the Qt system libraries and PortAudio (for recording), once:
#   sudo apt install libxcb-cursor0 libxkbcommon-x11-0 libegl1 libportaudio2
#
# Output: dist/ursoTTS-<version>-linux-x86_64.AppImage
# PyTorch comes from its CPU-only index: the CUDA build would make the file
# larger than GitHub's 2 GB limit for release files.
set -euo pipefail
VERSION=$(python3 -c "import re;print(re.search(r'__version__ = \"([^\"]+)\"', open('ursotts/__init__.py').read()).group(1))")
python3 -m pip install --upgrade pip
python3 -m pip install --extra-index-url https://download.pytorch.org/whl/cpu \
  "torch==2.6.0+cpu" "torchaudio==2.6.0+cpu"
python3 -m pip install --extra-index-url https://download.pytorch.org/whl/cpu \
  ".[chatterbox,app]" pyinstaller
pyinstaller packaging/ursotts.spec --noconfirm --clean

# AppDir layout: the PyInstaller folder plus AppRun, a .desktop entry and the icon.
APPDIR=dist/ursoTTS.AppDir
rm -rf "$APPDIR" && mkdir -p "$APPDIR/usr/bin"
cp -R dist/ursoTTS/. "$APPDIR/usr/bin/"
cp ursotts/assets/app/icons/icon_256.png "$APPDIR/ursotts.png"
cat > "$APPDIR/ursotts.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=ursoTTS
Comment=Voice-cloned narration in English and Korean
Exec=ursoTTS
Icon=ursotts
Categories=AudioVideo;Audio;
Terminal=false
EOF
cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/bin/ursoTTS" "$@"
EOF
chmod +x "$APPDIR/AppRun"

TOOL=dist/appimagetool
if [ ! -x "$TOOL" ]; then
  curl -fsSL -o "$TOOL" https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage
  chmod +x "$TOOL"
fi
OUT="dist/ursoTTS-${VERSION}-linux-x86_64.AppImage"
ARCH=x86_64 "$TOOL" --appimage-extract-and-run "$APPDIR" "$OUT"
echo "Built $OUT"
