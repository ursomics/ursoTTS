"""Web interface: `ursotts ui` opens it at http://127.0.0.1:7860

Laid out like the desktop app: a sidebar with the three steps (Speak,
Pronunciation, Batch), a button that runs the open page, and switches for
text size, theme (Light / Auto / Dark) and interface language (EN / 한국어).
The pages themselves are Gradio tabs whose tab bar is hidden; the sidebar is
plain HTML driven by the small script in HEAD_JS.
"""
from __future__ import annotations

import html
import re
import time
from pathlib import Path

import gradio as gr
import yaml

from . import __version__, audio
from .i18n import KO
from .pipeline import Synthesizer, missing_voices, plan_batch, process_file, run_batch
from .text import Speech, render_say
from .shared import (AUDIO_EXTS, CORAL, CREAM, DEEP_CORAL, INK, LANGS, LINE_DARK, LINE_LIGHT,
                     MAX_CANDIDATES, MUTED_DARK, MUTED_LIGHT, SOFT_CORAL, SURFACE_DARK, WHITE,
                     UserError, list_folders, suggest_spellings, upsert_pronunciation)
from .shared import prepare_sample as _prepare_sample


def tr(text: str, lang: str) -> str:
    """Korean text for `text` when the interface is in Korean (English is the key)."""
    return KO.get(text, text) if lang == "ko" else text


def prepare_sample(path, out_dir):
    try:
        return _prepare_sample(path, out_dir)
    except UserError as e:
        raise gr.Error(str(e))


ASSETS = Path(__file__).parent / "assets"
YOUTUBE, WEBSITE, GITHUB = "https://youtube.com/@ursomics", "https://ursomics.com", "https://github.com/ursomics"
WEB = ASSETS / "web"
FAVICON = WEB / "favicon-32x32.png"
GRADIO_6 = int(gr.__version__.split(".")[0]) >= 6

CONFIG_VOICES = "My saved voices"
OWN_VOICE = "Record or upload a new sample"
SCRIPT_HINT = ("Paste your narration here.\n\n"
               "Blank line = paragraph pause. [pause 1.5] = pause in seconds. "
               "Lines starting with # are skipped.")

# key, title, gray line, label of the run button, id of the page's main button
STEPS = [("speak", "Speak", "Script → WAV, MP3 and subtitles", "Generate narration", "speak-go"),
         ("pron", "Pronunciation", "Compare spellings by ear", "Listen to all", "pron-listen"),
         ("batch", "Batch", "A whole folder of scripts", "Render all scripts", "batch-run")]


def _data_uri(path: Path) -> str:
    import base64
    try:
        return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()
    except OSError:
        return ""


MARK = _data_uri(WEB / "mark_192.png")
MARK_SMALL = _data_uri(WEB / "mark_96.png")


def sidebar_html(lang: str) -> str:
    """The sidebar. Rebuilt in the other language when the language switch is used."""
    e = lambda s: html.escape(tr(s, lang))  # noqa: E731
    items = "".join(
        f'<div class="urso-nav-item" data-idx="{i}" data-btn="{btn}" data-run="{e(run)}" role="button" tabindex="0">'
        f'<span class="urso-num">{i + 1}</span><span class="urso-nav-text"><b>{e(title)}</b>'
        f'<small>{e(sub)}</small></span></div>'
        for i, (_k, title, sub, run, btn) in enumerate(STEPS))
    seg = lambda attr, opts: '<div class="urso-seg">' + "".join(  # noqa: E731
        f'<button type="button" {attr}="{v}" class="{cls}">{label}</button>' for v, label, cls in opts) + "</div>"
    return f"""
<div id="urso-side" data-lang="{lang}">
  <div class="urso-brand"><img src="{MARK}" alt="ursoTTS">
    <div><div class="urso-word"><span class="urso-a">urso</span><span class="urso-b">TTS</span></div>
    <div class="urso-tagline">{e("Voice cloning · text-to-speech")}</div></div></div>
  <div class="urso-group">{e("NARRATION")}</div>
  {items}
  <button type="button" class="urso-run">▶  {e(STEPS[0][3])}</button>
  <div class="urso-fill"></div>
  <div class="urso-line"></div>
  <div class="urso-group">{e("TEXT SIZE")}</div>
  {seg("data-size", [("0.9", "A", "s"), ("1", "A", "m"), ("1.15", "A", "l")])}
  <div class="urso-group">{e("THEME")}</div>
  {seg("data-theme", [("light", e("☀︎ Light"), ""), ("system", e("Auto"), ""), ("dark", e("☾ Dark"), "")])}
  <div class="urso-group">{e("LANGUAGE")}</div>
  {seg("data-lang", [("en", "EN", ""), ("ko", "한국어", "")])}
  <div class="urso-small">ursoTTS {__version__} · © 2026 Ursus (@ursomics)</div>
</div>"""


