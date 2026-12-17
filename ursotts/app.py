"""ursoTTS desktop app (PySide6 / Qt) for macOS, Windows and Linux. Same layout as ursoUMAP.

Run:  ursotts app      (needs:  pip install -e ".[all]")

Layout: a sidebar with the logo, the pages (1 Speak, 2 Pronunciation, 3 Batch, and the
Claude Code tool), a coral button that runs the open page, and switches for text size,
Light / Auto / Dark and the language (EN / KO). Each page is a scrollable column of
rounded cards; the Output log sits under it. The same pipeline as the web UI and the
command line runs in a background thread.

Language: every visible text goes through T(), which returns the Korean version from
ursotts/i18n.py when the language is Korean. Switching language rebuilds the window in
place and keeps the script, settings and the loaded voice model.
"""
from __future__ import annotations

import contextlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path

import yaml
from PySide6.QtCore import QEvent, QProcess, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (QAction, QColor, QFont, QFontDatabase, QFontMetrics, QGuiApplication, QIcon,
                           QKeySequence, QPainter, QPainterPath, QPalette, QPen, QPixmap, QSyntaxHighlighter,
                           QTextCharFormat, QTextCursor)
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame,
                               QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
                               QRadioButton, QScrollArea, QSlider, QSplashScreen, QSplitter, QSplitterHandle,
                               QStackedWidget, QStatusBar, QStyle, QStyledItemDelegate, QStyleFactory, QTabWidget,
                               QTextEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from . import __version__, audio
from .i18n import KO
from .pipeline import Synthesizer, missing_voices, plan_batch, process_file, run_batch
from .shared import (AUDIO_EXTS, CORAL, DEEP_CORAL, LANGS, MAX_CANDIDATES, UserError,
                     prepare_sample, suggest_spellings, upsert_pronunciation)
from .text import Speech, render_say

MAC, WIN = sys.platform == "darwin", sys.platform.startswith("win")
FROZEN = getattr(sys, "frozen", False)   # True in the installed .app / .exe / AppImage
ACCENT, ACCENT_HOVER, ACCENT_OFF = CORAL, "#E58C6E", "#8A5A49"
ASSETS = Path(__file__).parent / "assets" / "app"
FONTS_DIR = Path(__file__).parent / "assets" / "fonts"
LAYOUT_FILE = Path.home() / ".config" / "ursotts" / "app.json"
MANUAL_URL = "https://github.com/ursomics/ursotts/blob/main/docs/MANUAL.md"
MANUAL_KO_URL = "https://github.com/ursomics/ursotts/blob/main/docs/MANUAL.ko.md"
RESTART_ARGS: list[str] = []          # set by launch() so Restart keeps options like --engine
MOD = "⌘" if MAC else "Ctrl+"
SANS = "Poppins"
MONO = "Menlo"
PROGRESS_RE = re.compile(r"\|\s*(\d+)/\d+\s*\[[^,\]]*(?:,\s*([\d.]+)\s*it/s)?")
SAMPLE_SCRIPT = ("# Paste or type your narration here. Lines starting with # are not spoken.\n"
                 "@lang auto\nWelcome to Ursomics. Today we analyze scRNA-seq data.\n\n"
                 "안녕하세요, Ursomics입니다. [pause 1] 오늘은 DNA 분석을 해 보겠습니다.\n")
# the pages: numbered steps that make narration, then the tools
STEPS = [("speak", 1, "Speak", "Script → WAV, MP3 and subtitles"),
         ("pron", 2, "Pronunciation", "Compare spellings by ear"),
         ("batch", 3, "Batch", "A whole folder of scripts")]
TOOLS = [("claude", "✻", "Claude Code", "Change the app by asking")]
RUN_LABEL = {"speak": "Generate narration", "pron": "Listen to all", "batch": "Render all scripts",
             "claude": "Send to Claude"}

LANG = {"code": "en"}


def T(text: str) -> str:
    """The text in the current interface language (English is the key)."""
    return KO.get(text, text) if LANG["code"] == "ko" else text


# ------------------------------------------------------------------------------------------- appearance (as ursoUMAP)
def dark_palette():
    p = QPalette()
    for role, col in ((QPalette.Window, "#1c1c1c"), (QPalette.WindowText, "#e6e6e6"), (QPalette.Base, "#262626"),
                      (QPalette.AlternateBase, "#2c2c2c"), (QPalette.ToolTipBase, "#2b2b2b"), (QPalette.ToolTipText, "#e6e6e6"),
                      (QPalette.Text, "#e6e6e6"), (QPalette.Button, "#2d2d2d"), (QPalette.ButtonText, "#e6e6e6"),
                      (QPalette.BrightText, "#ffffff"), (QPalette.Highlight, "#7a4434"), (QPalette.HighlightedText, "#ffffff"),
                      (QPalette.Link, ACCENT), (QPalette.PlaceholderText, "#7d7d7d"), (QPalette.Mid, "#3a3a3a"),
                      (QPalette.Midlight, "#333333"), (QPalette.Dark, "#141414"), (QPalette.Light, "#3a3a3a")):
        p.setColor(role, QColor(col))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, QColor("#6b6b6b"))
    return p


def light_palette(style):
    p = style.standardPalette()
    p.setColor(QPalette.Highlight, QColor("#F0C9B8"))
    p.setColor(QPalette.HighlightedText, QColor("#1B1B1B"))
    p.setColor(QPalette.Link, QColor(DEEP_CORAL))
    return p


def apply_appearance(app, mode):
    """mode: "light", "dark" or "system" (follow the computer)."""
    hints = app.styleHints()
    if hasattr(hints, "setColorScheme"):
        hints.setColorScheme({"dark": Qt.ColorScheme.Dark, "light": Qt.ColorScheme.Light}.get(mode, Qt.ColorScheme.Unknown))
    if not (MAC or WIN):
        app.setStyle(QStyleFactory.create("Fusion"))
        dark = mode == "dark" or (mode == "system" and hasattr(hints, "colorScheme")
                                  and hints.colorScheme() == Qt.ColorScheme.Dark)
        app.setPalette(dark_palette() if dark else light_palette(app.style()))


def is_dark() -> bool:
    return QApplication.palette().color(QPalette.WindowText).lightness() > 128


def indicator_images(folder: Path) -> dict:
    """Check mark, radio dot and drop-down arrow as small images for the style sheet (drawn at 2x)."""
    folder.mkdir(parents=True, exist_ok=True)
    out = {}

    def draw(name, fn, size=32):
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        fn(p)
        p.end()
        f = folder / f"{name}.png"
        pm.save(str(f))
        out[name] = f.as_posix()

    def check(p):
        pen = QPen(QColor("#ffffff"), 4.4)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        path = QPainterPath()
        path.moveTo(7, 16.5)
        path.lineTo(13, 22.5)
        path.lineTo(25, 9)
        p.drawPath(path)

    def dot(p):
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(ACCENT))
        p.drawEllipse(8, 8, 16, 16)

    def chevron(p):
        pen = QPen(QColor("#9a9a9a"), 3.4)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        path = QPainterPath()
        path.moveTo(8, 12)
        path.lineTo(16, 20)
        path.lineTo(24, 12)
        p.drawPath(path)

    draw("check", check)
    draw("dot", dot)
    draw("chevron", chevron)
    return out


def default_font_size() -> float:
    sys_pt = QFontDatabase.systemFont(QFontDatabase.GeneralFont).pointSizeF()
    return round((sys_pt if sys_pt > 0 else 13.0) + 1, 1)


def scaled(w, k, bold=None):
    """Text k times the base size; it follows the text-size switch."""
    w.setProperty("fscale", k)
    if bold is not None:
        w.setProperty("fbold", bold)
    f = QFont(QApplication.font())
    f.setPointSizeF(QApplication.font().pointSizeF() * k)
    if bold:
        f.setWeight(QFont.DemiBold)
    w.setFont(f)
    return w


def h1(t):
    return scaled(QLabel(t), 1.75, True)


def h2(t):
    return scaled(QLabel(t), 1.2, True)


def dim(text, wrap=True):
    lab = QLabel(text)
    lab.setWordWrap(wrap)
    lab.setObjectName("dim")
    return lab


def group_label(text):
    lab = QLabel(text)
    lab.setObjectName("group")
    return scaled(lab, 0.8)


def card(title=None, desc=None):
    box = QFrame()
    box.setObjectName("card")
    v = QVBoxLayout(box)
    v.setContentsMargins(20, 16, 20, 18)
    v.setSpacing(8)
    if title:
        v.addWidget(h2(title))
    if desc:
        v.addWidget(dim(desc))
    return box, v


def button(text, slot, primary=False):
    b = QPushButton(text)
    if primary:
        b.setObjectName("primary")
    b.setCursor(Qt.PointingHandCursor)
    b.clicked.connect(lambda _c=False: slot())
    return b


def row(*widgets, stretch=True, spacing=8):
    """A row of widgets; None adds flexible space. stretch=True also packs them to the left."""
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(spacing)
    for x in widgets:
        if x is None:
            lay.addStretch(1)
        else:
            lay.addWidget(x)
    if stretch:
        lay.addStretch(1)
    return w


def field(label_text, widget):
    """A small label above a control."""
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(4)
    v.addWidget(scaled(QLabel(label_text), 0.92, True))
    v.addWidget(widget)
    return w


def short(path) -> str:
    """Show paths inside the home folder as ~/…"""
    p, home = str(path), str(Path.home())
    return "~" + p[len(home):] if p == home or p.startswith(home + os.sep) else p


def as_path(text: str) -> Path:
    return Path(text.strip()).expanduser()


def info(parent, title, text):
    QMessageBox.information(parent, title, text)


def error(parent, title, text):
    QMessageBox.critical(parent, title, text)


def ask(parent, title, text, default_yes=True) -> bool:
    default = QMessageBox.Yes if default_yes else QMessageBox.No
    return QMessageBox.question(parent, title, text, QMessageBox.Yes | QMessageBox.No, default) == QMessageBox.Yes


def reveal(path: Path):
    """Show a file or folder in Finder / Explorer / the file manager."""
    path = Path(path)
    if MAC:
        subprocess.Popen(["open", "-R", str(path)] if path.is_file() else ["open", str(path)])
    elif WIN:
        subprocess.Popen(["explorer", "/select,", str(path)] if path.is_file() else ["explorer", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path if path.is_dir() else path.parent)])


# ------------------------------------------------------------------------------------------- helpers
class QueueWriter:
    """Sends print() output from the worker thread to the Output log.
    Progress bars (tqdm) redraw one line with "\\r"; those become one live line."""

    def __init__(self, q: queue.Queue):
        self.q = q
        self.buf = ""

    def write(self, s):
        if not s:
            return
        self.buf += s
        while True:
            cut = min([i for i in (self.buf.find("\r"), self.buf.find("\n")) if i != -1], default=-1)
            if cut == -1:
                break
            piece, sep, self.buf = self.buf[:cut], self.buf[cut], self.buf[cut + 1:]
            if sep == "\r" or PROGRESS_RE.search(piece):
                if piece.strip():
                    self.q.put(("live", piece))
            else:
                self.q.put(("log", piece + "\n"))

    def flush(self):
        """Progress bars flush after every update: show the unfinished line as the live line."""
        if PROGRESS_RE.search(self.buf):
            self.q.put(("live", self.buf))

    def close(self):
        if self.buf.strip():
            self.q.put(("live", self.buf) if PROGRESS_RE.search(self.buf) else ("log", self.buf + "\n"))
        self.buf = ""


class Player:
    """Plays audio with the system player (afplay on macOS)."""

    def __init__(self):
        self.proc = None

    def command(self, path: str):
        if MAC:
            return ["afplay", path]
        for tool, args in (("ffplay", ["-nodisp", "-autoexit", "-loglevel", "quiet"]), ("paplay", []),
                           ("pw-play", []), ("aplay", ["-q"])):
            if shutil.which(tool):
                return [tool, *args, path]
        return None

    def play(self, path: str, wait: bool = False):
        self.stop()
        if WIN:
            wav = Path(path).with_suffix(".wav")   # Windows' built-in player handles WAV and can be stopped
            if wav.exists():
                import winsound
                winsound.PlaySound(str(wav), winsound.SND_FILENAME | (0 if wait else winsound.SND_ASYNC))
                self.winsound = True
                return
        cmd = self.command(path)
        if cmd is None:
            if WIN:
                os.startfile(path)  # noqa: S606 - opens the default player
            return
        self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if wait:
            self.proc.wait()

    def stop(self):
        if getattr(self, "winsound", False):
            import winsound
            winsound.PlaySound(None, 0)
            self.winsound = False
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
        self.proc = None


