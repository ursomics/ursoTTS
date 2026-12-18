# Building the ursoTTS installers

This folder turns the desktop app (PySide6 / Qt) into installers:

| File | What it does |
|---|---|
| `ursotts_app.py` | Entry point of the installed app; creates `~/ursoTTS` (settings, voices, scripts, output) on first launch |
| `ursotts.spec` | PyInstaller recipe (assets, defaults, icons, voice-engine packages) |
| `build_mac.sh` | Builds `ursoTTS.app` and a `.dmg` on a Mac: `mac-arm64` on Apple Silicon, `mac-intel` on Intel. Signs and notarizes when the signing settings are present |
| `entitlements.plist` | Permissions the signed Mac app needs (Python/PyTorch native code, microphone) |
| `build_windows.ps1` + `ursotts.iss` | Builds `ursoTTS-<version>-windows-setup.exe` on Windows (needs Inno Setup 6) |
| `build_linux.sh` | Builds the Linux downloads on Linux: `ursoTTS-<version>-linux-x86_64.AppImage`, `ursoTTS-<version>-linux-amd64.deb` and `ursoTTS-<version>-linux-x86_64.tar.gz` |
| `icons/` | `ursoTTS.icns` (macOS), `ursoTTS.ico` (Windows) and `ursoTTS_1024.png`, from the brand kit |

## Easiest: let GitHub build them

1. Update `__version__` in `ursotts/__init__.py` and `version` in `pyproject.toml`, and write the release notes in `packaging/release_notes/v<version>.md` (for example `v1.1.1.md`).
2. Commit, push, then push a tag with the same version: `git tag v1.1.1 && git push origin v1.1.1`.
3. The **release** workflow (`.github/workflows/release.yml`) builds the four files (about 30–90 minutes; Mac notarization adds 5–30 minutes). The Mac builds must be signed and notarized: without the signing secrets (below) the tag build stops. Only when all four builds succeed does it publish the GitHub Release, with the notes and these files:

| File | For |
|---|---|
| `ursoTTS-<version>-mac-arm64.dmg` | Mac with Apple Silicon (M1 and later) |
| `ursoTTS-<version>-mac-intel.dmg` | Mac with an Intel processor |
| `ursoTTS-<version>-windows-setup.exe` | Windows 10/11, 64-bit |
| `ursoTTS-<version>-linux-x86_64.AppImage` | Linux, 64-bit, one file (Ubuntu 22.04 or newer and similar) |
| `ursoTTS-<version>-linux-amd64.deb` | Linux, 64-bit: Ubuntu, Debian, Mint, Pop!_OS (installs to /opt/ursotts) |
| `ursoTTS-<version>-linux-x86_64.tar.gz` | Linux, 64-bit: a plain folder |

If a build fails, nothing is published: fix it, delete the tag (`git push --delete origin v1.1.1 && git tag -d v1.1.1`) and push it again. You can also run the workflow by hand from the **Actions** tab for a test build; the files are then kept as workflow artifacts and no release is made.

## Signing and notarizing the Mac app (one-time setup)

With an Apple Developer account, the Mac builds can be signed with your **Developer ID** and **notarized** by Apple. Then the app opens with a normal double-click, without the Privacy & Security → Open Anyway step.

GitHub needs five **secrets**. You enter them yourself on GitHub; they are encrypted there and never appear in the code or the build logs. Don't paste them into a chat or a file in the project.

### 1. Make a "Developer ID Application" certificate

Skip this step if you already have one (Keychain Access → **login** → **My Certificates** shows "Developer ID Application: …").

1. Open **Xcode** → **Settings…** → **Accounts**. Add your Apple ID if it isn't listed.
2. Select your team, then click **Manage Certificates…**.
3. Click **+** (bottom left) → **Developer ID Application**. Only the account holder of the team can create this certificate.

### 2. Export it as a .p12 file