def footer_html(lang: str) -> str:
    return f"""
<div class="urso-foot">
  <div>{html.escape(tr("Only clone your own voice, or a voice you have permission to use.", lang))}</div>
  <div class="urso-credit">Made with <img src="{MARK_SMALL}" alt="ursoTTS"> by
    <a href="{GITHUB}" target="_blank" rel="noopener">ursomics@GitHub</a> ·
    <a href="{WEBSITE}" target="_blank" rel="noopener">ursomics.com</a> ·
    <a href="{YOUTUBE}" target="_blank" rel="noopener">@ursomics</a></div>
</div>"""


CSS = f"""
html {{ overflow-y: scroll; scrollbar-gutter: stable; }}
.gradio-container {{ width: 100% !important; max-width: 1400px !important; margin: 0 auto; }}
footer {{ display: none !important; }}
.urso-hidden {{ display: none !important; }}
#urso-layout {{ gap: 28px; align-items: stretch; flex-wrap: nowrap; }}
#urso-side-col {{ position: sticky; top: 12px; align-self: flex-start; }}
#urso-side {{ display: flex; flex-direction: column; gap: 8px; min-height: calc(100vh - 40px);
             font-family: Poppins, system-ui, sans-serif; padding: 18px 6px 10px; }}
.urso-brand {{ display: flex; gap: 12px; align-items: center; margin-bottom: 10px; }}
.urso-brand img {{ width: 44px; height: 44px; }}
.urso-word {{ font-size: 1.35rem; line-height: 1.1; }}
.urso-a {{ font-weight: 700; color: {INK}; }}
.dark .urso-a {{ color: {WHITE}; }}
.urso-b {{ font-weight: 800; color: {CORAL}; }}
.urso-tagline {{ color: {MUTED_LIGHT}; font-size: 0.82rem; }}
.dark .urso-tagline {{ color: {MUTED_DARK}; }}
.urso-group {{ color: #8a8a8a; font-weight: 700; letter-spacing: 0.08em; font-size: 0.72rem; margin: 10px 0 2px; }}
.urso-nav-item {{ display: flex; gap: 12px; align-items: center; padding: 10px 10px; border-radius: 10px;
                 cursor: pointer; user-select: none; }}
.urso-nav-item:hover {{ background: rgba(217,119,87,0.08); }}
.urso-nav-item.active {{ background: rgba(217,119,87,0.14); }}
.urso-num {{ flex: none; width: 26px; height: 26px; border-radius: 50%; display: grid; place-items: center;
            font-size: 0.78rem; font-weight: 700; border: 1.5px solid #9a8f86; color: #9a8f86; }}
.urso-nav-item.active .urso-num {{ background: {CORAL}; border-color: {CORAL}; color: #fff; }}
.urso-nav-text {{ display: flex; flex-direction: column; line-height: 1.25; }}
.urso-nav-text b {{ font-weight: 600; font-size: 0.95rem; }}
.urso-nav-text small {{ color: {MUTED_LIGHT}; font-size: 0.75rem; }}
.dark .urso-nav-text small {{ color: {MUTED_DARK}; }}
.urso-run {{ margin-top: 6px; background: {CORAL}; color: #fff; border: none; border-radius: 8px; padding: 9px 10px;
            font-weight: 600; font-family: inherit; cursor: pointer; }}
.urso-run:hover {{ background: {DEEP_CORAL}; }}
.urso-fill {{ flex: 1; min-height: 24px; }}
.urso-line {{ height: 1px; background: {LINE_LIGHT}; margin: 4px 0; }}
.dark .urso-line {{ background: {LINE_DARK}; }}
.urso-seg {{ display: flex; gap: 3px; padding: 3px; border-radius: 9px; background: rgba(120,100,90,0.10); }}
.urso-seg button {{ flex: 1; border: none; background: transparent; color: #8a8a8a; border-radius: 7px;
                   padding: 5px 4px; font-family: inherit; font-size: 0.85rem; cursor: pointer; }}
.urso-seg button:hover {{ color: inherit; }}
.urso-seg button.on {{ background: {WHITE}; color: {INK}; font-weight: 600; box-shadow: 0 1px 2px rgba(0,0,0,0.08); }}
.dark .urso-seg button.on {{ background: {SURFACE_DARK}; color: {CREAM}; }}
.urso-seg button.s {{ font-size: 0.72rem; }}
.urso-seg button.l {{ font-size: 1.05rem; }}
.urso-small {{ color: #8a8a8a; font-size: 0.72rem; margin-top: 8px; }}
#urso-pages > .tab-wrapper, #urso-pages .tab-container, #urso-pages [role=tablist] {{ display: none !important; }}
.urso-h1 h1, .urso-h1 h2 {{ font-family: Poppins, system-ui, sans-serif; font-weight: 600; margin: 14px 0 0 !important; }}
.urso-sub, .urso-sub * {{ color: {MUTED_LIGHT} !important; }}
.dark .urso-sub {{ color: {MUTED_DARK} !important; }}
.dark .urso-sub p {{ color: {MUTED_DARK} !important; }}
.urso-card {{ border: 1px solid {LINE_LIGHT} !important; border-radius: 12px !important; padding: 14px 16px !important;
             background: {WHITE}; }}
.dark .urso-card {{ border-color: {LINE_DARK} !important; background: {SURFACE_DARK}; }}
.urso-card-title h3 {{ font-family: Poppins, system-ui, sans-serif; font-weight: 600; margin: 0 !important; }}
.urso-note, .urso-note * {{ color: {MUTED_LIGHT} !important; font-size: 0.88rem; }}
.dark .urso-note {{ color: {MUTED_DARK} !important; }}
.dark .urso-note p {{ color: {MUTED_DARK} !important; }}
.dark .urso-note strong {{ color: {MUTED_DARK} !important; }}
.urso-foot {{ color: {MUTED_LIGHT}; font-size: 0.85rem; text-align: center; padding: 18px 0 8px; line-height: 1.9; }}
.urso-credit img {{ display: inline-block !important; height: 20px !important; width: 20px !important;
                   vertical-align: -5px !important; margin: 0 2px !important; }}
.urso-credit a {{ color: {DEEP_CORAL}; text-decoration: none; font-weight: 600; }}
.dark .urso-foot {{ color: {MUTED_DARK}; }}
.dark .urso-credit a {{ color: {CORAL}; }}
@media (max-width: 820px) {{
  #urso-layout {{ flex-wrap: wrap; }}
#urso-side-col {{ position: static; width: 100%; }}
  #urso-side {{ min-height: 0; }}
.urso-fill {{ display: none; }}
}}
"""

