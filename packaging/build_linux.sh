#!/usr/bin/env bash
# Build ursoTTS for Linux (x86_64): an AppImage, a .deb package and a .tar.gz folder.
# Run from the project folder:  bash packaging/build_linux.sh
# Needs the Qt system libraries and PortAudio (for recording), once:
#   sudo apt install libxcb-cursor0 libxkbcommon-x11-0 libegl1 libportaudio2
#
# Output: dist/ursoTTS-<version>-linux-x86_64.AppImage  one file, runs on most distributions
#         dist/ursoTTS-<version>-linux-amd64.deb                 installs to /opt/ursotts (Ubuntu, Debian, Mint...)
#         dist/ursoTTS-<version>-linux-x86_64.tar.gz      a plain folder, nothing installed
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

# ---- .tar.gz: the app folder, plus a script that adds a menu entry for this user
TARNAME="ursoTTS-${VERSION}-linux-x86_64"
TARDIR="dist/tar/$TARNAME"
rm -rf dist/tar && mkdir -p "$TARDIR"
cp -R dist/ursoTTS/. "$TARDIR/"
cp ursotts/assets/app/icons/icon_256.png "$TARDIR/ursotts.png"
cat > "$TARDIR/add-to-menu.sh" <<'ADDMENU'
#!/bin/sh
# Adds ursoTTS to your app menu (only for you; no admin password needed).
# Run it again if you move this folder.
HERE="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$HOME/.local/share/applications"
cat > "$HOME/.local/share/applications/ursotts.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=ursoTTS
Comment=Voice-cloned narration in English and Korean
Exec="$HERE/ursoTTS"
Icon=$HERE/ursotts.png
Categories=AudioVideo;Audio;
Terminal=false
DESK
echo "Added ursoTTS to your app menu."
ADDMENU
chmod +x "$TARDIR/add-to-menu.sh" "$TARDIR/ursoTTS"
cat > "$TARDIR/README.txt" <<TXT
ursoTTS ${VERSION} for Linux (x86_64)

Start:        ./ursoTTS   (or double-click ursoTTS in your file manager)
Menu entry:   ./add-to-menu.sh
Uninstall:    delete this folder (and ~/.local/share/applications/ursotts.desktop)
Needs once:   sudo apt install libxcb-cursor0 libxkbcommon-x11-0 libegl1 libportaudio2
Your files:   ~/ursoTTS (settings, voices, scripts, output)
Manual:       https://github.com/ursomics/ursoTTS/blob/main/docs/MANUAL.md
TXT
tar -C dist/tar -czf "dist/${TARNAME}.tar.gz" "$TARNAME"
echo "Built dist/${TARNAME}.tar.gz"

# ---- .deb: /opt/ursotts with a menu entry and an icon (Ubuntu, Debian, Mint, Pop!_OS)
DEB=dist/deb
rm -rf "$DEB" && mkdir -p "$DEB/DEBIAN" "$DEB/opt/ursotts" "$DEB/usr/bin" \
  "$DEB/usr/share/applications" "$DEB/usr/share/icons/hicolor/256x256/apps"
cp -R dist/ursoTTS/. "$DEB/opt/ursotts/"
ln -s /opt/ursotts/ursoTTS "$DEB/usr/bin/ursotts-app"
cp ursotts/assets/app/icons/icon_256.png "$DEB/usr/share/icons/hicolor/256x256/apps/ursotts.png"
cat > "$DEB/usr/share/applications/ursotts.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=ursoTTS
Comment=Voice-cloned narration in English and Korean
Exec=/opt/ursotts/ursoTTS
Icon=ursotts
Categories=AudioVideo;Audio;
Terminal=false
DESK
SIZE_KB=$(du -sk "$DEB" | cut -f1)
cat > "$DEB/DEBIAN/control" <<CTRL
Package: ursotts
Version: ${VERSION}
Section: sound
Priority: optional
Architecture: amd64
Installed-Size: ${SIZE_KB}
Depends: libxcb-cursor0, libxkbcommon-x11-0, libegl1, libportaudio2
Maintainer: Ursomics <ursomics@users.noreply.github.com>
Homepage: https://github.com/ursomics/ursoTTS
Description: Voice-cloned narration in English and Korean
 ursoTTS turns plain-text scripts into narration in your own cloned voice
 (WAV, MP3 and SRT subtitles), with a desktop app in English and Korean.
CTRL
chmod -R u+rwX,go+rX,go-w "$DEB"
dpkg-deb --root-owner-group -Zxz --build "$DEB" "dist/ursoTTS-${VERSION}-linux-amd64.deb"
echo "Built dist/ursoTTS-${VERSION}-linux-amd64.deb"