1. Open **Keychain Access** (in Applications → Utilities).
2. In the sidebar choose **login**, then the **My Certificates** tab.
3. Right-click **Developer ID Application: …** → **Export…**.
4. Save it on your Desktop as `ursotts_cert.p12`, format **Personal Information Exchange (.p12)**.
5. Choose a password for the file and write it down. This is your `MACOS_CERTIFICATE_PASSWORD`.

### 3. Copy the certificate as text

GitHub secrets are text, so the file is converted to text (base64). Paste this into Terminal and press Return; it copies the text to your clipboard:

```bash
base64 -i ~/Desktop/ursotts_cert.p12 | pbcopy
```

Keep it on the clipboard for step 6 (`MACOS_CERTIFICATE`).

### 4. Make an app-specific password

1. Go to **account.apple.com** and sign in.
2. **Sign-In and Security** → **App-Specific Passwords** → **+**.
3. Name it `ursoTTS notarization` and copy the password it shows (`xxxx-xxxx-xxxx-xxxx`). This is your `APPLE_APP_PASSWORD`.

### 5. Find your Team ID

Go to **developer.apple.com/account** → **Membership details**. The **Team ID** is 10 letters and numbers. This is your `APPLE_TEAM_ID`.

### 6. Add the five secrets on GitHub

On github.com/ursomics/ursotts: **Settings** → **Secrets and variables** → **Actions** → **New repository secret**. Add each one (name exactly as written):

| Name | Value |
|---|---|
| `MACOS_CERTIFICATE` | the text from step 3 (paste with ⌘V) |
| `MACOS_CERTIFICATE_PASSWORD` | the .p12 password from step 2 |
| `APPLE_ID` | your Apple ID email |
| `APPLE_TEAM_ID` | the Team ID from step 5 |
| `APPLE_APP_PASSWORD` | the app-specific password from step 4 |

Then delete `ursotts_cert.p12` from your Desktop (the certificate stays in your keychain).

The next release (or a manual run from the Actions tab) builds signed, notarized Mac apps. To check one after installing:

```bash
spctl --assess --verbose /Applications/ursoTTS.app
```

It should say `accepted` and `source=Notarized Developer ID`.

## Build on your own computer

Mac (signs too if `MAC_SIGN_IDENTITY` and the `APPLE_*` variables are set in that Terminal):

```bash
cd ~/Projects/ursotts
bash packaging/build_mac.sh
```

Windows (PowerShell):

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
```

Linux:

```bash
sudo apt install libxcb-cursor0 libxkbcommon-x11-0 libegl1 libportaudio2
bash packaging/build_linux.sh
```

## Notes

- The installers bundle PyTorch and Chatterbox, so they are large (about 1–3 GB). The voice model itself downloads on first use.
- **Windows** builds aren't signed (that needs a separate Windows code-signing certificate), so Windows SmartScreen asks once: **More info → Run anyway**.
- **Mac Intel:** PyTorch's last Intel Mac release is 2.2.2, while Chatterbox asks for 2.6.0. The Intel build installs Chatterbox with PyTorch 2.2.2 instead. It runs on the CPU and is slower than Apple Silicon. Test it on an Intel Mac before you announce it.
- **Linux** uses the CPU version of PyTorch (the CUDA version would make the AppImage larger than GitHub's 2 GB limit). To run it: `chmod +x ursoTTS-*.AppImage`, then double-click it or run `./ursoTTS-<version>-linux-x86_64.AppImage`. If it says FUSE is missing, install `libfuse2` (Ubuntu: `sudo apt install libfuse2`). Recording needs PortAudio (`sudo apt install libportaudio2`).
- The Windows build uses the CPU version of PyTorch from PyPI; an NVIDIA GPU build would need the CUDA wheels.
- MP3 export uses the ffmpeg binary from `imageio-ffmpeg`, which is included.
- In the installed app the Claude Code view is Ask-only (`FROZEN` in `app.py`).