HEAD_JS = """
<script>
(function () {
  const store = (k, v) => { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); }
                            catch (e) { return null; } };
  const state = { page: Number(store("ursotts-page") || 0) };
  const side = () => document.getElementById("urso-side");
  function applyTheme(mode) {
    const dark = mode === "dark" || (mode === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
    document.body.classList.toggle("dark", dark);
    document.documentElement.style.background = dark ? "#1B1B1B" : "";
  }
  function applySize(z) { const c = document.querySelector(".gradio-container"); if (c) c.style.zoom = z; }
  function sync() {
    const s = side(); if (!s) return;
    const items = s.querySelectorAll(".urso-nav-item");
    const flip = (el, cls, on) => { if (el.classList.contains(cls) !== on) el.classList.toggle(cls, on); };
    items.forEach((it, i) => flip(it, "active", i === state.page));
    const it = items[state.page], run = s.querySelector(".urso-run");
    if (it && run && run.textContent !== "▶  " + it.dataset.run) run.textContent = "▶  " + it.dataset.run;
    const theme = store("ursotts-theme") || "system", size = store("ursotts-size") || "1";
    s.querySelectorAll("[data-theme]").forEach(b => flip(b, "on", b.dataset.theme === theme));
    s.querySelectorAll("[data-size]").forEach(b => flip(b, "on", b.dataset.size === size));
    s.querySelectorAll("[data-lang]").forEach(b => flip(b, "on", b.dataset.lang === s.dataset.lang));
  }
  function showPage(i) {
    state.page = i; store("ursotts-page", String(i));
    const tabs = document.querySelectorAll("#urso-pages button[role=tab]");
    if (tabs[i]) tabs[i].click();
    sync(); window.scrollTo({ top: 0 });
  }
  document.addEventListener("click", (e) => {
    const nav = e.target.closest(".urso-nav-item");
    if (nav) return showPage(Number(nav.dataset.idx));
    if (e.target.closest(".urso-run")) {
      const it = document.querySelectorAll("#urso-side .urso-nav-item")[state.page];
      const b = it && document.getElementById(it.dataset.btn);
      return b && b.click();
    }
    const th = e.target.closest("#urso-side [data-theme]");
    if (th) { store("ursotts-theme", th.dataset.theme); applyTheme(th.dataset.theme); return sync(); }
    const sz = e.target.closest("#urso-side [data-size]");
    if (sz) { store("ursotts-size", sz.dataset.size); applySize(sz.dataset.size); return sync(); }
    const lg = e.target.closest("#urso-side [data-lang]");
    if (lg) { store("ursotts-lang", lg.dataset.lang); const h = document.getElementById("lang-" + lg.dataset.lang);
              return h && h.click(); }
  });
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change",
    () => applyTheme(store("ursotts-theme") || "system"));
  let started = false, queued = false;
  new MutationObserver(() => { if (queued) return; queued = true; requestAnimationFrame(() => { queued = false; tick(); }); })
    .observe(document.documentElement, { childList: true, subtree: true });
  function tick() {
    const s = side(); if (!s) return;
    if (!started && document.querySelectorAll("#urso-pages button[role=tab]").length) {
      started = true;
      applyTheme(store("ursotts-theme") || "system"); applySize(store("ursotts-size") || "1");
      showPage(state.page);
      if ((store("ursotts-lang") || "en") === "ko" && s.dataset.lang !== "ko") {
        const h = document.getElementById("lang-ko"); if (h) setTimeout(() => h.click(), 50);
      }
    }
    sync();
  }
})();
</script>
"""


