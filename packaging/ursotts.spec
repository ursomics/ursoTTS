# PyInstaller recipe for the ursoTTS desktop app.
# Build from the project folder:  pyinstaller packaging/ursotts.spec --noconfirm
# (packaging/build_mac.sh and packaging/build_windows.ps1 do this for you.)
import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).parent
VERSION = re.search(r'__version__ = "([^"]+)"', (ROOT / "ursotts" / "__init__.py").read_text()).group(1)
MAC, WIN = sys.platform == "darwin", sys.platform.startswith("win")

datas = [
    (str(ROOT / "ursotts" / "assets"), "ursotts/assets"),
    (str(ROOT / "config.yaml"), "defaults"),
    (str(ROOT / "pronunciations.yaml"), "defaults"),
    (str(ROOT / "scripts"), "defaults/scripts"),
    (str(ROOT / "examples"), "defaults/examples"),
]
binaries, hiddenimports = [], ["ursotts.app", "ursotts.engine", "PySide6.QtWidgets"]

# The voice engine and its helpers ship data files and lazily imported modules,
# so collect them whole. Packages that aren't installed are skipped.
for pkg in ("chatterbox", "perth", "s3tokenizer", "librosa", "conformer", "diffusers",
            "transformers", "safetensors", "huggingface_hub", "tokenizers", "imageio_ffmpeg",
            "pkuseg", "spacy_pkuseg", "sounddevice", "_sounddevice_data"):
    try:
        d, b, h = collect_all(pkg)
        datas += d; binaries += b; hiddenimports += h
    except Exception:
        pass

a = Analysis(
    [str(ROOT / "packaging" / "ursotts_app.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    # the web UI isn't part of the app, and the window is Qt (PySide6), so Tk and the big Qt modules stay out
    excludes=["gradio", "gradio_client", "matplotlib", "IPython", "jupyter", "tkinter",
              "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets", "PySide6.QtNetwork",
              "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.Qt3DCore", "PySide6.QtMultimedia",
              "PySide6.QtPdf", "PySide6.QtDesigner", "PySide6.QtUiTools", "PySide6.QtSql", "PySide6.QtTest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
icon = str(ROOT / "packaging" / "icons" / ("ursoTTS.icns" if MAC else "ursoTTS.ico"))
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="ursoTTS", console=False,
          icon=icon, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="ursoTTS", upx=False)

if MAC:
    app = BUNDLE(
        coll,
        name="ursoTTS.app",
        icon=icon,
        bundle_identifier="com.ursomics.ursotts",
        version=VERSION,
        info_plist={
            "CFBundleName": "ursoTTS",
            "CFBundleDisplayName": "ursoTTS",
            "CFBundleShortVersionString": VERSION,
            "NSHighResolutionCapable": True,
            "NSHumanReadableCopyright": "© 2026 Ursus (@ursomics). MIT license.",
            "NSMicrophoneUsageDescription": "ursoTTS uses the microphone to record your voice sample.",
        },
    )