class GripHandle(QSplitterHandle):
    """A thin line with a grip in the middle; coral while hovered or dragged."""

    def __init__(self, o, parent):
        super().__init__(o, parent)
        self.setMouseTracking(True)
        self.hot = False
        self.setCursor(Qt.SplitHCursor if o == Qt.Horizontal else Qt.SplitVCursor)

    def enterEvent(self, e):
        self.hot = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.hot = False
        self.update()
        super().leaveEvent(e)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        line = QColor(ACCENT) if self.hot else QColor("#4a4a4a" if is_dark() else "#d8d0c6")
        grip = QColor(ACCENT) if self.hot else QColor("#8a8a8a" if is_dark() else "#a39b90")
        p.setPen(Qt.NoPen)
        if self.orientation() == Qt.Horizontal:
            p.fillRect(QRectF(w / 2 - 0.5, 0, 1, h), line)
            p.setBrush(grip)
            p.drawRoundedRect(QRectF(w / 2 - 3, h / 2 - 22, 6, 44), 3, 3)
        else:
            p.fillRect(QRectF(0, h / 2 - 0.5, w, 1), line)
            p.setBrush(grip)
            p.drawRoundedRect(QRectF(w / 2 - 22, h / 2 - 3, 44, 6), 3, 3)


class GripSplitter(QSplitter):
    def createHandle(self):
        return GripHandle(self.orientation(), self)


NAV_TITLE, NAV_SUB, NAV_STATE, NAV_MARK = Qt.UserRole + 1, Qt.UserRole + 2, Qt.UserRole + 3, Qt.UserRole + 4


class NavDelegate(QStyledItemDelegate):
    """Sidebar item as in ursoUMAP: a circle (coral when open, green when done), bold title, gray subtitle."""
    PAD, GAP = 10, 12

    @staticmethod
    def _colors():
        dark = is_dark()
        return dict(chip=QColor("#2d2d30" if dark else "#efe7dc"), line=QColor("#4a4a4a" if dark else "#d6d0c6"),
                    bg=QColor("#1e1e1e" if dark else "#f8f5f0"), mute=QColor("#9d9d9d" if dark else "#6b7280"),
                    ink=QColor("#e6e6e6" if dark else "#1f2328"), ok=QColor("#2e9e5b"))

    @staticmethod
    def _fonts(opt):
        f = QFont(opt.font)
        tf = QFont(f)
        tf.setWeight(QFont.DemiBold)
        sf = QFont(f)
        sf.setPointSizeF(f.pointSizeF() * 0.86)
        nf = QFont(f)
        nf.setPointSizeF(f.pointSizeF() * 0.78)
        nf.setWeight(QFont.Bold)
        return tf, sf, nf

    def _geom(self, opt, width):
        tf, _sf, _nf = self._fonts(opt)
        d = int(QFontMetrics(tf).height() * 1.45)
        return d, max(40, width - 2 * self.PAD - d - self.GAP)

    def sizeHint(self, opt, idx):
        tf, sf, _ = self._fonts(opt)
        lw = self.parent()
        w = (lw.viewport().width() if lw is not None and lw.viewport().width() > 50 else 0) or opt.rect.width() or 260
        d, tw = self._geom(opt, w)
        th = QFontMetrics(tf).boundingRect(QRect(0, 0, tw, 10000), Qt.TextWordWrap, idx.data(NAV_TITLE) or "").height()
        sh = QFontMetrics(sf).boundingRect(QRect(0, 0, tw, 10000), Qt.TextWordWrap, idx.data(NAV_SUB) or "").height()
        return QSize(w, max(d, th + 2 + sh) + 2 * self.PAD)

    def paint(self, p, opt, idx):
        c = self._colors()
        tf, sf, nf = self._fonts(opt)
        r = opt.rect.adjusted(0, 1, 0, -1)
        sel = bool(opt.state & QStyle.State_Selected)
        hov = bool(opt.state & QStyle.State_MouseOver)
        state = idx.data(NAV_STATE) or ""
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        if sel or hov:
            p.setPen(Qt.NoPen)
            p.setBrush(c["chip"])
            p.drawRoundedRect(QRectF(r), 10, 10)
        d, tw = self._geom(opt, r.width())
        circ = QRectF(r.left() + self.PAD, r.center().y() - d / 2, d, d)
        fill, edge, num = ((QColor(ACCENT), QColor(ACCENT), QColor("#ffffff")) if sel else
                           (c["ok"], c["ok"], QColor("#ffffff")) if state == "done" else (c["bg"], c["line"], c["mute"]))
        pen = p.pen()
        pen.setColor(edge)
        pen.setWidthF(1.5)
        p.setPen(pen)
        p.setBrush(fill)
        p.drawEllipse(circ)
        p.setFont(nf)
        p.setPen(num)
        p.drawText(circ, Qt.AlignCenter, str(idx.data(NAV_MARK) or ""))
        x = int(circ.right()) + self.GAP
        title, sub = idx.data(NAV_TITLE) or "", idx.data(NAV_SUB) or ""
        th = QFontMetrics(tf).boundingRect(QRect(0, 0, tw, 10000), Qt.TextWordWrap, title).height()
        sh = QFontMetrics(sf).boundingRect(QRect(0, 0, tw, 10000), Qt.TextWordWrap, sub).height()
        y = r.center().y() - (th + 2 + sh) // 2
        p.setFont(tf)
        p.setPen(c["ink"])
        p.drawText(QRect(x, y, tw, th), Qt.TextWordWrap, title)
        p.setFont(sf)
        p.setPen(c["mute"])
        p.drawText(QRect(x, y + th + 2, tw, sh), Qt.TextWordWrap, sub)
        p.restore()


class LineNumbers(QWidget):
    def __init__(self, editor: "ScriptEditor"):
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self):
        return QSize(self.editor.gutter_width(), 0)

    def paintEvent(self, event):
        ed = self.editor
        p = QPainter(self)
        p.fillRect(event.rect(), ed.palette().color(QPalette.Base))
        p.setPen(QColor("#858585" if is_dark() else "#9a948a"))
        p.setFont(ed.font())
        block = ed.firstVisibleBlock()
        top = round(ed.blockBoundingGeometry(block).translated(ed.contentOffset()).top())
        h = ed.fontMetrics().height()
        while block.isValid() and top <= event.rect().bottom():
            bottom = top + round(ed.blockBoundingRect(block).height())
            if block.isVisible() and bottom >= event.rect().top():
                p.drawText(0, top, self.width() - 10, h, Qt.AlignRight, str(block.blockNumber() + 1))
            block, top = block.next(), bottom
        p.end()


class ScriptEditor(QPlainTextEdit):
    """Script editor with line numbers (a wrapped line keeps one number)."""

    def __init__(self):
        super().__init__()
        self.setObjectName("script")
        self.numbers = LineNumbers(self)
        self.blockCountChanged.connect(lambda _n: self._margins())
        self.updateRequest.connect(self._scroll_numbers)
        self._margins()

    def gutter_width(self) -> int:
        return 18 + self.fontMetrics().horizontalAdvance("9") * max(2, len(str(self.blockCount())))

    def _margins(self):
        self.setViewportMargins(self.gutter_width(), 0, 0, 0)

    def _scroll_numbers(self, rect, dy):
        if dy:
            self.numbers.scroll(0, dy)
        else:
            self.numbers.update(0, rect.y(), self.numbers.width(), rect.height())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        cr = self.contentsRect()
        self.numbers.setGeometry(QRect(cr.left(), cr.top(), self.gutter_width(), cr.height()))

    def refresh(self):
        self._margins()
        self.numbers.update()


class ScriptHighlighter(QSyntaxHighlighter):
    """Notes (#), @lang lines and [pause N] tags in color."""

    @staticmethod
    def _fmt(light, dark):
        f = QTextCharFormat()
        f.setForeground(QColor(dark if is_dark() else light))
        return f

    def highlightBlock(self, text):
        s = text.lstrip()
        if s.startswith("#"):
            self.setFormat(0, len(text), self._fmt("#2E7D32", "#6A9955"))
            return
        if s.startswith("@lang"):
            self.setFormat(0, len(text), self._fmt("#9C27B0", "#C586C0"))
        for m in re.finditer(r"\[pause[^\]]*\]", text):
            self.setFormat(m.start(), m.end() - m.start(), self._fmt(DEEP_CORAL, "#E8A285"))


class VoiceRecorder(QDialog):
    """Record / Stop with a timer and level meter, Play, then keep it as a voice."""
    MAX_SECONDS, MIN_SECONDS, RATE = 30, 3, 44100

    def __init__(self, app: "App", sd):
        super().__init__(app)
        self.app, self.sd = app, sd
        self.frames, self.level, self.stream, self.started, self.wav = [], 0.0, None, None, None
        self.setWindowTitle(T("Record a voice sample"))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(10)
        lay.addWidget(QLabel(T("Speak naturally for 10–30 seconds, in the style of your videos.")))
        lay.addWidget(dim(T("A quiet room, one speaker, a steady distance from the microphone.")))
        self.timer_label = scaled(QLabel("0.0 s"), 2.2, True)
        self.timer_label.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.timer_label)
        self.meter = QProgressBar()
        self.meter.setObjectName("meter")
        self.meter.setRange(0, 1000)
        self.meter.setTextVisible(False)
        self.meter.setFixedWidth(380)
        lay.addWidget(self.meter, alignment=Qt.AlignCenter)
        self.hint = dim(T("Press Record when you're ready."))
        self.hint.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.hint)
        self.rec_btn = button(T("● Record"), self.toggle, primary=True)
        lay.addWidget(row(None, self.rec_btn, button(T("▶ Play"), self.play), stretch=True), alignment=Qt.AlignCenter)
        self.name = QLineEdit("my_voice_new")
        lay.addSpacing(6)
        lay.addWidget(row(QLabel(T("Keep as")), self.name, button(T("Save to my voices"), self.save, primary=True),
                          stretch=False))
        self.tick = QTimer(self)
        self.tick.timeout.connect(self._tick)

    def toggle(self):
        self.start() if self.stream is None else self.stop()

    def start(self):
        self.app.player.stop()
        self.frames, self.wav = [], None
        try:
            self.stream = self.sd.InputStream(samplerate=self.RATE, channels=1, dtype="float32", callback=self._callback)
            self.stream.start()
        except Exception as e:
            self.stream = None
            error(self, T("Record a voice sample"), T("Could not start recording:") + f"\n{e}")
            return
        self.started = time.time()
        self.rec_btn.setText(T("■ Stop"))
        self.hint.setText(T("Recording… press Stop when you're done (it stops by itself at 30 s)."))
        self.tick.start(60)

    def _callback(self, indata, frames, time_info, status):
        self.frames.append(indata.copy())
        self.level = float(abs(indata).max()) if len(indata) else 0.0

    def _tick(self):
        if self.stream is None:
            return
        secs = time.time() - self.started
        self.timer_label.setText(f"{secs:.1f} s")
        loud = self.level >= 0.95
        if self.meter.property("loud") != loud:
            self.meter.setProperty("loud", loud)
            self.meter.style().unpolish(self.meter)
            self.meter.style().polish(self.meter)
        self.meter.setValue(int(1000 * min(1.0, self.level * 1.4)))
        if secs >= self.MAX_SECONDS:
            self.stop()

    def stop(self):
        if self.stream is None:
            return
        self.tick.stop()
        try:
            self.stream.stop()
            self.stream.close()
        finally:
            self.stream = None
        self.rec_btn.setText(T("● Record again"))
        self.meter.setValue(0)
        import numpy as np
        data = np.concatenate(self.frames)[:, 0] if self.frames else np.zeros(0, dtype="float32")
        secs = len(data) / self.RATE
        self.timer_label.setText(f"{secs:.1f} s")
        if secs < self.MIN_SECONDS:
            self.hint.setText(T("That was only {secs} s. Record at least {min} s (10–30 s is best).").format(
                secs=f"{secs:.1f}", min=self.MIN_SECONDS))
            return
        tmp = self.app.out_root / "app" / "samples"
        tmp.mkdir(parents=True, exist_ok=True)
        self.wav = tmp / time.strftime("recording_%Y%m%d_%H%M%S.wav")
        audio.write_wav(self.wav, data, self.RATE)
        quiet = float(abs(data).max()) < 0.05
        self.hint.setText((T("Very quiet: move closer to the microphone and record again.") + " " if quiet else "")
                          + T("Press Play to listen, then Save to my voices."))

    def play(self):
        if self.wav:
            self.app.player.play(str(self.wav))

    def save(self):
        if self.stream is not None:
            self.stop()
        if not self.wav:
            info(self, T("Record a voice sample"), T("Record a sample first."))
            return
        if self.app.keep_voice(self.wav, self.name.text()):
            self.close()

    def closeEvent(self, e):
        if self.stream is not None:
            self.tick.stop()
            with contextlib.suppress(Exception):
                self.stream.stop()
                self.stream.close()
            self.stream = None
        self.app.player.stop()
        super().closeEvent(e)