def _theme():
    """Cream page in light mode, ink page in dark mode; coral for actions."""
    return gr.themes.Base(
        primary_hue=gr.themes.colors.orange, neutral_hue=gr.themes.colors.stone,
        font=[gr.themes.GoogleFont("Poppins"), "system-ui", "sans-serif"],
        radius_size=gr.themes.sizes.radius_md,
    ).set(
        body_background_fill=CREAM, body_background_fill_dark=INK,
        background_fill_primary=WHITE, background_fill_primary_dark=SURFACE_DARK,
        background_fill_secondary=CREAM, background_fill_secondary_dark=INK,
        body_text_color=INK, body_text_color_dark=CREAM,
        body_text_color_subdued=MUTED_LIGHT, body_text_color_subdued_dark=MUTED_DARK,
        block_background_fill=WHITE, block_background_fill_dark=SURFACE_DARK,
        block_border_color=LINE_LIGHT, block_border_color_dark=LINE_DARK,
        border_color_primary=LINE_LIGHT, border_color_primary_dark=LINE_DARK,
        block_label_text_color=MUTED_LIGHT, block_label_text_color_dark=MUTED_DARK,
        block_title_text_color=INK, block_title_text_color_dark=CREAM,
        input_background_fill=WHITE, input_background_fill_dark=INK,
        input_border_color=LINE_LIGHT, input_border_color_dark=LINE_DARK,
        input_border_color_focus=CORAL, input_border_color_focus_dark=CORAL,
        button_primary_background_fill=CORAL, button_primary_background_fill_dark=CORAL,
        button_primary_background_fill_hover=DEEP_CORAL,
        button_primary_background_fill_hover_dark=DEEP_CORAL,
        button_primary_text_color=WHITE, button_primary_text_color_dark=WHITE,
        button_secondary_background_fill=SOFT_CORAL, button_secondary_background_fill_dark=LINE_DARK,
        button_secondary_background_fill_hover="#EBB8A3",
        button_secondary_background_fill_hover_dark="#4A413C",
        button_secondary_text_color=INK, button_secondary_text_color_dark=CREAM,
        slider_color=CORAL, slider_color_dark=CORAL,
        checkbox_background_color_selected=CORAL, checkbox_background_color_selected_dark=CORAL,
        checkbox_label_background_fill=CREAM, checkbox_label_background_fill_dark=INK,
        checkbox_label_background_fill_hover="#F3E4D7", checkbox_label_background_fill_hover_dark="#2E2825",
        checkbox_label_background_fill_selected=SOFT_CORAL,
        checkbox_label_background_fill_selected_dark="#4A3229",
        checkbox_label_border_color=LINE_LIGHT, checkbox_label_border_color_dark=LINE_DARK,
        color_accent=CORAL, color_accent_soft=SOFT_CORAL, color_accent_soft_dark=LINE_DARK,
    )


