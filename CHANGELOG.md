# Changelog

## 1.1.2 (2026-12-18)

### Installers
- **New Mac installer window:** the U-bear mark and the ursoTTS wordmark on cream, with a coral arrow from the app to Applications, sized so everything fits in one window without scrolling.
- The Linux .deb is now named `ursoTTS-<version>-linux-amd64.deb`, so all three Linux downloads sit together on the release page.

### Web UI
- **New layout, like the desktop app:** a sidebar with the three steps (Speak, Pronunciation, Batch), a coral button that runs the open page, card-style pages, and switches for text size, **Light / Auto / Dark** theme and the interface language (**EN ⇄ 한국어**). The page remembers these choices in your browser.

### Docs
- New web UI screenshots in the README and manual (Korean-interface ones in the Korean docs).
- The Mac Open Anyway steps are gone now that the Mac apps are signed and notarized.

## 1.1.1 (2026-12-17)

### Installers
- Two more Linux downloads next to the AppImage: a **.deb** package for Ubuntu, Debian, Mint and Pop!_OS (installs to /opt/ursotts with an app-menu icon and the libraries it needs) and a **.tar.gz** folder that needs no installation (with `add-to-menu.sh`).
- Release builds: Apple Silicon builds on `macos-15`, the Intel Mac build pins numba/llvmlite to versions with Intel wheels, and the disk-image step retries when the build machine reports "Resource busy".

### Docs
- README and manual (English and Korean): the three Linux downloads and how to install each; Korean-interface screenshots in the Korean docs.

## 1.1.0 (2026-12-17)

### Desktop app
- **Rebuilt with PySide6 (Qt)** instead of Tkinter: sharper text and icons on Retina screens, native menus (Settings, About and Quit in the ursoTTS menu on a Mac), scrollable sidebars, and themes and text size that change instantly. The `all` extra installs it; `pip install -e ".[app]"` adds just the desktop app.
- **New layout, shared with the other urso tools (ursoUMAP style):** a sidebar with numbered steps (Speak, Pronunciation, Batch) and a gray status line under each, a coral button that runs the open page, Claude Code under TOOLS, card-style pages, and the Output log in a resizable bottom panel.
- **Interface language switch:** **EN ⇄ 한국어** at the bottom of the sidebar, or ⌘L / Ctrl+L. Every menu, button and message changes between English and Korean; your script, settings and the loaded voice model stay as they are.
- One-click switches for **text size** (small, normal, large) and **theme** (Light, Auto, Dark); Auto follows the computer's setting. View menu: Appearance, Language, Bigger / Smaller / Default text size.
- New U-bear look: app icon for the window, Dock and taskbar, splash screen and About box (now with the version and copyright).
- Linux: plays audio with paplay or pw-play when ffplay isn't installed, and explains how to install PortAudio for recording.

### Web UI
- New U-bear header, favicon and footer mark; the header adapts to light and dark mode.

### Docs
- README and manual (English and Korean): four installers, Mac first open without Open Anyway, Linux AppImage steps, the new layout with the text size, theme and EN ⇄ KO switches, new screenshots, and U-bear images.

### Installers
- Four installers per release: Mac Apple Silicon (`mac-arm64.dmg`), Mac Intel (`mac-intel.dmg`), Windows (`windows-setup.exe`) and Linux (`linux-x86_64.AppImage`).
- Mac builds are code-signed with a Developer ID and notarized by Apple when the signing secrets are set, so they open without the Privacy & Security step.
- Voice recording now works in the installed apps (`sounddevice` was missing from the builds).
- The installers contain the PySide6 app; Qt framework bundles are signed for notarization.

### Fixes
- Installing with `pip install -e ".[all]"` no longer falls back to an old Chatterbox that needs `pkuseg` (which fails to build on Python 3.13); Chatterbox 0.1.7 or newer is now required.
- Progress output from the voice model now updates one line in the OUTPUT panel instead of piling up.
- Converting a voice sample can no longer hang waiting for ffmpeg, and a cut-off conversion is redone instead of reused.

## 1.0.0
- Desktop app (VS Code-style), web UI and CLI; English and Korean narration with voice cloning; installers for Mac (Apple Silicon) and Windows.