# ------------------------------------------------------------------------------------------- the window
class App(QMainWindow):
    def __init__(self, cfg: dict):
        super().__init__()
        self.cfg = cfg
        self.out_root = Path(cfg.get("ui_output", "output"))
        self.project = Path.cwd()
        configured = cfg["voices"] or {}
        self.voices_dir = (Path(next(iter(configured.values()))).parent if configured else self.project / "voices")
        self.synth: Synthesizer | None = None
        self.script_path: Path | None = None
        self.saved_text = ""
        self.busy = False
        self.view = None
        self.q: queue.Queue = queue.Queue()
        self.player = Player()
        self.layout_data = self._load_layout()
        LANG["code"] = self.layout_data.get("lang") if self.layout_data.get("lang") in ("en", "ko") else "en"
        self.appearance = self.layout_data.get("appearance", "system")
        self._img_dir = Path(tempfile.mkdtemp(prefix="ursotts-ui-"))
        self._live = False
        self.cc_proc: QProcess | None = None
        self.cc_buffer = ""
        self.file_paths: list[str] = []
        self.setWindowIcon(app_icon())
        self.setMinimumSize(1000, 660)
        self._build()
        self._restore_layout()
        self.show_view(self.layout_data.get("view", "speak"))
        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self._poll)
        self.poll_timer.start(80)
        self.log(T("ursoTTS {version} desktop app. Project folder: {folder}").format(
            version=__version__, folder=short(self.project)) + "\n")
        self.log(T("The voice model loads the first time you generate; later runs are quick.") + "\n")

    # ------------------------------------------------------------- building
    def _build(self):
        """Build (or rebuild, after a language change) the whole window."""
        self._style()
        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # sidebar
        side = QFrame()
        side.setObjectName("sidein")
        sv = QVBoxLayout(side)
        sv.setContentsMargins(14, 16, 14, 12)
        sv.setSpacing(10)
        logo = QLabel()
        pm = QPixmap(str(ASSETS / "mark_128.png"))
        if not pm.isNull():
            logo.setPixmap(pm.scaled(38, 38, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        brand = QLabel(f"<b>urso</b><b style='color:{ACCENT}'>TTS</b><br>"
                       f"<span style='color:gray'>{T('Voice cloning · text-to-speech')}</span>")
        brand.setWordWrap(True)
        scaled(brand, 1.15)
        sv.addWidget(row(logo, brand, stretch=False, spacing=10))
        sv.addWidget(group_label(T("NARRATION")))
        self.nav = self._nav_list(STEPS)
        sv.addWidget(self.nav)
        self.run_side = button("", self.run_current, primary=True)
        self.run_side.setMinimumHeight(38)
        sv.addWidget(self.run_side)
        sv.addSpacing(8)
        sv.addWidget(group_label(T("TOOLS")))
        self.nav_tools = self._nav_list(TOOLS)
        sv.addWidget(self.nav_tools)
        sv.addStretch(1)
        line = QFrame()
        line.setObjectName("sideline")
        line.setFixedHeight(1)
        sv.addWidget(line)
        sz = default_font_size()
        self.fs_seg, self.fs_group = self._segment([("A", sz - 2, 0.8), ("A", sz, 1.0), ("A", sz + 3, 1.25)],
                                                   self.set_font_size, T("Text size"))
        self.th_seg, self.th_group = self._segment([(T("☀︎ Light"), "light", 1), (T("Auto"), "system", 1),
                                                    (T("☾ Dark"), "dark", 1)], self.set_appearance, T("Theme"))
        self.lang_seg, self.lang_group = self._segment([("EN", "en", 1), ("한국어", "ko", 1)], self.set_language,
                                                       T("Interface language: English or Korean"))
        sv.addWidget(group_label(T("TEXT SIZE")))
        sv.addWidget(self.fs_seg)
        sv.addWidget(group_label(T("THEME")))
        sv.addWidget(self.th_seg)
        sv.addWidget(group_label(T("LANGUAGE")))
        sv.addWidget(self.lang_seg)
        sv.addSpacing(4)
        sv.addWidget(button(T("Open config.yaml"), self.open_settings))
        cp = dim(f"ursoTTS {__version__}  ·  © 2026 Ursus (@ursomics)")
        scaled(cp, 0.85)
        sv.addWidget(cp)
        ssc = QScrollArea()
        ssc.setObjectName("side")
        ssc.setWidgetResizable(True)
        ssc.setFrameShape(QFrame.NoFrame)
        ssc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        ssc.setWidget(side)
        ssc.setMinimumWidth(230)

        # pages, with the Output log under them
        self.stack = QStackedWidget()
        self.pages = {}
        for key, build in (("speak", self._page_speak), ("pron", self._page_pron), ("batch", self._page_batch),
                           ("claude", self._page_claude)):
            self.pages[key] = self.stack.addWidget(build())
        self.outtabs = QTabWidget()
        self.outtabs.setObjectName("outtabs")
        self.logbox = QPlainTextEdit()
        self.logbox.setObjectName("log")
        self.logbox.setReadOnly(True)
        self.outtabs.addTab(self.logbox, T("Output"))
        clear = QPushButton(T("Clear"))
        clear.setObjectName("flat")
        clear.clicked.connect(self.logbox.clear)
        self.outtabs.setCornerWidget(clear, Qt.TopRightCorner)
        self.vsplit = GripSplitter(Qt.Vertical)
        self.vsplit.setHandleWidth(10)
        self.vsplit.setChildrenCollapsible(False)
        self.vsplit.addWidget(self.stack)
        self.vsplit.addWidget(self.outtabs)
        self.vsplit.setStretchFactor(0, 1)

        self.split = GripSplitter(Qt.Horizontal)
        self.split.setObjectName("mainsplit")
        self.split.setHandleWidth(12)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(ssc)
        self.split.addWidget(self.vsplit)
        self.split.setStretchFactor(1, 1)
        outer.addWidget(self.split, 1)
        self.setCentralWidget(root)

        self.status = QStatusBar()
        self.setStatusBar(self.status)
        self.status_label = QLabel()
        self.busy_bar = QProgressBar()
        self.busy_bar.setObjectName("busy")
        self.busy_bar.setRange(0, 0)
        self.busy_bar.setFixedWidth(160)
        self.busy_bar.setTextVisible(False)
        self.busy_bar.hide()
        self.status.addWidget(self.status_label, 1)
        self.status.addPermanentWidget(self.busy_bar)
        self._menus()
        self._sync_segments()
        self._apply_editor_font()
        self._set_status()
        self._update_title()

    def _nav_list(self, pages):
        lw = QListWidget()
        lw.setObjectName("nav")
        lw.setFocusPolicy(Qt.NoFocus)
        lw.setItemDelegate(NavDelegate(lw))
        lw.setMouseTracking(True)
        lw.setUniformItemSizes(False)
        lw.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        lw.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        lw.setResizeMode(QListWidget.Adjust)
        for key, mark, title, sub in pages:
            it = QListWidgetItem()
            it.setData(Qt.UserRole, key)
            it.setData(NAV_MARK, mark)
            it.setData(NAV_TITLE, T(title))
            it.setData(NAV_SUB, T(sub))
            lw.addItem(it)
        lw.itemClicked.connect(lambda it: self.show_view(it.data(Qt.UserRole)))
        lw.installEventFilter(self)
        return lw

    def _fit_nav(self):
        """Each list is exactly as tall as its items, so the sidebar scrolls as one column."""
        for lw in (self.nav, self.nav_tools):
            lw.doItemsLayout()
            lw.setFixedHeight(sum(lw.sizeHintForRow(i) for i in range(lw.count())) + 4)

    def eventFilter(self, obj, e):
        if obj in (getattr(self, "nav", None), getattr(self, "nav_tools", None)) and e.type() == QEvent.Resize:
            QTimer.singleShot(0, self._fit_nav)
        return super().eventFilter(obj, e)

    def _segment(self, items, on_pick, tip):
        """Segmented switch as in ursoUMAP. items: (label, value, label scale)."""
        fr = QFrame()
        fr.setObjectName("seg")
        fr.setToolTip(tip)
        h = QHBoxLayout(fr)
        h.setContentsMargins(3, 3, 3, 3)
        h.setSpacing(3)
        g = QButtonGroup(fr)
        g.setExclusive(True)
        for lbl, val, k in items:
            b = QPushButton(lbl)
            b.setCheckable(True)
            b.setFocusPolicy(Qt.NoFocus)
            b.setCursor(Qt.PointingHandCursor)
            b.setProperty("val", val)
            if k != 1:
                scaled(b, k)
            b.clicked.connect(lambda _=False, v=val: on_pick(v))
            g.addButton(b)
            h.addWidget(b, 1)
        return fr, g

    def _sync_segments(self):
        pt = QApplication.instance().font().pointSizeF()
        for g, match in ((self.fs_group, lambda v: abs(float(v) - pt) < 0.3),
                         (self.th_group, lambda v: v == self.appearance),
                         (self.lang_group, lambda v: v == LANG["code"])):
            g.setExclusive(False)
            for b in g.buttons():
                b.setChecked(bool(match(b.property("val"))))
            g.setExclusive(True)

    def _style(self):
        pt = QApplication.font().pointSizeF()
        ind = max(18, int(pt * 1.35))
        ch = int(pt * 2.6)
        px = max(12, int(pt * 0.9))
        img = indicator_images(self._img_dir)
        muted = "#b8b8b8" if is_dark() else "#4b5563"
        self.setStyleSheet(f"""
            QLabel#dim {{ color: {muted}; }}
            QLabel#group {{ color: gray; font-weight: 700; letter-spacing: 1px; }}
            #side, #sidein {{ border: none; }}
            #nav {{ border: none; background: transparent; outline: 0; }}
            #card {{ border: 1px solid palette(mid); border-radius: 10px; }}
            #sideline {{ background: palette(mid); }}
            QFrame#seg {{ background: palette(alternate-base); border-radius: 9px; }}
            QFrame#seg QPushButton {{ border: none; background: transparent; color: gray; border-radius: 7px;
                                      min-height: {int(ch * 0.8)}px; padding: 0 4px; }}
            QFrame#seg QPushButton:hover {{ color: palette(text); }}
            QFrame#seg QPushButton:checked {{ background: palette(base); color: palette(text); font-weight: 600; }}
            QPushButton#primary {{ background: {ACCENT}; color: #ffffff; border: none; border-radius: 7px;
                                   padding: 0 {px + 6}px; min-height: {ch}px; font-weight: 600; }}
            QPushButton#primary:hover {{ background: {ACCENT_HOVER}; }}
            QPushButton#primary:disabled {{ background: {ACCENT_OFF}; color: #e6d6cf; }}
            QPushButton#flat {{ border: none; background: transparent; color: gray; min-height: 0px; padding: 2px 10px; }}
            QPushButton#flat:hover {{ color: palette(text); }}
            QCheckBox, QRadioButton {{ spacing: 8px; min-height: {ind + 6}px; }}
            QCheckBox::indicator {{ width: {ind}px; height: {ind}px; border: 2px solid #8a8a8a; border-radius: 5px;
                                   background: palette(base); }}
            QCheckBox::indicator:hover, QRadioButton::indicator:hover {{ border-color: {ACCENT}; }}
            QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: url({img['check']}); }}
            QRadioButton::indicator {{ width: {ind}px; height: {ind}px; border: 2px solid #8a8a8a;
                                      border-radius: {ind // 2 + 1}px; background: palette(base); }}
            QRadioButton::indicator:checked {{ border-color: {ACCENT}; image: url({img['dot']}); }}
            QPushButton {{ min-height: {ch}px; padding: 0 {px}px; border: 1px solid palette(mid); border-radius: 7px;
                           background: palette(button); }}
            QPushButton:hover {{ border-color: {ACCENT}; }}
            QLineEdit, QComboBox {{ min-height: {ch}px; padding: 0 {px}px; border: 1px solid palette(mid);
                                   border-radius: 7px; background: palette(base); }}
            QLineEdit:focus, QComboBox:focus {{ border: 1px solid {ACCENT}; }}
            QComboBox::drop-down {{ border: none; width: {ch}px; }}
            QComboBox::down-arrow {{ image: url({img['chevron']}); width: {ind}px; height: {ind}px; }}
            QPlainTextEdit, QTextEdit, QListWidget#files, QTreeWidget {{ border: 1px solid palette(mid); border-radius: 8px;
                                                                         background: palette(base); }}
            QPlainTextEdit:focus {{ border: 1px solid {ACCENT}; }}
            QPlainTextEdit#log {{ border: none; border-radius: 0px; }}
            QListWidget#files::item, QListWidget#ideas::item {{ padding: 4px 6px; }}
            QListWidget#files::item:selected, QListWidget#ideas::item:selected {{ background: palette(highlight);
                                                                                  color: palette(highlighted-text); }}
            QListWidget#ideas {{ border: none; background: transparent; }}
            QTreeWidget::item {{ padding: 4px 2px; }}
            QHeaderView::section {{ background: palette(alternate-base); border: none; padding: 6px; font-weight: 600; }}
            QSlider::groove:horizontal {{ height: 4px; background: palette(mid); border-radius: 2px; }}
            QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
            QSlider::handle:horizontal {{ background: {ACCENT}; width: 16px; height: 16px; margin: -6px 0; border-radius: 8px; }}
            QTabWidget#outtabs::pane {{ border: none; border-top: 1px solid palette(mid); }}
            QTabBar::tab {{ padding: 5px 14px; border: 1px solid palette(mid); border-bottom: none;
                            border-top-left-radius: 6px; border-top-right-radius: 6px; background: palette(alternate-base); }}
            QTabBar::tab:selected {{ background: palette(base); }}
            QProgressBar#busy {{ border: 1px solid palette(mid); border-radius: 5px; max-height: 10px; }}
            QProgressBar#busy::chunk {{ background: {ACCENT}; border-radius: 4px; }}
            QProgressBar#meter {{ border: 1px solid palette(mid); border-radius: 5px; max-height: 12px; background: palette(base); }}
            QProgressBar#meter::chunk {{ background: {ACCENT}; border-radius: 4px; }}
            QProgressBar#meter[loud="true"]::chunk {{ background: #d9534f; }}
            QLabel#help {{ border: 1px solid palette(mid); border-radius: 8px; padding: 10px 12px; }}
        """)

    def _menus(self):
        mb = self.menuBar()
        mb.clear()

        def add(menu, text, slot, shortcut=None, role=None):
            a = QAction(text, self)
            if shortcut:
                a.setShortcuts([QKeySequence(s) for s in (shortcut if isinstance(shortcut, list) else [shortcut])])
            if role is not None:
                a.setMenuRole(role)
            a.triggered.connect(lambda _c=False: slot())
            menu.addAction(a)
            return a

        f = mb.addMenu(T("&File"))
        add(f, T("Open script…"), self.open_script, "Ctrl+O")
        add(f, T("Save script"), self.save_script, "Ctrl+S")
        add(f, T("Save script as…"), self.save_script_as, "Ctrl+Shift+S")
        f.addSeparator()
        add(f, T("Show output folder"), lambda: reveal(self.out_root.resolve()))
        if not FROZEN:
            add(f, T("Create launcher…"), self.create_launcher)
        f.addSeparator()
        add(f, T("Open config.yaml"), self.open_settings, "Ctrl+,", QAction.PreferencesRole)
        add(f, T("Quit"), self.close, "Ctrl+Q", QAction.QuitRole)
        r = mb.addMenu(T("&Run"))
        add(r, T("Run this page"), self.run_current, ["Ctrl+Return", "Ctrl+Enter"])
        add(r, T("Stop playback"), self.player.stop, "Ctrl+.")
        v = mb.addMenu(T("&View"))
        for i, (key, _m, title, _s) in enumerate(STEPS + TOOLS, 1):
            add(v, T(title), lambda k=key: self.show_view(k), f"Ctrl+{i}")
        v.addSeparator()
        add(v, T("Show or hide the Output log"), self.toggle_output, "Ctrl+J")
        ap = v.addMenu(T("Appearance"))
        for mode, label in (("system", "Match system"), ("light", "Light"), ("dark", "Dark")):
            add(ap, T(label), lambda m=mode: self.set_appearance(m))
        lg = v.addMenu(T("Language"))
        add(lg, "English", lambda: self.set_language("en"))
        add(lg, "한국어 (Korean)", lambda: self.set_language("ko"))
        add(lg, T("Switch EN ⇄ KO"), self.toggle_language, "Ctrl+L")
        v.addSeparator()
        add(v, T("Bigger text"), lambda: self.zoom(+1), ["Ctrl++", "Ctrl+="])
        add(v, T("Smaller text"), lambda: self.zoom(-1), "Ctrl+-")
        add(v, T("Default text size"), lambda: self.zoom(0), "Ctrl+0")
        h = mb.addMenu(T("&Help"))
        add(h, T("User manual"), lambda: webbrowser.open(MANUAL_KO_URL if LANG["code"] == "ko" else MANUAL_URL))
        h.addSeparator()
        add(h, T("About ursoTTS"), self.about, role=QAction.AboutRole)

    def page(self, title, sub):
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.NoFrame)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(36, 24, 36, 30)
        v.setSpacing(14)
        v.addWidget(h1(title))
        v.addWidget(dim(sub))
        sc.setWidget(w)
        sc.body = v
        return sc

    # ------------------------------------------------------------- Speak
    def _page_speak(self):
        pg = self.page(T("Speak"), T("Write or paste a script, pick the voices, and make the narration "
                                     "(WAV, MP3 for YouTube, and SRT subtitles)."))
        v = pg.body
        box, b = card(T("Script"), T("Lines starting with # are notes. [pause 1.5] adds a pause in seconds; "
                                     "a blank line is a pause between paragraphs. @lang en / ko fixes the language."))
        self.autoplay = QCheckBox(T("Play when done"))
        self.autoplay.setChecked(True)
        b.addWidget(row(button(T("Open…"), self.open_script), button(T("Save"), self.save_script),
                        button(T("Save as…"), self.save_script_as), button(T("Clear"), lambda: self.script.clear()),
                        None, self.autoplay, stretch=False))
        self.script = ScriptEditor()
        self.script.setMinimumHeight(260)
        self.highlighter = ScriptHighlighter(self.script.document())
        self.script.setPlainText(self.layout_data.get("script", SAMPLE_SCRIPT))
        sp = self.layout_data.get("script_path")
        if sp and Path(sp).exists() and self.script_path is None:
            self.script_path, self.saved_text = Path(sp), self.layout_data.get("saved_text") or ""
        self.script.textChanged.connect(self._update_title)
        b.addWidget(self.script)
        self.gen_btn = button(T("Generate narration") + f"   {MOD}↵", self.generate, primary=True)
        b.addWidget(row(None, self.gen_btn, stretch=False))
        v.addWidget(box)

        box, b = card(T("Voice and language"), T("Auto reads each sentence in its own language. Each language "
                                                 "can use its own recording of your voice."))
        self.lang = QComboBox()
        self.lang.addItems([T(name) for name in LANGS])
        self.cb_en, self.cb_ko = QComboBox(), QComboBox()
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.addWidget(field(T("Language"), self.lang), 0, 0)
        grid.addWidget(field(T("English voice"), self.cb_en), 0, 1)
        grid.addWidget(field(T("Korean voice"), self.cb_ko), 0, 2)
        b.addLayout(grid)
        b.addWidget(row(button(T("● Record a voice sample…"), self.record_voice),
                        button(T("+ Add voice file…"), self.add_voice), button(T("↻ Refresh list"), self.refresh_voices)))
        self.refresh_voices()
        v.addWidget(box)

        box, b = card(T("Speaking style"), T("Small changes go a long way. The same seed gives the same take."))
        g = self.cfg["generation"]
        self.style_sliders = {}
        grid = QGridLayout()
        grid.setHorizontalSpacing(24)
        for col, (key, name, lo, hi, ends) in enumerate((
                ("exaggeration", "Expressiveness", 0.25, 1.0, "calm … animated"),
                ("cfg_weight", "Pacing", 0.0, 1.0, "slower … faster"),
                ("temperature", "Variation", 0.3, 1.2, "steady … varied"))):
            value = float(g.get(key, 0.5))
            val = scaled(QLabel(f"{value:.2f}"), 0.92, True)
            sl = QSlider(Qt.Horizontal)
            sl.setRange(0, 100)
            sl.setValue(round((value - lo) / (hi - lo) * 100))
            sl.valueChanged.connect(lambda x, lab=val, lo=lo, hi=hi: lab.setText(f"{lo + (hi - lo) * x / 100:.2f}"))
            self.style_sliders[key] = (sl, lo, hi)
            cell = QWidget()
            cv = QVBoxLayout(cell)
            cv.setContentsMargins(0, 0, 0, 0)
            cv.addWidget(row(scaled(QLabel(T(name)), 0.92, True), None, val, stretch=False))
            cv.addWidget(sl)
            cv.addWidget(scaled(dim(T(ends)), 0.85))
            grid.addWidget(cell, 0, col)
        self.seed = QLineEdit("" if g.get("seed") is None else str(g.get("seed")))
        self.seed.setMaximumWidth(140)
        grid.addWidget(field(T("Seed"), self.seed), 0, 3, Qt.AlignTop)
        b.addLayout(grid)
        v.addWidget(box)

        box, b = card(T("Output files"), T("Saved in output/app/. Double-click a file to play it."))
        self.files = QListWidget()
        self.files.setObjectName("files")
        self.files.setMinimumHeight(110)
        self.files.itemDoubleClicked.connect(lambda _i: self.play_selected())
        for f in self.file_paths:
            self.files.addItem(Path(f).name)
        b.addWidget(self.files)
        b.addWidget(row(button(T("▶ Play"), self.play_selected), button(T("■ Stop"), self.player.stop),
                        button(T("Show in folder"), self.reveal_selected)))
        v.addWidget(box)
        v.addStretch(1)
        return pg

    def refresh_voices(self):
        files = sorted(f for f in self.voices_dir.glob("*") if f.suffix.lower() in AUDIO_EXTS) \
            if self.voices_dir.is_dir() else []
        self.voice_files = {f.name: str(f) for f in files}
        names = list(self.voice_files)
        for cb, lang in ((self.cb_en, "en"), (self.cb_ko, "ko")):
            current = cb.currentText()
            cb.clear()
            cb.addItems(names)
            if current in names:
                cb.setCurrentText(current)
            else:
                default = Path(self.cfg["voices"].get(lang, "")).name if self.cfg["voices"] else ""
                if default in names:
                    cb.setCurrentText(default)
        if hasattr(self, "nav_tools"):
            self.update_nav()

    def add_voice(self):
        path, _ = QFileDialog.getOpenFileName(self, T("Choose a voice sample (10–30 s of clear speech)"), "",
                                              "Audio (*.wav *.mp3 *.m4a *.flac *.ogg *.aac)")
        if path:
            self.keep_voice(Path(path), Path(path).stem)

    def record_voice(self):
        try:
            import sounddevice as sd
            sd.query_devices(kind="input")
        except Exception as e:
            if sys.platform.startswith("linux") and "PortAudio" in str(e):
                error(self, T("Record a voice sample"),
                      T("Recording needs the PortAudio library. Install it once in a terminal:") +
                      "\n\n    sudo apt install libportaudio2\n\n" +
                      T("(Fedora: sudo dnf install portaudio). Then open ursoTTS again."))
                return
            error(self, T("Record a voice sample"),
                  T("No microphone is available to ursoTTS.") + f"\n\n({type(e).__name__}: {e})\n\n" +
                  T("Check that a microphone is connected and that ursoTTS (or Terminal) may use it: System Settings → "
                    "Privacy & Security → Microphone. You can also record in the web UI, or use “+ Add voice file…” "
                    "with a recording you made elsewhere."))
            return
        VoiceRecorder(self, sd).exec()

    def keep_voice(self, wav_path: Path, name: str):
        """Convert a recording or file to a clean sample and save it as voices/<name>.wav."""
        try:
            prepared = prepare_sample(str(wav_path), self.out_root / "app" / "samples")
        except UserError as e:
            error(self, T("Voice sample"), str(e))
            return None
        self.voices_dir.mkdir(parents=True, exist_ok=True)
        name = re.sub(r"[^\w\-]+", "_", name).strip("_") or "my_voice"
        target = self.voices_dir / f"{name}.wav"
        if target.exists() and not ask(self, T("Voice sample"),
                                       T("{name} already exists. Replace it?").format(name=target.name)):
            return None
        target.write_bytes(Path(prepared).read_bytes())
        self.refresh_voices()
        self.log(T("Saved voice {name} (mono 24 kHz, silence trimmed).").format(name=target.name) + "\n", "accent")
        return target

    def open_script(self):
        if not self.confirm_unsaved():
            return
        path, _ = QFileDialog.getOpenFileName(self, T("Open a script"), str(self.project / "scripts"),
                                              T("Scripts") + " (*.txt *.md);;" + T("All files") + " (*)")
        if path:
            self.show_view("speak")
            text = Path(path).read_text(encoding="utf-8")
            self.script_path, self.saved_text = Path(path), text
            self.script.setPlainText(text)
            self._update_title()

    def save_script(self) -> bool:
        if self.script_path is None:
            return self.save_script_as()
        return self._write_script(self.script_path)

    def save_script_as(self) -> bool:
        path, _ = QFileDialog.getSaveFileName(self, T("Save script as"), str(self.project / "scripts" / "script.txt"),
                                              "Text (*.txt);;Markdown (*.md)")
        return self._write_script(Path(path)) if path else False

    def _write_script(self, path: Path) -> bool:
        text = self.script.toPlainText()
        try:
            path.write_text(text + ("" if text.endswith("\n") else "\n"), encoding="utf-8")
        except OSError as e:
            error(self, T("Save script"), T("Could not save {path}:").format(path=path) + f"\n{e}")
            return False
        self.script_path, self.saved_text = path, text
        self._update_title()
        self.log(T("Saved {path}").format(path=short(path)) + "\n")
        return True

    def script_dirty(self) -> bool:
        return self.script_path is not None and self.script.toPlainText() != self.saved_text

    def _update_title(self):
        name = self.script_path.name if self.script_path else ""
        self.setWindowTitle(f"{'● ' if self.script_dirty() else ''}{name}{' — ' if name else ''}ursoTTS")
        if hasattr(self, "nav_tools"):
            self.update_nav()

    def confirm_unsaved(self) -> bool:
        if not self.script_dirty():
            return True
        box = QMessageBox(QMessageBox.Warning, T("Unsaved changes"),
                          T("Save changes to {name} before closing it?").format(name=self.script_path.name),
                          QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, self)
        box.setDefaultButton(QMessageBox.Save)
        answer = box.exec()
        if answer == QMessageBox.Cancel:
            return False
        return self.save_script() if answer == QMessageBox.Save else True

    def selected_file(self):
        r = self.files.currentRow()
        if 0 <= r < len(self.file_paths):
            return self.file_paths[r]
        return self.file_paths[0] if self.file_paths else None

    def play_selected(self):
        f = self.selected_file()
        if f:
            self.player.play(f)

    def reveal_selected(self):
        f = self.selected_file()
        reveal(Path(f) if f else self.out_root.resolve())

    # ------------------------------------------------------------- Pronunciation
    def _page_pron(self):
        pg = self.page(T("Pronunciation"), T("Hear several spellings of a word in your voice, then keep the best one. "
                                             "Every later narration reads the word that way."))
        v = pg.body
        box, b = card(T("Word"), T("A gene, an abbreviation or any word the voice reads wrong."))
        self.term = QLineEdit()
        self.term.setPlaceholderText("PD-L1, NANOG, scRNA-seq …")
        self.pron_lang = QComboBox()
        self.pron_lang.addItems([T("English"), T("Korean")])
        self.context = QLineEdit("Today we look at {word} in our data.")
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.addWidget(field(T("Word or abbreviation"), self.term), 0, 0)
        grid.addWidget(field(T("Language"), self.pron_lang), 0, 1)
        grid.addWidget(field(T("Test sentence ({word} is replaced by each spelling)"), self.context), 1, 0, 1, 2)
        grid.setColumnStretch(0, 2)
        grid.setColumnStretch(1, 1)
        b.addLayout(grid)
        b.addWidget(row(button(T("Suggest spellings"), self.suggest)))
        v.addWidget(box)

        box, b = card(T("Versions to compare"), T("One spelling per line. Listen to all plays each version in order."))
        self.cands = QPlainTextEdit()
        self.cands.setFixedHeight(130)
        b.addWidget(self.cands)
        self.listen_btn = button(T("Listen to all") + f"   {MOD}↵", self.listen, primary=True)
        b.addWidget(row(self.listen_btn, button(T("■ Stop"), self.player.stop)))
        self.results = QWidget()
        self.results_lay = QVBoxLayout(self.results)
        self.results_lay.setContentsMargins(0, 4, 0, 4)
        self.best_group = QButtonGroup(self)
        b.addWidget(self.results)
        v.addWidget(box)

        box, b = card(T("Keep the best one"), T("Choose a version above, add a note on how it sounds if you like, "
                                                "and save it to pronunciations.yaml."))
        self.like = QLineEdit()
        self.like.setPlaceholderText(T("Sounds like (optional): NAN as in man, og as in dog"))
        b.addWidget(self.like)
        b.addWidget(row(button(T("Save to pronunciation rules"), self.save_pron, primary=True)))
        v.addWidget(box)

        tips = QLabel(T("<b>Tips</b><br>Letters: each capital followed by a dot (R.N.A.).<br>"
                        "Word-like sounds: syllables joined by dots (NAN.og).<br>"
                        "Genes with a vowel 2nd letter: try the word form first.<br>"
                        "Korean: write the Hangul reading (피디엘원)."))
        tips.setObjectName("help")
        tips.setWordWrap(True)
        v.addWidget(tips)
        v.addStretch(1)
        return pg

    def _pron_lang(self):
        return "ko" if self.pron_lang.currentIndex() == 1 else "en"

    def suggest(self):
        term = self.term.text().strip()
        if not term:
            info(self, T("Pronunciation"), T("Type a word first, for example DNA or NANOG."))
            return
        self.cands.setPlainText("\n".join(suggest_spellings(term, self.cfg, self._pron_lang())))

    def listen(self):
        term = self.term.text().strip() or "word"
        cands = [c.strip() for c in self.cands.toPlainText().splitlines() if c.strip()][:MAX_CANDIDATES]
        if not cands:
            info(self, T("Pronunciation"), T("Add at least one spelling, or click Suggest spellings."))
            return
        lang = self._pron_lang()
        context = self.context.text() if "{word}" in self.context.text() else "{word}"
        overrides = self._voice_overrides()

        def work():
            synth = self._synth()
            synth.voice_override, synth.voice_overrides = None, overrides
            lab = self.out_root / "app" / "pronunciation"
            lab.mkdir(parents=True, exist_ok=True)
            slug = re.sub(r"\W+", "_", term) or "word"
            paths = []
            for i, c in enumerate(cands, 1):
                sentence = context.replace("{word}", render_say(c))
                print(f"[{i}/{len(cands)}] {c}  →  {sentence}")
                wav = audio.peak_normalize(synth.chunk_audio(Speech(sentence, lang, [sentence])))
                p = lab / f"{slug}_{i}.wav"
                audio.write_wav(p, wav, synth.sr)
                paths.append(str(p))
            synth.voice_overrides = {}
            self.q.put(("call", lambda: self._show_results(cands, paths)))
            for p in paths:
                self.player.play(p, wait=True)
                time.sleep(0.25)
        self.run(work, T("Generating versions…"))

    def _show_results(self, cands, paths):
        self.last_results = (cands, paths)
        while self.results_lay.count():
            w = self.results_lay.takeAt(0).widget()
            if w:
                w.deleteLater()
        for b in self.best_group.buttons():
            self.best_group.removeButton(b)
        for i, (c, p) in enumerate(zip(cands, paths), 1):
            rb = QRadioButton(f"{i}.  {c}")
            rb.setProperty("spelling", c)
            self.best_group.addButton(rb)
            self.results_lay.addWidget(row(rb, None, button("▶", lambda p=p: self.player.play(p)), stretch=False))

    def save_pron(self):
        term = self.term.text().strip()
        checked = self.best_group.checkedButton()
        choice = checked.property("spelling") if checked else ""
        if not term or not choice:
            info(self, T("Pronunciation"), T("Listen to the versions and choose the best one first."))
            return
        path = Path(self.cfg.get("pronunciations_path") or "pronunciations.yaml")
        upsert_pronunciation(path, self._pron_lang(), term, choice, self.like.text())
        self.cfg["pronunciation_table"] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        self.log(T("Saved {term} → {choice} (the voice reads “{say}”). Scripts that use it are made again on the "
                   "next batch.").format(term=term, choice=choice, say=render_say(choice)) + "\n", "accent")

    # ------------------------------------------------------------- Batch
    def _page_batch(self):
        pg = self.page(T("Batch"), T("Make narration for every script in a folder. Scripts whose text and settings "
                                     "haven't changed are skipped."))
        v = pg.body
        box, b = card(T("Folders"), T("To make a new folder, use the New Folder button in the folder dialog."))
        self.src = QLineEdit(short(self.layout_data.get("batch_src", self.project / "scripts")))
        self.dst = QLineEdit(short(self.layout_data.get("batch_out", self.project / "output")))
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        for r_, (title, edit, pick) in enumerate(((T("Scripts folder"), self.src, self.pick_src),
                                                  (T("Output folder"), self.dst, self.pick_dst))):
            edit.editingFinished.connect(self.list_scripts)
            grid.addWidget(field(title, edit), r_, 0)
            grid.addWidget(button(T("Choose…"), pick), r_, 1, Qt.AlignBottom)
            grid.addWidget(button(T("Show"), lambda e=edit: reveal(as_path(e.text()))), r_, 2, Qt.AlignBottom)
        grid.setColumnStretch(0, 1)
        b.addLayout(grid)
        self.force = QCheckBox(T("Render everything again"))
        self.batch_btn = button(T("Render all scripts") + f"   {MOD}↵", self.render_batch, primary=True)
        b.addWidget(row(self.force, None, self.batch_btn, stretch=False))
        v.addWidget(box)

        box, b = card(T("Scripts"), T("Double-click a finished script to play it."))
        self.batch_note = dim("")
        b.addWidget(self.batch_note)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([T("Script"), T("Status"), T("Length")])
        self.tree.setRootIsDecorated(False)
        self.tree.setMinimumHeight(240)
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.header().setStretchLastSection(False)
        self.tree.setColumnWidth(1, 200)
        self.tree.setColumnWidth(2, 90)
        self.tree.itemDoubleClicked.connect(lambda item, _c: self._play_batch_row(item))
        b.addWidget(self.tree)
        v.addWidget(box)
        v.addStretch(1)
        self.rows: dict[str, QTreeWidgetItem] = {}
        self.list_scripts()
        return pg

    def pick_src(self):
        d = QFileDialog.getExistingDirectory(self, T("Choose the scripts folder"), str(as_path(self.src.text())))
        if d:
            self.src.setText(short(d))
            self.list_scripts()

    def pick_dst(self):
        d = QFileDialog.getExistingDirectory(self, T("Choose or create the output folder"), str(as_path(self.dst.text())))
        if d:
            self.dst.setText(short(d))
            self.list_scripts()

    def list_scripts(self):
        self.tree.clear()
        self.rows = {}
        src, out = as_path(self.src.text()), as_path(self.dst.text())
        if not src.is_dir():
            self.batch_note.setText(T("Choose a scripts folder."))
            self.batch_counts = None
            return
        files, todo, _ = plan_batch(self.cfg, src, out, False)
        changed = {p.name for p in todo}
        for p in files:
            item = QTreeWidgetItem([p.name, T("will render") if p.name in changed else T("up to date"), ""])
            item.setTextAlignment(2, Qt.AlignRight | Qt.AlignVCenter)
            self.tree.addTopLevelItem(item)
            self.rows[p.name] = item
        self.batch_counts = (len(files), len(changed))
        self.batch_note.setText(T("{n} script(s) in {folder} · {todo} to render").format(
            n=len(files), folder=short(src), todo=len(changed)))
        if hasattr(self, "nav_tools"):
            self.update_nav()

    def _play_batch_row(self, item):
        stem = Path(item.text(0)).stem
        for ext in (".mp3", ".wav"):
            f = as_path(self.dst.text()) / f"{stem}{ext}"
            if f.exists():
                self.player.play(str(f))
                return

    def render_batch(self):
        src, out, force = as_path(self.src.text()), as_path(self.dst.text()), self.force.isChecked()
        if not src.is_dir():
            error(self, T("Batch"), T("Folder not found:") + f"\n{src}")
            return
        files, todo, keys = plan_batch(self.cfg, src, out, force)
        if not todo:
            self.log(T("All {n} scripts are up to date. Tick “Render everything again” to make them again.").format(
                n=len(files)) + "\n", "accent")
            return
        if missing_voices(self.cfg) and self.cfg["engine"] != "dummy":
            error(self, T("Batch"), T("Voice sample not found:") + "\n" + "\n".join(missing_voices(self.cfg)))
            return
        for p in todo:
            if p.name in self.rows:
                self.rows[p.name].setText(1, T("waiting…"))

        def work():
            synth = self._synth()
            synth.voice_override, synth.voice_overrides = None, {}
            results = run_batch(self.cfg, synth, todo, out, keys, log=print)
            self.q.put(("call", lambda: self._batch_done(results, out)))
        self.run(work, T("Rendering {n} script(s)…").format(n=len(todo)))

    def _batch_done(self, results, out):
        ok = 0
        for r in results:
            item = self.rows.get(r.get("file"))
            if item is None:
                continue
            if "error" in r:
                item.setText(1, T("error (see Output)"))
            else:
                ok += 1
                item.setText(1, T("done"))
                item.setText(2, f"{r.get('seconds', 0)} s")
        self.log(T("Rendered {ok} of {n} scripts. Files are in {folder}/.").format(
            ok=ok, n=len(results), folder=short(out)) + "\n", "accent")
        self.batch_counts = (len(self.rows), 0)
        self.update_nav()

    # ------------------------------------------------------------- Claude Code
    def _page_claude(self):
        pg = self.page(T("Claude Code"), T("Ask Claude Code to explain this app or change how it looks and works, "
                                           "in plain words."))
        v = pg.body
        box, b = card(T("Your request"))
        self.cc_ask = QRadioButton(T("Ask (no changes)"))
        self.cc_edit = QRadioButton(T("Edit the app"))
        grp = QButtonGroup(self)
        grp.addButton(self.cc_ask)
        grp.addButton(self.cc_edit)
        (self.cc_ask if FROZEN else self.cc_edit).setChecked(True)
        self.cc_edit.setVisible(not FROZEN)
        self.cc_continue = QCheckBox(T("Continue the conversation"))
        self.cc_continue.setChecked(True)
        b.addWidget(row(self.cc_ask, self.cc_edit, None, self.cc_continue, stretch=False))
        self.cc_prompt = QPlainTextEdit()
        self.cc_prompt.setFixedHeight(100)
        self.cc_prompt.setPlaceholderText(T("For example: Make the Generate button bigger"))
        b.addWidget(self.cc_prompt)
        self.cc_note = dim("")
        b.addWidget(self.cc_note)
        self._claude_status()
        self.cc_btn = button(T("Send to Claude") + f"   {MOD}↵", self.run_claude, primary=True)
        b.addWidget(row(self.cc_btn, button(T("■ Stop"), self.stop_claude)))
        v.addWidget(box)

        box, b = card(T("Conversation"))
        self.cc_out = QTextEdit()
        self.cc_out.setReadOnly(True)
        self.cc_out.setMinimumHeight(220)
        b.addWidget(self.cc_out)
        v.addWidget(box)

        box, b = card(T("After a change"), T("A backup is saved before every edit; Undo restores it."))
        b.addWidget(row(button(T("⟳ Restart app"), self.restart), button(T("↶ Undo last change"), self.undo_claude),
                        button(T("Open in VS Code"), self.open_vscode),
                        button(T("Copy request for VS Code"), self.copy_for_vscode)))
        v.addWidget(box)

        box, b = card(T("Ideas"))
        ideas = [T("Make the sidebar wider"), T("Add a Speed slider"), T("Show each output file's length"),
                 T("Make the script editor font bigger")]
        lst = QListWidget()
        lst.setObjectName("ideas")
        lst.addItems(["•  " + i for i in ideas])
        lst.setFixedHeight(lst.sizeHintForRow(0) * len(ideas) + 12)
        lst.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        lst.currentRowChanged.connect(lambda r: r >= 0 and self.cc_prompt.setPlainText(ideas[r]))
        b.addWidget(lst)
        v.addWidget(box)
        v.addStretch(1)
        return pg

    def claude_path(self):
        found = shutil.which("claude")
        if found:
            return found
        for p in (Path.home() / ".claude" / "local" / "claude", Path.home() / ".local" / "bin" / "claude",
                  Path("/opt/homebrew/bin/claude"), Path("/usr/local/bin/claude")):
            if p.exists():
                return str(p)
        return None

    def _claude_status(self):
        if FROZEN:
            self.cc_note.setText(T("In the installed app, Claude can explain things but can't edit the app itself. "
                                   "To change the app, use the source version and its Edit mode, or Claude Code in VS Code."))
        elif self.claude_path():
            self.cc_note.setText(T("Uses the Claude Code command line with the same Claude login as VS Code. Edits are "
                                   "limited to reading and editing files; a backup is saved first, so Undo restores "
                                   "the previous version."))
        else:
            self.cc_note.setText(T("The Claude Code command line (claude) isn't installed. Install it from "
                                   "code.claude.com/docs/en/setup, or use “Copy request for VS Code” and paste the "
                                   "request into the Claude panel in VS Code."))

    def _cc_context(self) -> str:
        return ("The user is customizing the ursoTTS desktop app from inside the app itself. The window is "
                "ursotts/app.py (PySide6/Qt, laid out like ursoUMAP: sidebar with NavDelegate items, pages of rounded "
                "cards built by _page_* methods, one style sheet in App._style). Every visible text goes through T(); "
                "add a Korean version of any new text to ursotts/i18n.py. Shared logic is in ursotts/shared.py; the web "
                "UI (ursotts/ui.py) and the pipeline must keep working, so don't change them unless asked. Make focused, "
                "working edits, keep the app's style, and finish with a short plain-language summary of what you changed. "
                "Tell the user to click “Restart app” to see the change.")

    def cc_write(self, text, tag=None):
        f = QTextCharFormat()
        color = {"you": ACCENT, "tool": "#2e9e5b", "dim": "#8a8a8a", "err": "#d9534f"}.get(tag)
        if color:
            f.setForeground(QColor(color))
        if tag == "you":
            f.setFontWeight(QFont.DemiBold)
        cur = self.cc_out.textCursor()
        cur.movePosition(QTextCursor.End)
        cur.insertText(text, f)
        self.cc_out.setTextCursor(cur)
        self.cc_out.ensureCursorVisible()

    def run_claude(self):
        prompt = self.cc_prompt.toPlainText().strip()
        if not prompt:
            info(self, "Claude Code", T("Type what you'd like to change, or pick one of the ideas."))
            return
        exe = self.claude_path()
        if not exe:
            self._claude_status()
            if ask(self, "Claude Code", T("The Claude Code command line isn't installed.\n\nCopy the request so you "
                                          "can paste it into Claude Code in VS Code?")):
                self.copy_for_vscode()
            return
        if self.cc_proc is not None and self.cc_proc.state() != QProcess.NotRunning:
            info(self, "Claude Code", T("Claude is still working on the previous request."))
            return
        edit = self.cc_edit.isChecked() and not FROZEN
        args = ["-p", prompt, "--output-format", "stream-json", "--verbose", "--append-system-prompt", self._cc_context()]
        if edit:
            args += ["--permission-mode", "acceptEdits", "--allowedTools", "Read,Edit,Write,Glob,Grep"]
            self._snapshot()
        else:
            args += ["--permission-mode", "plan", "--allowedTools", "Read,Glob,Grep"]
        if self.cc_continue.isChecked():
            args.append("--continue")
        self.cc_write("\n▸ " + (T("You (edit): ") if edit else T("You (ask): ")), "you")
        self.cc_write(prompt + "\n")
        self.cc_btn.setEnabled(False)
        self._set_status(T("Claude Code is working…"))
        self.cc_buffer = ""
        proc = QProcess(self)
        proc.setWorkingDirectory(str(self.project))
        proc.setProcessChannelMode(QProcess.MergedChannels)
        proc.readyReadStandardOutput.connect(lambda: self._read_claude(proc))
        proc.finished.connect(lambda *_: self._claude_finished(proc, edit))
        proc.errorOccurred.connect(lambda err: err == QProcess.FailedToStart and self._claude_failed(proc, edit))
        self.cc_proc = proc
        proc.start(exe, args)
        proc.closeWriteChannel()

    def _claude_failed(self, proc, edit):
        self.cc_write(T("Could not start Claude Code:") + f" {proc.errorString()}\n", "err")
        self._claude_finished(proc, edit)

    def _read_claude(self, proc):
        self.cc_buffer += bytes(proc.readAllStandardOutput()).decode("utf-8", "replace")
        *lines, self.cc_buffer = self.cc_buffer.split("\n")
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                self.cc_write(line + "\n", "dim")
                continue
            for text, tag in self._describe(ev):
                self.cc_write(text, tag)

    @staticmethod
    def _describe(ev):
        kind = ev.get("type")
        if kind == "assistant":
            for part in (ev.get("message") or {}).get("content") or []:
                if part.get("type") == "text" and part.get("text", "").strip():
                    yield part["text"].strip() + "\n", None
                elif part.get("type") == "tool_use":
                    inp = part.get("input") or {}
                    target = inp.get("file_path") or inp.get("path") or inp.get("pattern") or ""
                    yield f"  ⚙ {part.get('name')} {Path(target).name if '/' in str(target) else target}\n", "tool"
        elif kind == "result":
            if ev.get("is_error"):
                yield T("Claude Code reported an error:") + f" {ev.get('result', '')}\n", "err"
            yield "  " + T("done in {secs} s").format(secs=f"{(ev.get('duration_ms') or 0) / 1000:.0f}") + "\n", "dim"

    def _claude_finished(self, proc, edit):
        if self.cc_buffer.strip():
            self.cc_buffer += "\n"
            self._read_claude(proc)
        self.cc_btn.setEnabled(True)
        if not self.busy:
            self._set_status()
        if edit:
            changed = self._changed_files()
            if changed:
                self.cc_write("  " + T("changed:") + " " + ", ".join(changed) + "\n", "tool")
                self.cc_write("  " + T("Click “⟳ Restart app” to see the change, or “↶ Undo last change” to go back.") + "\n", "dim")
                self.log(T("Claude Code changed:") + " " + ", ".join(changed) + "\n", "accent")
            else:
                self.cc_write("  " + T("no files were changed") + "\n", "dim")

    def stop_claude(self):
        if self.cc_proc is not None and self.cc_proc.state() != QProcess.NotRunning:
            self.cc_proc.terminate()
            self.cc_write("  " + T("stopped") + "\n", "err")

    def _tracked(self):
        pkg = Path(__file__).parent
        files = [p for p in pkg.rglob("*") if p.is_file() and "__pycache__" not in p.parts]
        files += [self.project / n for n in ("config.yaml", "pronunciations.yaml", "CLAUDE.md") if (self.project / n).exists()]
        return files

    def _snapshot(self):
        root = self.project / ".cache" / "claude_undo" / time.strftime("%Y%m%d_%H%M%S")
        for f in self._tracked():
            dst = root / f.resolve().relative_to(self.project.resolve()) if self._inside(f) else root / "_pkg" / f.name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dst)
        self.last_snapshot = root
        for old in sorted((self.project / ".cache" / "claude_undo").iterdir())[:-5]:   # keep the last five
            shutil.rmtree(old, ignore_errors=True)

    def _inside(self, f):
        try:
            f.resolve().relative_to(self.project.resolve())
            return True
        except ValueError:
            return False

    def _changed_files(self):
        snap = getattr(self, "last_snapshot", None)
        if not snap:
            return []
        out = []
        for f in self._tracked():
            old = snap / f.resolve().relative_to(self.project.resolve()) if self._inside(f) else snap / "_pkg" / f.name
            if not old.exists() or old.read_bytes() != f.read_bytes():
                out.append(f.name)
        return out

    def undo_claude(self):
        base = self.project / ".cache" / "claude_undo"
        snaps = sorted(base.iterdir()) if base.is_dir() else []
        if not snaps:
            info(self, T("Undo"), T("There's no saved version to go back to yet."))
            return
        snap = snaps[-1]
        if not ask(self, T("Undo last change"), T("Restore the app files saved before the last Claude edit ({name})? "
                                                  "Then restart the app.").format(name=snap.name)):
            return
        for f in snap.rglob("*"):
            if f.is_file():
                rel = f.relative_to(snap)
                dst = (Path(__file__).parent / rel.name) if rel.parts[0] == "_pkg" else self.project / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, dst)
        shutil.rmtree(snap, ignore_errors=True)
        self.cc_write("  " + T("restored the previous version; click “⟳ Restart app”") + "\n", "tool")
        self.log(T("Undo: restored app files from {name}").format(name=snap.name) + "\n", "accent")

    def open_vscode(self):
        code = shutil.which("code") or ("/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code"
                                        if Path("/Applications/Visual Studio Code.app").exists() else None)
        if code:
            subprocess.Popen([code, str(self.project), str(Path(__file__))])
        elif MAC:
            subprocess.Popen(["open", "-a", "Visual Studio Code", str(self.project)])
        else:
            info(self, "VS Code", T("VS Code wasn't found. Open the project folder in VS Code yourself."))

    def copy_for_vscode(self):
        prompt = self.cc_prompt.toPlainText().strip() or "(describe your change here)"
        QGuiApplication.clipboard().setText(
            f"{prompt}\n\nContext: this is for the ursoTTS desktop app, @ursotts/app.py (PySide6/Qt, laid out like "
            "ursoUMAP; texts go through T() with Korean in ursotts/i18n.py). Keep the web UI (ursotts/ui.py) and the "
            "pipeline working.")
        self.cc_write("  " + T("copied: paste it into the Claude panel in VS Code") + "\n", "dim")

    def restart(self):
        if not self.ok_to_close():
            return
        self._save_layout()
        self.player.stop()
        self.stop_claude()
        os.execv(sys.executable, [sys.executable, "-m", "ursotts", "app", *RESTART_ARGS])

    # ------------------------------------------------------------- navigation and switches
    def show_view(self, view):
        keys = [k for k, *_ in STEPS + TOOLS]
        view = view if view in keys else "speak"
        self.view = view
        self.stack.setCurrentIndex(self.pages[view])
        for lw in (self.nav, self.nav_tools):
            lw.blockSignals(True)
            hit = [i for i in range(lw.count()) if lw.item(i).data(Qt.UserRole) == view]
            lw.setCurrentRow(hit[0] if hit else -1)
            if not hit:
                lw.clearSelection()
            lw.blockSignals(False)
            lw.viewport().update()
        self.run_side.setText("▶  " + T(RUN_LABEL[view]))
        self.run_side.setEnabled(not self.busy or view == "claude")

    def update_nav(self):
        """Each item's gray line says where things stand."""
        subs, states = {}, {}
        if self.file_paths:
            subs["speak"] = T("{n} file(s) made this session").format(n=len(self.file_paths))
            states["speak"] = "done"
        if getattr(self, "voice_files", None) is not None and not self.voice_files:
            subs["speak"] = T("add your voice sample first")
        if self.script_dirty():
            subs["speak"] = T("unsaved changes in {name}").format(name=self.script_path.name)
        counts = getattr(self, "batch_counts", None)
        if counts:
            subs["batch"] = T("{n} scripts · {todo} to render").format(n=counts[0], todo=counts[1])
            states["batch"] = "done" if counts[0] and not counts[1] else ""
        for lw, pages in ((self.nav, STEPS), (self.nav_tools, TOOLS)):
            for i, (key, _m, _t, sub) in enumerate(pages):
                it = lw.item(i)
                it.setData(NAV_SUB, subs.get(key, T(sub)))
                it.setData(NAV_STATE, states.get(key, ""))
        self._fit_nav()
        QTimer.singleShot(0, self._fit_nav)

    def set_appearance(self, mode):
        self.appearance = mode
        apply_appearance(QApplication.instance(), mode)
        self._style()
        for w in (self.nav, self.nav_tools):
            w.viewport().update()
        self.highlighter.rehighlight()
        self.script.numbers.update()
        self._sync_segments()
        self._save_layout()

    def set_font_size(self, size):
        app = QApplication.instance()
        f = QFont(app.font())
        f.setPointSizeF(round(max(9.0, min(32.0, float(size))), 1))
        app.setFont(f)
        base = f.pointSizeF()
        for w in QApplication.allWidgets():
            k = w.property("fscale")
            if k:
                ff = QFont(f)
                ff.setPointSizeF(base * float(k))
                if w.property("fbold"):
                    ff.setWeight(QFont.DemiBold)
                w.setFont(ff)
        self._style()
        self._apply_editor_font()
        self.update_nav()
        self._sync_segments()
        self._set_status(T("Text size {size} pt").format(size=f"{base:g}"))
        QTimer.singleShot(1500, lambda: (not self.busy) and self._set_status())
        self._save_layout()

    def zoom(self, d):
        f = QApplication.instance().font()
        self.set_font_size(default_font_size() if d == 0 else f.pointSizeF() * (1.1 if d > 0 else 1 / 1.1))

    def _apply_editor_font(self):
        mono = QFont(MONO)
        mono.setPointSizeF(QApplication.font().pointSizeF() * 0.98)
        for ed in (self.script, self.logbox, self.cands, self.cc_prompt):
            ed.setFont(mono)
        self.script.refresh()

    def set_language(self, code):
        """Switch the interface language. The window is rebuilt; script, settings and the voice model are kept."""
        if code not in ("en", "ko") or code == LANG["code"]:
            self._sync_segments()
            return
        if self.busy or (self.cc_proc is not None and self.cc_proc.state() != QProcess.NotRunning):
            info(self, "ursoTTS", T("Please wait until the current task has finished, then switch the language."))
            self._sync_segments()
            return
        state = self._capture()
        LANG["code"] = code
        old = self.takeCentralWidget()
        self._build()
        if old is not None:
            old.deleteLater()
        self._restore(state)
        self.show_view(state["view"])
        self._save_layout()

    def toggle_language(self):
        self.set_language("ko" if LANG["code"] == "en" else "en")

    def _capture(self) -> dict:
        """Everything the user typed or chose, so a rebuild keeps it."""
        best = self.best_group.checkedButton()
        return dict(view=self.view, script=self.script.toPlainText(), lang=self.lang.currentIndex(),
                    en=self.cb_en.currentText(), ko=self.cb_ko.currentText(),
                    sliders={k: s.value() for k, (s, _lo, _hi) in self.style_sliders.items()}, seed=self.seed.text(),
                    autoplay=self.autoplay.isChecked(), term=self.term.text(), pron_lang=self.pron_lang.currentIndex(),
                    context=self.context.text(), cands=self.cands.toPlainText(), like=self.like.text(),
                    results=getattr(self, "last_results", None), best=best.property("spelling") if best else None,
                    src=self.src.text(), dst=self.dst.text(), force=self.force.isChecked(),
                    cc_prompt=self.cc_prompt.toPlainText(), cc_html=self.cc_out.toHtml(), cc_edit=self.cc_edit.isChecked(),
                    cc_continue=self.cc_continue.isChecked(), log_html=self.logbox.document().toHtml(),
                    split=self.split.sizes(), vsplit=self.vsplit.sizes(), out_visible=not self.outtabs.isHidden())

    def _restore(self, s: dict):
        self.script.blockSignals(True)
        self.script.setPlainText(s["script"])
        self.script.blockSignals(False)
        self.lang.setCurrentIndex(s["lang"])
        self.cb_en.setCurrentText(s["en"])
        self.cb_ko.setCurrentText(s["ko"])
        for k, val in s["sliders"].items():
            self.style_sliders[k][0].setValue(val)
        self.seed.setText(s["seed"])
        self.autoplay.setChecked(s["autoplay"])
        self.term.setText(s["term"])
        self.pron_lang.setCurrentIndex(s["pron_lang"])
        self.context.setText(s["context"])
        self.cands.setPlainText(s["cands"])
        self.like.setText(s["like"])
        if s["results"]:
            self._show_results(*s["results"])
            for b in self.best_group.buttons():
                b.setChecked(b.property("spelling") == s["best"])
        self.src.setText(s["src"])
        self.dst.setText(s["dst"])
        self.force.setChecked(s["force"])
        self.list_scripts()
        self.cc_prompt.setPlainText(s["cc_prompt"])
        self.cc_out.setHtml(s["cc_html"])
        (self.cc_edit if s["cc_edit"] and not FROZEN else self.cc_ask).setChecked(True)
        self.cc_continue.setChecked(s["cc_continue"])
        self.logbox.document().setHtml(s["log_html"])
        self.logbox.moveCursor(QTextCursor.End)
        self.split.setSizes(s["split"])
        self.vsplit.setSizes(s["vsplit"])
        self.outtabs.setVisible(s["out_visible"])
        self._update_title()

    def toggle_output(self):
        self.outtabs.setVisible(self.outtabs.isHidden())

    def about(self):
        d = QDialog(self)
        d.setWindowTitle(T("About ursoTTS"))
        lay = QVBoxLayout(d)
        lay.setContentsMargins(0, 0, 0, 16)
        img = QLabel()
        img.setPixmap(QPixmap(str(ASSETS / "about_400x400.png")))
        lay.addWidget(img)
        for text, k, bold in ((T("Voice cloning text-to-speech · version {v}").format(v=__version__), 1.0, True),
                              ("© 2026 Ursus (@ursomics) · " + T("MIT license (code)"), 0.85, False)):
            lab = scaled(QLabel(text), k, bold)
            lab.setAlignment(Qt.AlignCenter)
            lay.addWidget(lab)
        lay.addSpacing(6)
        lay.addWidget(row(None, button("GitHub", lambda: webbrowser.open("https://github.com/ursomics/ursotts")),
                          button("ursomics.com", lambda: webbrowser.open("https://ursomics.com")),
                          button(T("Close"), d.accept, primary=True), None, stretch=False))
        d.exec()

    # ------------------------------------------------------------- engine
    def _synth(self) -> Synthesizer:
        g = {k: round(lo + (hi - lo) * sl.value() / 100, 2) for k, (sl, lo, hi) in self.style_sliders.items()}
        seed = self.seed.text().strip()
        g["seed"] = int(seed) if seed.lstrip("-").isdigit() else None
        self.cfg["generation"].update(g)
        if self.synth is None:
            from .engine import make_engine
            print("[ursotts] loading the voice model (first time only)…")
            t0 = time.time()
            self.synth = Synthesizer(self.cfg, make_engine(self.cfg))
            print(f"[ursotts] voice model ready in {time.time() - t0:.1f} s")
            self.q.put(("call", self._set_status))
        self.synth.engine.update(**g)
        return self.synth

    def _voice_overrides(self):
        return {k: self.voice_files[cb.currentText()] for k, cb in (("en", self.cb_en), ("ko", self.cb_ko))
                if cb.currentText() in self.voice_files}

    def generate(self):
        text = self.script.toPlainText()
        if not text.strip():
            info(self, T("Speak"), T("Type or paste some text first."))
            return
        overrides = self._voice_overrides()
        if not overrides and self.cfg["engine"] != "dummy":
            error(self, T("Speak"), T("No voice found. Use “+ Add voice file…” to add a WAV or MP3 sample."))
            return
        run_cfg = {**self.cfg, "lang_mode": list(LANGS.values())[self.lang.currentIndex()]}

        def work():
            synth = self._synth()
            synth.voice_override, synth.voice_overrides = None, overrides
            out_dir = self.out_root / "app"
            out_dir.mkdir(parents=True, exist_ok=True)
            stem = time.strftime("app_%Y%m%d_%H%M%S")
            src = out_dir / f"{stem}.txt"
            src.write_text(text, encoding="utf-8")
            try:
                r = process_file(src, out_dir, synth, run_cfg, log=print)
            finally:
                synth.voice_overrides = {}
            made = [str(out_dir / f"{stem}{e}") for e in (".mp3", ".wav", ".srt") if (out_dir / f"{stem}{e}").exists()]
            self.q.put(("call", lambda: self._speak_done(r, made)))
        self.run(work, T("Generating narration…"))

    def _speak_done(self, r, made):
        for f in reversed(made):
            if f.endswith((".mp3", ".wav")):
                self.file_paths.insert(0, f)
                self.files.insertItem(0, Path(f).name)
        self.log(T("Made {secs} s of audio in {took} s → {folder}/").format(
            secs=r["seconds"], took=r["render_time"], folder=Path(made[0]).parent) + "\n", "accent")
        self.update_nav()
        if self.autoplay.isChecked() and made:
            self.player.play(made[0])

    def run_current(self):
        {"speak": self.generate, "pron": self.listen, "batch": self.render_batch,
         "claude": self.run_claude}.get(self.view, lambda: None)()

    # ------------------------------------------------------------- tasks
    def run(self, work, busy_text):
        if self.busy:
            info(self, "ursoTTS", T("Please wait: another task is still running."))
            return
        self.busy = True
        self._set_status(busy_text)
        self.busy_bar.show()
        for b in (self.gen_btn, self.listen_btn, self.batch_btn, self.run_side):
            b.setEnabled(False)
        if self.outtabs.isHidden():
            self.outtabs.show()

        def wrapper():
            writer = QueueWriter(self.q)
            try:
                with contextlib.redirect_stdout(writer), contextlib.redirect_stderr(writer):
                    work()
            except Exception as e:  # shown in the log instead of crashing the window
                self.q.put(("error", f"{type(e).__name__}: {e}\n"))
            finally:
                writer.close()
                self.q.put(("done", None))
        threading.Thread(target=wrapper, daemon=True).start()

    def _poll(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self.log(payload)
                elif kind == "live":
                    self.live(payload)
                elif kind == "error":
                    self.log(payload, "error")
                elif kind == "call":
                    payload()
                elif kind == "done":
                    self.busy = False
                    self._end_live()
                    self.busy_bar.hide()
                    for b in (self.gen_btn, self.listen_btn, self.batch_btn, self.run_side):
                        b.setEnabled(True)
                    self._set_status()
        except queue.Empty:
            pass

    @staticmethod
    def _fmt(tag):
        f = QTextCharFormat()
        color = {"accent": ACCENT if is_dark() else DEEP_CORAL, "error": "#d9534f", "dim": "#8a8a8a"}.get(tag)
        if color:
            f.setForeground(QColor(color))
        return f

    def log(self, text, tag=None):
        self._end_live()
        cur = self.logbox.textCursor()
        cur.movePosition(QTextCursor.End)
        cur.insertText(text, self._fmt(tag))
        self.logbox.setTextCursor(cur)
        self.logbox.ensureCursorVisible()

    def live(self, raw):
        """Generation progress on one line that updates in place."""
        m = PROGRESS_RE.search(raw)
        if m:
            tokens, speed = int(m.group(1)), m.group(2)
            text = "  " + T("generating… {tokens} tokens (≈{secs} s of speech)").format(
                tokens=tokens, secs=f"{tokens / 25:.1f}")      # Chatterbox makes about 25 tokens per second of speech
            if speed:
                text += " · " + T("{speed} tokens/s").format(speed=f"{float(speed):.1f}")
        else:
            text = "  " + raw.strip()[:120]
        cur = self.logbox.textCursor()
        cur.movePosition(QTextCursor.End)
        if not self._live:
            if cur.block().text():
                cur.insertText("\n")
            self._live = True
        cur.movePosition(QTextCursor.StartOfBlock, QTextCursor.KeepAnchor)
        cur.insertText(text, self._fmt("dim"))
        self.logbox.setTextCursor(cur)
        self.logbox.ensureCursorVisible()

    def _end_live(self):
        if self._live:
            self._live = False
            cur = self.logbox.textCursor()
            cur.movePosition(QTextCursor.End)
            cur.insertText("\n")

    def _set_status(self, busy: str | None = None):
        engine = self.cfg.get("engine", "chatterbox")
        model = T("voice model ready") if self.synth else T("voice model loads on first run")
        self.status_label.setText(busy or f"ursoTTS {__version__}  ·  {T('engine')}: {engine}  ·  {model}")

    def open_settings(self):
        path = (self.project / "config.yaml").resolve()
        if MAC:
            subprocess.Popen(["open", "-t", str(path)])
        elif WIN:
            os.startfile(str(path))  # noqa: S606
        else:
            subprocess.Popen(["xdg-open", str(path)])

    def create_launcher(self):
        from .launcher import make_launcher
        try:
            made = make_launcher(self.project)
        except (SystemExit, Exception) as e:
            error(self, T("Create launcher"), str(e))
            return
        where = "\n".join(short(p) for p in made)
        tip = (T("Open it from Applications in your home folder, or drag it to the Dock.") if MAC
               else T("Double-click it to open ursoTTS without a terminal."))
        self.log(T("Created launcher:") + f" {where}\n", "accent")
        info(self, T("Launcher created"), T("Created:") + f"\n{where}\n\n{tip}")

    # ------------------------------------------------------------- layout memory
    def _load_layout(self) -> dict:
        try:
            return json.loads(LAYOUT_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _restore_layout(self):
        d = self.layout_data
        if d.get("qt_geometry"):
            from PySide6.QtCore import QByteArray
            self.restoreGeometry(QByteArray.fromHex(d["qt_geometry"].encode()))
        else:
            self.resize(1320, 880)
        side = int(d.get("side_width") or max(290, self.fontMetrics().averageCharWidth() * 34))
        self.split.setSizes([side, max(600, self.width() - side)])
        out_h = int(d.get("output_height") or 170)
        self.vsplit.setSizes([max(300, self.height() - out_h), out_h])
        self.outtabs.setVisible(d.get("output", True))

    def _save_layout(self):
        try:
            shown = not self.outtabs.isHidden()
            data = {"qt_geometry": bytes(self.saveGeometry().toHex()).decode(), "view": self.view,
                    "side_width": self.split.sizes()[0], "output": shown,
                    "output_height": self.vsplit.sizes()[1] if shown else self.layout_data.get("output_height", 170),
                    "batch_src": str(as_path(self.src.text())), "batch_out": str(as_path(self.dst.text())),
                    "font_size": QApplication.instance().font().pointSizeF(), "appearance": self.appearance,
                    "lang": LANG["code"], "script": self.script.toPlainText(),
                    "script_path": str(self.script_path) if self.script_path else None,
                    "saved_text": self.saved_text if self.script_path else None}
            LAYOUT_FILE.parent.mkdir(parents=True, exist_ok=True)
            LAYOUT_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass

    def ok_to_close(self) -> bool:
        if self.busy and not ask(self, T("ursoTTS is still working"),
                                 T("Narration is still being made. Quit anyway and stop it?"), default_yes=False):
            return False
        return self.confirm_unsaved()

    def closeEvent(self, event):
        if not self.ok_to_close():
            event.ignore()
            return
        self._save_layout()
        self.stop_claude()
        self.player.stop()
        shutil.rmtree(self._img_dir, ignore_errors=True)
        event.accept()


# ------------------------------------------------------------------------------------------- start-up
def app_icon() -> QIcon:
    icon = QIcon()
    prefix = "mac_icon" if MAC else "icon"
    for size in (16, 24, 32, 48, 64, 128, 256, 512):
        f = ASSETS / "icons" / f"{prefix}_{size}.png"
        if f.exists():
            icon.addFile(str(f), QSize(size, size))
    return icon


def register_brand_fonts() -> None:
    """Load the bundled Poppins for this app only (no install) and pick the code font."""
    global SANS, MONO
    loaded = set()
    for f in sorted(FONTS_DIR.glob("*.ttf")):
        fid = QFontDatabase.addApplicationFont(str(f))
        if fid >= 0:
            loaded.update(QFontDatabase.applicationFontFamilies(fid))
    families = set(QFontDatabase.families())
    SANS = "Poppins" if "Poppins" in loaded | families else QFontDatabase.systemFont(QFontDatabase.GeneralFont).family()
    for name in ("Menlo", "SF Mono", "Consolas", "DejaVu Sans Mono", "Liberation Mono"):
        if name in families:
            MONO = name
            break
    else:
        MONO = QFontDatabase.systemFont(QFontDatabase.FixedFont).family()


def set_macos_app_name(name: str = "ursoTTS") -> None:
    """Show `name` instead of "python3.x" in the macOS menu bar when running from Python. Harmless if it fails."""
    if not MAC or FROZEN:
        return
    try:
        import ctypes
        import ctypes.util
        objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
        ctypes.cdll.LoadLibrary(ctypes.util.find_library("Foundation"))
        objc.objc_getClass.restype = objc.sel_registerName.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = objc.sel_registerName.argtypes = [ctypes.c_char_p]
        vp = ctypes.c_void_p

        def send(res, *argtypes):
            # objc_msgSend must be called through the exact prototype (required on Apple Silicon)
            return ctypes.cast(objc.objc_msgSend, ctypes.CFUNCTYPE(res, vp, vp, *argtypes))
        sel = objc.sel_registerName

        def nsstr(s):
            return send(vp, ctypes.c_char_p)(objc.objc_getClass(b"NSString"), sel(b"stringWithUTF8String:"), s.encode())
        pinfo = send(vp)(objc.objc_getClass(b"NSProcessInfo"), sel(b"processInfo"))
        if pinfo:
            send(None, vp)(pinfo, sel(b"setProcessName:"), nsstr(name))
        bundle = send(vp)(objc.objc_getClass(b"NSBundle"), sel(b"mainBundle"))
        info_dict = send(vp)(bundle, sel(b"infoDictionary"))
        responds = send(ctypes.c_bool, vp)
        if info_dict and responds(info_dict, sel(b"respondsToSelector:"), sel(b"setObject:forKey:")):
            send(None, vp, vp)(info_dict, sel(b"setObject:forKey:"), nsstr(name), nsstr("CFBundleName"))
    except Exception:
        pass


def launch(cfg: dict, restart_args: list[str] | None = None):
    RESTART_ARGS[:] = restart_args or []
    set_macos_app_name("ursoTTS")
    if hasattr(Qt, "HighDpiScaleFactorRoundingPolicy") and QApplication.instance() is None:
        QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    qt = QApplication.instance() or QApplication(sys.argv[:1])
    qt.setApplicationName("ursoTTS")
    qt.setApplicationDisplayName("ursoTTS")
    qt.setOrganizationName("Ursomics")
    qt.setWindowIcon(app_icon())
    register_brand_fonts()
    saved = {}
    with contextlib.suppress(OSError, ValueError):
        saved = json.loads(LAYOUT_FILE.read_text(encoding="utf-8"))
    f = QFont(SANS)
    f.setPointSizeF(float(saved.get("font_size") or default_font_size()))
    qt.setFont(f)
    apply_appearance(qt, saved.get("appearance", "system"))
    splash = QSplashScreen(QPixmap(str(ASSETS / "splash_960x480.png")))
    splash.show()
    qt.processEvents()
    started = time.time()
    window = App(cfg)

    def reveal_main():
        window.show()
        window.raise_()
        window.activateWindow()
        splash.finish(window)
    QTimer.singleShot(max(0, int(1200 - (time.time() - started) * 1000)), reveal_main)
    return qt.exec()