def build_app(cfg: dict) -> gr.Blocks:
    out_root = Path(cfg.get("ui_output", "output"))
    shared: dict = {"synth": None}

    def get_synth() -> Synthesizer:
        if shared["synth"] is None:
            from .engine import make_engine
            t0 = time.time()
            shared["synth"] = Synthesizer(cfg, make_engine(cfg))
            shared["load_time"] = time.time() - t0
            print(f"[ursotts] voice model ready in {shared['load_time']:.1f} s")
        return shared["synth"]

    def apply_settings(exag, cfgw, temp, seed) -> Synthesizer:
        seed = None if seed in (None, "") else int(seed)
        gen = dict(exaggeration=exag, cfg_weight=cfgw, temperature=temp, seed=seed)
        cfg["generation"].update(gen)
        synth = get_synth()
        synth.engine.update(**gen)
        return synth

    root = Path.cwd()
    configured = cfg["voices"] or {}
    voices_dir = (Path(next(iter(configured.values()))).parent if configured
                  else (root / "voices"))

    def voice_choices():
        files = sorted(f for f in voices_dir.glob("*") if f.suffix.lower() in AUDIO_EXTS) \
            if voices_dir.is_dir() else []
        return [(f.name, str(f)) for f in files]

    def default_voice(lang):
        v = configured.get(lang)
        return v if v and Path(v).exists() else next((c[1] for c in voice_choices()), None)

    def refresh_voices(en, ko):
        ch = voice_choices()
        vals = [c[1] for c in ch]
        return (gr.update(choices=ch, value=en if en in vals else default_voice("en")),
                gr.update(choices=ch, value=ko if ko in vals else default_voice("ko")))

    def speak(text, lang_mode, voice_mode, voice_en, voice_ko, own_voice, exag, cfgw, temp, seed, ui):
        if not (text or "").strip():
            raise gr.Error(tr("Type or paste some text first.", ui))
        synth_voice, overrides = None, {}
        if voice_mode == OWN_VOICE:
            if not own_voice:
                raise gr.Error(tr("Record or upload a voice sample first, or choose My saved voices.", ui))
            synth_voice = prepare_sample(own_voice, out_root / "ui" / "samples")
        else:
            overrides = {k: v for k, v in {"en": voice_en, "ko": voice_ko}.items()
                         if v and Path(v).exists()}
            if not overrides and cfg["engine"] != "dummy":
                raise gr.Error(tr("No saved voice found. Put a WAV or MP3 sample in the voices folder, "
                                  "or record one with Record or upload a new sample.", ui))
        synth = apply_settings(exag, cfgw, temp, seed)
        synth.voice_override, synth.voice_overrides = synth_voice, overrides
        run_cfg = {**cfg, "lang_mode": LANGS.get(lang_mode, lang_mode)}

        out_dir = out_root / "ui"
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = time.strftime("ui_%Y%m%d_%H%M%S")
        src = out_dir / f"{stem}.txt"
        src.write_text(text, encoding="utf-8")
        try:
            r = process_file(src, out_dir, synth, run_cfg, log=lambda *_: None)
        finally:
            synth.voice_override, synth.voice_overrides = None, {}
        files = [str(p) for p in (out_dir / f"{stem}{ext}" for ext in (".wav", ".mp3", ".srt", ".txt"))
                 if p.exists()]
        note = tr("Made **{secs} s** of audio in {took} s. Saved in `{folder}/` as `{stem}`.", ui).format(
            secs=r["seconds"], took=r["render_time"], folder=out_dir, stem=stem)
        if shared.pop("load_time", None) is not None:
            note += " " + tr("(First run: the voice model was loaded, so this one took longer.)", ui)
        return files[0], files, note

    def save_sample(own_voice, name, en, ko, ui):
        if not own_voice:
            raise gr.Error(tr("Record or upload a voice sample first.", ui))
        safe = re.sub(r"[^\w\-]+", "_", (name or "").strip()).strip("_")
        if not safe:
            raise gr.Error(tr("Type a name for this voice, for example my_voice_en.", ui))
        prepared = prepare_sample(own_voice, out_root / "ui" / "samples")
        voices_dir.mkdir(parents=True, exist_ok=True)
        target = voices_dir / f"{safe}.wav"
        target.write_bytes(Path(prepared).read_bytes())
        u_en, u_ko = refresh_voices(en, ko)
        return u_en, u_ko, tr("Saved as **{name}** in your voices folder. Choose it under My saved voices.",
                              ui).format(name=target.name)

    def folder_updates(src_value, out_value):
        sf, of = list_folders(root, need_scripts=True), list_folders(root)
        return (gr.update(choices=sf, value=src_value if src_value else (sf[0] if sf else None)),
                gr.update(choices=of, value=out_value))

    def show_scripts(folder, ui="en"):
        d = root / (folder or "")
        if not folder or not d.is_dir():
            return "*" + tr("Choose a scripts folder.", ui) + "*"
        names = sorted(f.name for f in d.iterdir() if f.suffix.lower() in {".txt", ".md"})
        if not names:
            return tr("No .txt or .md scripts in `{folder}/`.", ui).format(folder=folder)
        shown = ", ".join(f"`{n}`" for n in names[:12]) + (" …" if len(names) > 12 else "")
        return tr("**{n} script(s)** in `{folder}/`: {shown}", ui).format(n=len(names), folder=folder, shown=shown)

    def create_folder(new_name, src_value, ui):
        rel = (new_name or "").strip().strip("/")
        if not rel or rel.startswith("~") or Path(rel).is_absolute() or ".." in Path(rel).parts:
            raise gr.Error(tr("Type a folder name inside this project, for example output/episode1.", ui))
        (root / rel).mkdir(parents=True, exist_ok=True)
        u_src, u_out = folder_updates(src_value, rel)
        return u_src, u_out, gr.update(value=""), tr("Created `{folder}/`.", ui).format(folder=rel)

    def batch(src, out, force, ui):
        src_p, out_p = Path((src or "").strip() or "scripts"), Path((out or "").strip() or "output")
        if not src_p.exists():
            raise gr.Error(tr("Folder not found:", ui) + f" {src_p}")
        files, todo, keys = plan_batch(cfg, src_p, out_p, force)
        if not files:
            return tr("No .txt or .md scripts in `{folder}/`.", ui).format(folder=src_p)
        if not todo:
            return tr("All {n} scripts are up to date. Tick “Render everything again” to make them again.",
                      ui).format(n=len(files))
        if missing_voices(cfg):
            raise gr.Error(tr("Voice sample not found:", ui) + " "
                           + ", ".join(Path(m).name for m in missing_voices(cfg)))
        synth = get_synth()
        synth.voice_override, synth.voice_overrides = None, {}
        lines: list[str] = []
        results = run_batch(cfg, synth, todo, out_p, keys, log=lines.append)
        ok = sum("error" not in r for r in results)
        lines.append("\n" + tr("Rendered {ok} of {n} scripts. Files are in {folder}/.", ui).format(
            ok=ok, n=len(todo), folder=out_p))
        return "\n".join(lines)

    def lab_suggest(term, lang_code, ui):
        if not term.strip():
            raise gr.Error(tr("Type a word first, for example DNA or NANOG.", ui))
        return "\n".join(suggest_spellings(term, cfg, lang_code))

    def lab_listen(term, lang_code, context, candidates, ui):
        cands = [c.strip() for c in (candidates or "").splitlines() if c.strip()][:MAX_CANDIDATES]
        if not cands:
            raise gr.Error(tr("Add at least one spelling, or click Suggest spellings.", ui))
        if missing_voices(cfg):
            raise gr.Error(tr("Voice sample not found:", ui) + " " + ", ".join(missing_voices(cfg)))
        context = context if "{word}" in (context or "") else "{word}"
        synth = get_synth()
        synth.voice_override = None
        lab = out_root / "ui" / "pronunciation"
        lab.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"\W+", "_", term.strip()) or "word"
        players = []
        for i in range(MAX_CANDIDATES):
            if i < len(cands):
                sentence = context.replace("{word}", render_say(cands[i]))
                wav = audio.peak_normalize(synth.chunk_audio(Speech(sentence, lang_code, [sentence])))
                path = lab / f"{slug}_{i + 1}.wav"
                audio.write_wav(path, wav, synth.sr)
                players.append(gr.update(value=str(path), label=f"{i + 1}. {cands[i]}", visible=True))
            else:
                players.append(gr.update(value=None, visible=False))
        pick = gr.update(choices=[f"{i + 1}. {c}" for i, c in enumerate(cands)], value=None)
        return [*players, pick]

    def lab_save(term, lang_code, choice, like, ui):
        if not choice:
            raise gr.Error(tr("Listen to the versions and choose the best one first.", ui))
        term = term.strip()
        spelling = choice.split(". ", 1)[1]
        path = Path(cfg.get("pronunciations_path") or "pronunciations.yaml")
        upsert_pronunciation(path, lang_code, term, spelling, like or "")
        cfg["pronunciation_table"] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return tr("Saved {term} → {choice} (the voice reads “{say}”). Scripts that use it are made again "
                  "on the next batch.", ui).format(term=term, choice=spelling, say=render_say(spelling))

    # Every piece of text that changes with the interface language: (component, {property: English}).
    texts: list[tuple] = []

    def L(component, **props):
        texts.append((component, props))
        return component

    def card(title, desc=None, elem_id=None):
        col = gr.Column(elem_classes="urso-card", elem_id=elem_id)
        with col:
            L(gr.Markdown("### " + title, elem_classes="urso-card-title"), value="### " + title)
            if desc:
                L(gr.Markdown(desc, elem_classes="urso-note"), value=desc)
        return col

    def page_head(title, sub):
        L(gr.Markdown("# " + title, elem_classes="urso-h1"), value="# " + title)
        L(gr.Markdown(sub, elem_classes="urso-sub"), value=sub)

    g = cfg["generation"]
    style = {} if GRADIO_6 else {"theme": _theme(), "css": CSS, "head": HEAD_JS}
    with gr.Blocks(title="ursoTTS", **style) as app:
        ui_lang = gr.State("en")
        with gr.Row(elem_id="urso-layout", equal_height=False):
            with gr.Column(scale=0, min_width=250, elem_id="urso-side-col"):
                side = gr.HTML(sidebar_html("en"))
                lang_en = gr.Button("EN", elem_id="lang-en", elem_classes="urso-hidden")
                lang_ko = gr.Button("KO", elem_id="lang-ko", elem_classes="urso-hidden")
            with gr.Column(scale=1, min_width=480):
                with gr.Tabs(elem_id="urso-pages"):
                    # ------------------------------------------------------------ Speak
                    with gr.Tab("Speak", id="speak"):
                        page_head("Speak", "Write or paste a script, pick the voices, and make the narration "
                                           "(WAV, MP3 for YouTube, and SRT subtitles).")
                        with card("Script", "Lines starting with # are notes. [pause 1.5] adds a pause in seconds; "
                                            "a blank line is a pause between paragraphs. "
                                            "@lang en / ko fixes the language."):
                            text = L(gr.Textbox(show_label=False, lines=12, placeholder=SCRIPT_HINT,
                                                elem_id="speak-script"), placeholder=SCRIPT_HINT)
                            with gr.Row():
                                gr.HTML("")
                                go = L(gr.Button("Generate narration", variant="primary", elem_id="speak-go",
                                                 scale=0, min_width=220), value="Generate narration")
                        with gr.Row(equal_height=False):
                            with card("Voice and language", elem_id="speak-voice-card", desc="Auto reads each sentence in its own language. "
                                                            "Each language can use its own recording of your voice."):
                                lang_choices = [(name, name) for name in LANGS]
                                lang = L(gr.Dropdown(lang_choices, value="Auto (English + Korean)",
                                                     label="Language", elem_id="speak-lang"),
                                         label="Language", choices=lang_choices)
                                mode_choices = [(CONFIG_VOICES, CONFIG_VOICES), (OWN_VOICE, OWN_VOICE)]
                                voice_mode = L(gr.Radio(mode_choices, value=CONFIG_VOICES, label="Voice",
                                                        elem_id="speak-voice"), label="Voice", choices=mode_choices)
                                with gr.Group(visible=True, elem_id="speak-saved") as saved_box:
                                    with gr.Row(equal_height=True):
                                        voice_en = L(gr.Dropdown(voice_choices(), value=default_voice("en"),
                                                                 label="English voice", scale=4), label="English voice")
                                        voice_ko = L(gr.Dropdown(voice_choices(), value=default_voice("ko"),
                                                                 label="Korean voice", scale=4), label="Korean voice")
                                    refresh_v = L(gr.Button("↻ Refresh list", size="sm"), value="↻ Refresh list")
                                with gr.Group(visible=False, elem_id="speak-own-voice") as own_box:
                                    own_voice = L(gr.Audio(sources=["microphone", "upload"], type="filepath",
                                                           format="wav", label="Voice sample: 10–30 seconds of clear speech"),
                                                  label="Voice sample: 10–30 seconds of clear speech")
                                    with gr.Row(equal_height=True):
                                        sample_name = L(gr.Textbox(label="Keep as", placeholder="my_voice_en", scale=4),
                                                        label="Keep as")
                                        save_v = L(gr.Button("Save to my voices", scale=2), value="Save to my voices")
                                    sample_note = gr.Markdown()
                            with card("Output files", "Listen here, and download the WAV, MP3 and subtitles.", "speak-out-card"):
                                player = L(gr.Audio(label="Narration", type="filepath", interactive=False,
                                                    elem_id="speak-player"), label="Narration")
                                files = L(gr.File(label="Download", file_count="multiple", interactive=False,
                                                  elem_id="speak-files"), label="Download")
                                note = gr.Markdown()
                        with card("Speaking style", "Small changes go a long way. The same seed gives the same take.", "speak-style"):
                            with gr.Row():
                                exag = L(gr.Slider(0.25, 1.0, value=g["exaggeration"], step=0.05, label="Expressiveness",
                                                   info="calm … animated"), label="Expressiveness", info="calm … animated")
                                cfgw = L(gr.Slider(0.0, 1.0, value=g["cfg_weight"], step=0.05, label="Pacing",
                                                   info="slower … faster"), label="Pacing", info="slower … faster")
                                temp = L(gr.Slider(0.3, 1.2, value=g["temperature"], step=0.05, label="Variation",
                                                   info="steady … varied"), label="Variation", info="steady … varied")
                                seed = L(gr.Number(value=g.get("seed"), precision=0, label="Seed", min_width=120),
                                         label="Seed")
                        voice_mode.change(lambda m: (gr.update(visible=m != OWN_VOICE), gr.update(visible=m == OWN_VOICE)),
                                          voice_mode, [saved_box, own_box])
                        refresh_v.click(refresh_voices, [voice_en, voice_ko], [voice_en, voice_ko])
                        save_v.click(save_sample, [own_voice, sample_name, voice_en, voice_ko, ui_lang],
                                     [voice_en, voice_ko, sample_note])
                        go.click(speak, [text, lang, voice_mode, voice_en, voice_ko, own_voice,
                                         exag, cfgw, temp, seed, ui_lang], [player, files, note])

                    # ------------------------------------------------------------ Pronunciation
                    with gr.Tab("Pronunciation", id="pron"):
                        page_head("Pronunciation", "Hear several spellings of a word in your voice, then keep the "
                                                   "best one. Every later narration reads the word that way.")
                        with card("Word", "A gene, an abbreviation or any word the voice reads wrong."):
                            with gr.Row():
                                term = L(gr.Textbox(label="Word or abbreviation", placeholder="DNA, RNA-seq, NANOG",
                                                    elem_id="pron-term", scale=3), label="Word or abbreviation")
                                pl_choices = [("English", "en"), ("Korean", "ko")]
                                lab_lang = L(gr.Dropdown(pl_choices, value="en", label="Language", elem_id="pron-lang",
                                                         scale=1), label="Language", choices=pl_choices)
                            context = L(gr.Textbox(value="Today we look at {word} in our data.",
                                                   label="Test sentence ({word} is replaced by each spelling)"),
                                        label="Test sentence ({word} is replaced by each spelling)")
                            suggest_btn = L(gr.Button("Suggest spellings", elem_id="pron-suggest", size="sm"),
                                            value="Suggest spellings")
                        with card("Versions to compare", "One spelling per line. Listen to all plays each version in order."):
                            candidates = gr.Textbox(lines=6, show_label=False, elem_id="pron-candidates",
                                                    placeholder="P.D.L. one\nPD-L1\nNAN.og")
                            listen_btn = L(gr.Button("Listen to all", variant="primary", elem_id="pron-listen"),
                                           value="Listen to all")
                            with gr.Row(elem_id="pron-players"):
                                lab_players = [gr.Audio(type="filepath", interactive=False, visible=False)
                                               for _ in range(MAX_CANDIDATES)]
                        with card("Keep the best one", elem_id="pron-keep", desc="Choose a version above, add a note on how it sounds if you "
                                                       "like, and save it to pronunciations.yaml."):
                            pick = L(gr.Radio([], label="Best version", elem_id="pron-pick"), label="Best version")
                            like = L(gr.Textbox(label="Sounds like (optional note)",
                                                placeholder="NAN as in man, og as in dog"),
                                     label="Sounds like (optional note)")
                            save_btn = L(gr.Button("Save to pronunciation rules", variant="primary",
                                                   elem_id="pron-save"), value="Save to pronunciation rules")
                            saved = gr.Markdown()
                        tips = ("**Tips** · Letters: each capital followed by a dot (R.N.A.). "
                                "Word-like sounds: syllables joined by dots (NAN.og). "
                                "Genes with a vowel 2nd letter: try the word form first. "
                                "Korean: write the Hangul reading (피디엘원).")
                        L(gr.Markdown(tips, elem_classes="urso-note"), value=tips)
                        suggest_btn.click(lab_suggest, [term, lab_lang, ui_lang], candidates)
                        listen_btn.click(lab_listen, [term, lab_lang, context, candidates, ui_lang],
                                         [*lab_players, pick])
                        save_btn.click(lab_save, [term, lab_lang, pick, like, ui_lang], saved)

                    # ------------------------------------------------------------ Batch
                    with gr.Tab("Batch", id="batch"):
                        page_head("Batch", "Make narration for every script in a folder. Scripts whose text and "
                                           "settings haven't changed are skipped.")
                        script_dirs = list_folders(root, need_scripts=True)
                        with card("Folders", elem_id="batch-folders"):
                            with gr.Row(equal_height=True):
                                src = L(gr.Dropdown(script_dirs, value="scripts" if "scripts" in script_dirs
                                                    else (script_dirs[0] if script_dirs else None),
                                                    allow_custom_value=True, label="Scripts folder",
                                                    elem_id="batch-src", scale=5), label="Scripts folder")
                                out = L(gr.Dropdown(list_folders(root), value="output", allow_custom_value=True,
                                                    label="Output folder", elem_id="batch-out", scale=5),
                                        label="Output folder")
                                refresh_f = L(gr.Button("↻ Refresh list", scale=1, min_width=140),
                                              value="↻ Refresh list")
                            script_list = gr.Markdown(show_scripts(src.value), elem_classes="urso-note")
                            with gr.Row(equal_height=True):
                                new_folder = L(gr.Textbox(label="New folder", placeholder="output/episode1", scale=5, elem_id="batch-new"),
                                               label="New folder")
                                make_folder = L(gr.Button("Create folder", scale=2, elem_id="batch-mkdir"), value="Create folder")
                            folder_note = gr.Markdown()
                            with gr.Row(equal_height=True):
                                force = L(gr.Checkbox(label="Render everything again", elem_id="batch-force"),
                                          label="Render everything again")
                                run = L(gr.Button("Render all scripts", variant="primary", elem_id="batch-run",
                                                  scale=0, min_width=220), value="Render all scripts")
                        with card("Progress", elem_id="batch-progress"):
                            log = gr.Textbox(show_label=False, lines=14, interactive=False, elem_id="batch-log")
                        src.change(show_scripts, [src, ui_lang], script_list)
                        refresh_f.click(folder_updates, [src, out], [src, out])
                        make_folder.click(create_folder, [new_folder, src, ui_lang],
                                          [src, out, new_folder, folder_note])
                        run.click(batch, [src, out, force, ui_lang], log)

                foot = gr.HTML(footer_html("en"))

        def set_lang(code, src_value):
            ups = []
            for comp, props in texts:
                d = {}
                for k, v in props.items():
                    if k == "choices":
                        d[k] = [(tr(lbl, code), val) for lbl, val in v]
                    else:  # headings keep their Markdown "# " / "### " in front of the text
                        prefix = re.match(r"#+ ", v).group(0) if re.match(r"#+ ", v) else ""
                        d[k] = prefix + tr(v[len(prefix):], code)
                ups.append(gr.update(**d))
            return [code, sidebar_html(code), footer_html(code), show_scripts(src_value, code), *ups]

        outs = [ui_lang, side, foot, script_list, *[c for c, _ in texts]]
        lang_en.click(lambda s: set_lang("en", s), src, outs)
        lang_ko.click(lambda s: set_lang("ko", s), src, outs)
    return app


def launch(cfg: dict, port: int = 7860, share: bool = False, open_browser: bool = True):
    app = build_app(cfg)
    kwargs = dict(server_name="127.0.0.1", server_port=port, share=share, inbrowser=open_browser)
    if FAVICON.exists():
        kwargs["favicon_path"] = str(FAVICON)
    if GRADIO_6:  # Gradio 6 moved theme/css/head from Blocks() to launch()
        kwargs.update(theme=_theme(), css=CSS, head=HEAD_JS)
    app.queue().launch(**kwargs)
