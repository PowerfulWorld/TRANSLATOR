"""Tkinter front end: four tabs, everything slow on a worker thread."""
from __future__ import annotations

import logging
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from tkinter import BOTH, END, HORIZONTAL, LEFT, RIGHT, VERTICAL, W, X, Y
from tkinter import filedialog, messagebox
import tkinter as tk
from tkinter import ttk

from ..config import get_config
from ..logging_setup import setup_logging
from .client import ApiClient, ApiError, ServerProcess
from .i18n import Translator as I18n

log = logging.getLogger("gui")

LANGUAGES = ("ru", "en")
LANGUAGE_LABELS = {"ru": "lang.ru", "en": "lang.en"}
OUT_FORMATS = ("same", "docx", "pdf", "html", "txt")
FILE_TYPES = [
    ("All supported documents", "*.docx *.docm *.doc *.pdf *.xlsx *.xlsm *.xls *.pptx *.pptm *.potx *.ppt *.html *.htm *.xhtml *.odt *.ott *.fodt *.txt *.text *.md *.csv *.jpg *.jpeg *.png *.bmp *.tif *.tiff *.webp"),
    ("Presentations", "*.pptx *.pptm *.potx *.ppt"),
    ("Spreadsheets", "*.xlsx *.xlsm *.xls"),
    ("Word documents", "*.docx *.docm *.doc"),
    ("PDF documents", "*.pdf"),
    ("HTML documents", "*.html *.htm *.xhtml"),
    ("OpenDocument", "*.odt *.ott *.fodt"),
    ("Text & Markdown", "*.txt *.text *.md *.csv"),
    ("Images", "*.jpg *.jpeg *.png *.bmp *.tif *.tiff *.webp"),
    ("All files", "*.*"),
]


class TranslatorApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.cfg = get_config()
        self.t = I18n(self.cfg.get("ui.language", "ru"))
        self.client = ApiClient(
            self.cfg.get("server.host", "127.0.0.1"),
            int(self.cfg.get("server.port", 8765)),
            int(self.cfg.get("server.request_timeout_s", 900)),
        )
        self.server = ServerProcess(self.client.host, self.client.port)
        self.events: queue.Queue = queue.Queue()
        self.model_ready = False
        self.server_ready = False
        self.current_job: str | None = None
        self._last_source_text = ""

        self._build()
        self.root.after(100, self._drain_events)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        if self.cfg.get("server.autostart_with_gui", True):
            threading.Thread(target=self._boot_server, daemon=True).start()
        else:
            threading.Thread(target=self._poll_health, daemon=True).start()

    # ------------------------------------------------------------------
    # layout
    # ------------------------------------------------------------------
    def _build(self) -> None:
        self.root.title(self.t("app.title"))
        geometry = self.cfg.get("ui.window_geometry") or ""
        if geometry:
            self.root.geometry(geometry)
        else:
            self._centre(1180, 780)
        self.root.minsize(900, 620)

        style = ttk.Style()
        theme = self.cfg.get("ui.theme", "clam")
        if theme in style.theme_names():
            style.theme_use(theme)
        style.configure("Status.TLabel", padding=(8, 4))
        style.configure("Hint.TLabel", foreground="#666")
        style.configure("Accent.TButton", font=("", 10, "bold"))

        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill=BOTH, expand=True, padx=8, pady=(8, 4))

        self.text_tab = TextTab(self.notebook, self)
        self.doc_tab = DocumentTab(self.notebook, self)
        self.glossary_tab = GlossaryTab(self.notebook, self)
        self.settings_tab = SettingsTab(self.notebook, self)
        self.notebook.add(self.text_tab.frame, text=self.t("tab.text"))
        self.notebook.add(self.doc_tab.frame, text=self.t("tab.documents"))
        self.notebook.add(self.glossary_tab.frame, text=self.t("tab.glossary"))
        self.notebook.add(self.settings_tab.frame, text=self.t("tab.settings"))

        bar = ttk.Frame(self.root)
        bar.pack(fill=X, padx=8, pady=(0, 8))
        self.status_var = tk.StringVar(value=self.t("status.connecting"))
        ttk.Label(bar, textvariable=self.status_var, style="Status.TLabel").pack(side=LEFT)
        self.model_var = tk.StringVar(value=self.t("status.model_missing"))
        ttk.Label(bar, textvariable=self.model_var, style="Status.TLabel").pack(side=RIGHT)

    def _centre(self, width: int, height: int) -> None:
        """First run: sit in the middle of the screen, never off its edge."""
        self.root.update_idletasks()
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        width = min(width, screen_w - 80)
        height = min(height, screen_h - 120)
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 3)
        self.root.geometry(f"{width}x{height}+{x}+{y}")

    # ------------------------------------------------------------------
    # server / health
    # ------------------------------------------------------------------
    def _boot_server(self) -> None:
        self.post("status", self.t("status.starting_server"))
        started = self.server.start()
        if not started:
            self.post("status", self.t("status.disconnected"))
            self.post("error", self.t("msg.server_failed"))
            return
        self._poll_health()

    def _poll_health(self) -> None:
        while True:
            try:
                data = self.client.health()
                model = data.get("model") or {}
                self.post("health", {"ok": True, "model": model,
                                     "terms": data.get("glossary_terms", 0)})
            except ApiError:
                self.post("health", {"ok": False})
            time.sleep(4)

    # ------------------------------------------------------------------
    # thread-safe event plumbing
    # ------------------------------------------------------------------
    def post(self, kind: str, payload=None) -> None:
        self.events.put((kind, payload))

    def _drain_events(self) -> None:
        try:
            while True:
                kind, payload = self.events.get_nowait()
                try:
                    self._handle(kind, payload)
                except Exception:
                    log.exception("event handler failed for %s", kind)
        except queue.Empty:
            pass
        self.root.after(80, self._drain_events)

    def _handle(self, kind: str, payload) -> None:
        if kind == "status":
            self.status_var.set(payload)
        elif kind == "error":
            messagebox.showerror(self.t("msg.error"), str(payload))
        elif kind == "info":
            messagebox.showinfo(self.t("msg.done"), str(payload))
        elif kind == "health":
            self._on_health(payload)
        elif kind == "call":
            payload()

    def _on_health(self, payload: dict) -> None:
        if not payload.get("ok"):
            self.server_ready = False
            self.model_ready = False
            self.status_var.set(self.t("status.disconnected"))
            self.model_var.set(self.t("status.model_missing"))
            return
        self.server_ready = True
        model = payload.get("model") or {}
        self.model_ready = bool(model.get("loaded"))
        self.status_var.set(
            f"{self.t('status.connected')}  ·  {self.client.host}:{self.client.port}"
            f"  ·  {self.t('tab.glossary')}: {payload.get('terms', 0)}"
        )
        if self.model_ready:
            name = model.get("model") or Path(model.get("path", "")).name or "?"
            layers = model.get("n_gpu_layers")
            extra = f", GPU {layers}" if layers is not None else ""
            self.model_var.set(f"{self.t('status.model_loaded')}: {name}"
                               f" (n_ctx {model.get('n_ctx', '?')}{extra})")
        else:
            self.model_var.set(self.t("status.model_missing"))
        self.settings_tab.refresh_model_state(model)

    def require_model(self) -> bool:
        if self.model_ready:
            return True
        messagebox.showwarning(self.t("msg.error"), self.t("msg.no_model"))
        self.notebook.select(self.settings_tab.frame)
        return False

    def run_async(self, work, on_done=None, on_error=None) -> None:
        def runner() -> None:
            try:
                result = work()
            except Exception as exc:
                log.exception("background task failed")
                message = str(exc)
                if on_error:
                    self.post("call", lambda: on_error(message))
                else:
                    self.post("error", message)
                return
            if on_done:
                self.post("call", lambda: on_done(result))

        threading.Thread(target=runner, daemon=True).start()

    # ------------------------------------------------------------------
    def on_close(self) -> None:
        try:
            self.cfg.set("ui.window_geometry", self.root.geometry())
            self.cfg.set("ui.language", self.t.language)
            self.cfg.set("translation.source_lang", self.text_tab.source_lang.get())
            self.cfg.set("translation.target_lang", self.text_tab.target_lang.get())
            self.cfg.set("ui.last_document", self.doc_tab.path_var.get())
            self.cfg.set("documents.output_format", self.doc_tab.format_var.get())
            self.cfg.set("glossary.enabled", bool(self.text_tab.use_glossary.get()))
            self.cfg.save()
        except Exception:
            log.exception("could not save settings")
        if self.cfg.get("server.shutdown_with_gui", True):
            try:
                self.server.stop(self.client)
            except Exception:
                log.exception("could not stop the server")
        self.root.destroy()


# ======================================================================
class TextTab:
    """DeepL-style two-pane translation with per-phrase alternatives."""

    def __init__(self, parent, app: TranslatorApp):
        self.app = app
        self.t = app.t
        self.frame = ttk.Frame(parent)
        cfg = app.cfg

        top = ttk.Frame(self.frame)
        top.pack(fill=X, padx=10, pady=(10, 4))

        self.source_lang = tk.StringVar(value=cfg.get("translation.source_lang", "ru"))
        self.target_lang = tk.StringVar(value=cfg.get("translation.target_lang", "en"))
        ttk.Label(top, text=self.t("lang.source")).pack(side=LEFT)
        self.source_combo = _lang_combo(top, self.source_lang, self.t, 13)
        self.source_combo.pack(side=LEFT, padx=(6, 10))
        ttk.Button(top, text=self.t("btn.swap"), command=self.swap).pack(side=LEFT)
        ttk.Label(top, text=self.t("lang.target")).pack(side=LEFT, padx=(10, 0))
        self.target_combo = _lang_combo(top, self.target_lang, self.t, 13)
        self.target_combo.pack(side=LEFT, padx=6)

        self.use_glossary = tk.BooleanVar(value=bool(cfg.get("glossary.enabled", True)))
        ttk.Checkbutton(top, text=self.t("chk.glossary"),
                        variable=self.use_glossary).pack(side=LEFT, padx=16)

        panes = ttk.PanedWindow(self.frame, orient=HORIZONTAL)
        panes.pack(fill=BOTH, expand=True, padx=10, pady=6)

        left = ttk.LabelFrame(panes, text=self.t("lbl.source_text"))
        self.source_text = _scrolled_text(left)
        panes.add(left, weight=1)

        right = ttk.LabelFrame(panes, text=self.t("lbl.translation"))
        self.target_text = _scrolled_text(right)
        panes.add(right, weight=1)

        self.target_text.bind("<Button-3>", self.on_right_click)
        self.target_text.bind("<Double-Button-3>", self.on_right_click)

        bottom = ttk.Frame(self.frame)
        bottom.pack(fill=X, padx=10, pady=(0, 10))
        self.translate_button = ttk.Button(bottom, text=self.t("btn.translate"),
                                           style="Accent.TButton", command=self.translate)
        self.translate_button.pack(side=LEFT)
        ttk.Button(bottom, text=self.t("btn.variants"),
                   command=self.on_right_click).pack(side=LEFT, padx=6)
        ttk.Button(bottom, text=self.t("btn.copy"), command=self.copy).pack(side=LEFT, padx=6)
        ttk.Button(bottom, text=self.t("btn.clear"), command=self.clear).pack(side=LEFT)
        self.busy = ttk.Progressbar(bottom, mode="indeterminate", length=180)
        self.busy.pack(side=RIGHT)
        ttk.Label(bottom, text="Ctrl+Enter", style="Hint.TLabel").pack(side=RIGHT, padx=10)

        self.source_text.bind("<Control-Return>", lambda e: (self.translate(), "break"))
        self.target_text.bind("<Control-Return>", lambda e: (self.translate(), "break"))

    # ---------------- actions ----------------
    def swap(self) -> None:
        source, target = self.source_lang.get(), self.target_lang.get()
        self.source_lang.set(target)
        self.target_lang.set(source)
        left = self.source_text.get("1.0", END).rstrip("\n")
        right = self.target_text.get("1.0", END).rstrip("\n")
        self.source_text.delete("1.0", END)
        self.source_text.insert("1.0", right)
        self.target_text.delete("1.0", END)
        self.target_text.insert("1.0", left)

    def copy(self) -> None:
        text = self.target_text.get("1.0", END).rstrip("\n")
        if text:
            self.app.root.clipboard_clear()
            self.app.root.clipboard_append(text)

    def clear(self) -> None:
        self.source_text.delete("1.0", END)
        self.target_text.delete("1.0", END)

    def translate(self) -> None:
        text = self.source_text.get("1.0", END).rstrip("\n")
        if not text.strip():
            messagebox.showinfo(self.t("msg.error"), self.t("msg.no_text"))
            return
        if not self.app.require_model():
            return

        self.translate_button.state(["disabled"])
        self.busy.start(12)
        self.app.post("status", self.t("status.translating"))
        source, target = self.source_lang.get(), self.target_lang.get()
        use_glossary = bool(self.use_glossary.get())
        self.app._last_source_text = text

        def work():
            return self.app.client.translate(text, source, target, use_glossary)

        def done(result: str) -> None:
            self.target_text.delete("1.0", END)
            self.target_text.insert("1.0", result)
            self._finish()

        def failed(message: str) -> None:
            self._finish()
            messagebox.showerror(self.t("msg.error"), message)

        self.app.run_async(work, done, failed)

    def _finish(self) -> None:
        self.busy.stop()
        self.translate_button.state(["!disabled"])
        self.app.post("status", self.t("status.ready"))

    # ---------------- alternatives ----------------
    def on_right_click(self, event=None):
        """Offer other renderings for the selected phrase, then re-flow the sentence."""
        try:
            selection = self.target_text.get("sel.first", "sel.last").strip()
            start, end = self.target_text.index("sel.first"), self.target_text.index("sel.last")
        except tk.TclError:
            selection, start, end = "", "", ""
            if event is not None and getattr(event, "x", None) is not None:
                index = self.target_text.index(f"@{event.x},{event.y}")
                start = self.target_text.index(f"{index} wordstart")
                end = self.target_text.index(f"{index} wordend")
                selection = self.target_text.get(start, end).strip()
        if not selection:
            messagebox.showinfo(self.t("msg.error"), self.t("msg.no_variants"))
            return "break"
        if not self.app.require_model():
            return "break"

        translated_all = self.target_text.get("1.0", END).rstrip("\n")
        source_all = self.source_text.get("1.0", END).rstrip("\n")
        sentence, sentence_start, sentence_end = _sentence_around(
            self.target_text, translated_all, start)
        source_sentence = _matching_source_sentence(source_all, translated_all, sentence)

        self.app.post("status", self.t("status.translating"))
        self.busy.start(12)

        def work():
            return self.app.client.alternatives(
                source_sentence, sentence, selection,
                self.source_lang.get(), self.target_lang.get(), bool(self.use_glossary.get()))

        def done(variants: list[str]) -> None:
            self.busy.stop()
            self.app.post("status", self.t("status.ready"))
            variants = [v for v in variants if v and v != selection]
            if not variants:
                messagebox.showinfo(self.t("msg.done"), self.t("msg.variants_none"))
                return
            menu = tk.Menu(self.app.root, tearoff=0)
            for variant in variants:
                menu.add_command(
                    label=variant,
                    command=lambda v=variant: self._apply_variant(
                        v, selection, sentence, source_sentence, sentence_start, sentence_end),
                )
            try:
                if event is not None and getattr(event, "x_root", None):
                    menu.tk_popup(event.x_root, event.y_root)
                else:
                    x, y, *_ = self.target_text.bbox(start) or (0, 0, 0, 0)
                    menu.tk_popup(self.target_text.winfo_rootx() + x,
                                  self.target_text.winfo_rooty() + y + 20)
            finally:
                menu.grab_release()

        def failed(message: str) -> None:
            self.busy.stop()
            self.app.post("status", self.t("status.ready"))
            messagebox.showerror(self.t("msg.error"), message)

        self.app.run_async(work, done, failed)
        return "break"

    def _apply_variant(self, variant: str, selection: str, sentence: str,
                       source_sentence: str, start: str, end: str) -> None:
        """Substitute the chosen wording and let the model re-flow the sentence."""
        self.busy.start(12)

        def work():
            return self.app.client.refine(source_sentence, sentence, selection, variant,
                                          self.source_lang.get(), self.target_lang.get())

        def done(new_sentence: str) -> None:
            self.busy.stop()
            self.target_text.delete(start, end)
            self.target_text.insert(start, new_sentence)

        def failed(message: str) -> None:
            self.busy.stop()
            # fall back to a plain substitution so the click is never wasted
            self.target_text.delete(start, end)
            self.target_text.insert(start, sentence.replace(selection, variant))
            log.warning("refine failed, substituted literally: %s", message)

        self.app.run_async(work, done, failed)


# ======================================================================
class DocumentTab:
    def __init__(self, parent, app: TranslatorApp):
        self.app = app
        self.t = app.t
        self.frame = ttk.Frame(parent)
        cfg = app.cfg
        self.job_id: str | None = None
        self.result_path: Path | None = None

        picker = ttk.LabelFrame(self.frame, text=self.t("lbl.file"))
        picker.pack(fill=X, padx=10, pady=(10, 6))
        row = ttk.Frame(picker)
        row.pack(fill=X, padx=8, pady=8)
        self.path_var = tk.StringVar(value=cfg.get("ui.last_document", ""))
        self.entry = ttk.Entry(row, textvariable=self.path_var)
        self.entry.pack(side=LEFT, fill=X, expand=True)
        ttk.Button(row, text=self.t("btn.browse"),
                   command=self.browse).pack(side=LEFT, padx=(8, 0))
        self.hint = ttk.Label(picker, text=self.t("lbl.drop_hint"), style="Hint.TLabel")
        self.hint.pack(anchor=W, padx=10, pady=(0, 8))
        _enable_drop(self.frame, self.set_path)
        _enable_drop(self.entry, self.set_path)

        options = ttk.Frame(self.frame)
        options.pack(fill=X, padx=10, pady=4)

        ttk.Label(options, text=self.t("lang.source")).grid(row=0, column=0, sticky=W, pady=3)
        self.source_lang = tk.StringVar(value=cfg.get("translation.source_lang", "ru"))
        _lang_combo(options, self.source_lang, self.t, 12).grid(
            row=0, column=1, sticky=W, padx=(6, 18))
        ttk.Label(options, text=self.t("lang.target")).grid(row=0, column=2, sticky=W)
        self.target_lang = tk.StringVar(value=cfg.get("translation.target_lang", "en"))
        _lang_combo(options, self.target_lang, self.t, 12).grid(
            row=0, column=3, sticky=W, padx=(6, 18))

        ttk.Label(options, text=self.t("lbl.out_format")).grid(row=0, column=4, sticky=W)
        self.format_var = tk.StringVar(value=cfg.get("documents.output_format", "same"))
        labels = [self.t("lbl.format_same"), "DOCX", "PDF", "HTML", "TXT"]
        self.format_display = tk.StringVar(
            value=labels[OUT_FORMATS.index(self.format_var.get())]
            if self.format_var.get() in OUT_FORMATS else labels[0])
        self.format_combo = ttk.Combobox(options, textvariable=self.format_display, width=26,
                                         state="readonly", values=labels)
        self.format_combo.grid(row=0, column=5, sticky=W, padx=6)
        self.format_combo.bind(
            "<<ComboboxSelected>>",
            lambda e: self.format_var.set(OUT_FORMATS[labels.index(self.format_display.get())]))

        checks = ttk.Frame(self.frame)
        checks.pack(fill=X, padx=10, pady=6)
        self.use_glossary = tk.BooleanVar(value=bool(cfg.get("glossary.enabled", True)))
        self.translate_headers = tk.BooleanVar(
            value=bool(cfg.get("documents.translate_headers_footers", True)))
        self.translate_footnotes = tk.BooleanVar(
            value=bool(cfg.get("documents.translate_footnotes", True)))
        self.translate_tables = tk.BooleanVar(
            value=bool(cfg.get("documents.translate_tables", True)))
        self.translate_images = tk.BooleanVar(
            value=bool(cfg.get("documents.translate_images", False)))
        self.complex_pdf = tk.BooleanVar(
            value=bool(cfg.get("documents.complex_pdf", False)))
        for column, (key, var) in enumerate((
            ("chk.glossary", self.use_glossary),
            ("chk.headers", self.translate_headers),
            ("chk.footnotes", self.translate_footnotes),
            ("chk.tables", self.translate_tables),
        )):
            ttk.Checkbutton(checks, text=self.t(key), variable=var).grid(
                row=0, column=column, sticky=W, padx=(0, 18))
        ttk.Checkbutton(checks, text=self.t("chk.images"),
                        variable=self.translate_images).grid(row=1, column=0, columnspan=2,
                                                             sticky=W, pady=(4, 0))
        ttk.Checkbutton(checks, text=self.t("chk.complex_pdf"),
                        variable=self.complex_pdf).grid(row=1, column=2, columnspan=2,
                                                        sticky=W, pady=(4, 0))

        actions = ttk.Frame(self.frame)
        actions.pack(fill=X, padx=10, pady=(10, 4))
        self.start_button = ttk.Button(actions, text=self.t("btn.translate_doc"),
                                       style="Accent.TButton", command=self.start)
        self.start_button.pack(side=LEFT)
        self.cancel_button = ttk.Button(actions, text=self.t("btn.cancel"),
                                        command=self.cancel, state="disabled")
        self.cancel_button.pack(side=LEFT, padx=8)
        self.open_button = ttk.Button(actions, text=self.t("btn.open_folder"),
                                      command=self.open_folder, state="disabled")
        self.open_button.pack(side=LEFT)

        self.progress = ttk.Progressbar(self.frame, mode="determinate", maximum=1000)
        self.progress.pack(fill=X, padx=10, pady=(8, 2))
        self.stage_var = tk.StringVar(value="")
        ttk.Label(self.frame, textvariable=self.stage_var,
                  style="Hint.TLabel").pack(anchor=W, padx=10)

        self.log = _scrolled_text(self.frame, height=9)
        self.log.configure(state="disabled")

    def set_path(self, path: str) -> None:
        self.path_var.set(path)
        clean = path.strip('" ')
        if clean and Path(clean).suffix.lower() == ".pdf" and self.app.cfg.get("documents.pdf_to_docx", True):
            if "DOCX" in self.format_combo["values"]:
                self.format_display.set("DOCX")
                self.format_var.set("docx")

    def browse(self) -> None:
        initial = self.path_var.get()
        path = filedialog.askopenfilename(
            title=self.t("lbl.file"), filetypes=FILE_TYPES,
            initialdir=str(Path(initial).parent) if initial else str(Path.home()),
        )
        if path:
            self.set_path(path)

    def log_line(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert(END, text + "\n")
        self.log.see(END)
        self.log.configure(state="disabled")

    def start(self) -> None:
        path = self.path_var.get().strip('" ')
        if not path or not Path(path).exists():
            messagebox.showinfo(self.t("msg.error"), self.t("msg.no_file"))
            return
        if not self.app.require_model():
            return

        self.start_button.state(["disabled"])
        self.cancel_button.state(["!disabled"])
        self.open_button.state(["disabled"])
        self.progress["value"] = 0
        self.log_line(f"→ {Path(path).name}")

        options = {
            "source_lang": self.source_lang.get(),
            "target_lang": self.target_lang.get(),
            "out_format": self.format_var.get(),
            "use_glossary": bool(self.use_glossary.get()),
            "translate_headers_footers": bool(self.translate_headers.get()),
            "translate_footnotes": bool(self.translate_footnotes.get()),
            "translate_tables": bool(self.translate_tables.get()),
            "translate_images": bool(self.translate_images.get()),
            "complex_pdf": bool(self.complex_pdf.get()),
        }

        def work():
            job = self.app.client.start_document(path, **options)
            self.job_id = job["id"]
            while True:
                time.sleep(0.6)
                status = self.app.client.job(self.job_id)
                self.app.post("call", lambda s=status: self._on_progress(s))
                if status["state"] not in ("pending", "running"):
                    return status

        self.app.run_async(work, self._on_finished, self._on_failed)

    def _on_progress(self, status: dict) -> None:
        self.progress["value"] = int(status.get("progress", 0) * 1000)
        self.stage_var.set(f"{status.get('stage', '')}  ·  {status.get('elapsed', 0)} s")

    def _on_finished(self, status: dict) -> None:
        self.start_button.state(["!disabled"])
        self.cancel_button.state(["disabled"])
        self.job_id = None
        state = status.get("state")
        if state == "cancelled":
            self.stage_var.set(self.t("msg.cancelled"))
            self.log_line("✖ " + self.t("msg.cancelled"))
            return
        if state != "done":
            self.stage_var.set("")
            self.log_line("✖ " + status.get("message", ""))
            messagebox.showerror(self.t("msg.error"), status.get("message", "?"))
            return

        result = status.get("result") or {}
        self.result_path = Path(result.get("output", ""))
        self.open_button.state(["!disabled"])
        self.progress["value"] = 1000
        self.stage_var.set(self.t("status.ready"))
        warnings = result.get("warnings") or []
        self.log_line(f"✔ {self.result_path.name}  ({result.get('segments')} segments, "
                      f"{result.get('seconds')} s)")
        for warning in warnings[:10]:
            self.log_line("   ! " + warning)
        message = self.t("msg.doc_done", path=str(self.result_path))
        if warnings:
            message += self.t("msg.doc_warnings", count=len(warnings))
        messagebox.showinfo(self.t("msg.done"), message)

    def _on_failed(self, message: str) -> None:
        self.start_button.state(["!disabled"])
        self.cancel_button.state(["disabled"])
        self.job_id = None
        self.stage_var.set("")
        self.log_line("✖ " + message)
        messagebox.showerror(self.t("msg.error"), message)

    def cancel(self) -> None:
        if self.job_id:
            self.app.run_async(lambda: self.app.client.cancel_job(self.job_id))

    def open_folder(self) -> None:
        if not self.result_path:
            return
        folder = self.result_path.parent
        try:
            if sys.platform == "win32":
                os.startfile(folder)  # noqa: S606
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(folder)])
            else:
                subprocess.Popen(["xdg-open", str(folder)])
        except Exception as exc:
            messagebox.showerror(self.t("msg.error"), str(exc))


# ======================================================================
class GlossaryTab:
    def __init__(self, parent, app: TranslatorApp):
        self.app = app
        self.t = app.t
        self.frame = ttk.Frame(parent)

        form = ttk.Frame(self.frame)
        form.pack(fill=X, padx=10, pady=10)
        ttk.Label(form, text=self.t("lbl.term_source")).grid(row=0, column=0, sticky=W)
        self.source_var = tk.StringVar()
        ttk.Entry(form, textvariable=self.source_var, width=34).grid(
            row=1, column=0, sticky=W, padx=(0, 10))
        ttk.Label(form, text=self.t("lbl.term_target")).grid(row=0, column=1, sticky=W)
        self.target_var = tk.StringVar()
        ttk.Entry(form, textvariable=self.target_var, width=34).grid(
            row=1, column=1, sticky=W, padx=(0, 10))
        ttk.Label(form, text=self.t("lbl.notes")).grid(row=0, column=2, sticky=W)
        self.notes_var = tk.StringVar()
        ttk.Entry(form, textvariable=self.notes_var, width=28).grid(
            row=1, column=2, sticky=W, padx=(0, 10))

        ttk.Label(form, text=self.t("lang.source")).grid(row=0, column=3, sticky=W)
        self.source_lang = tk.StringVar(value="ru")
        _lang_combo(form, self.source_lang, self.t, 11).grid(row=1, column=3, sticky=W)
        ttk.Label(form, text=self.t("lang.target")).grid(row=0, column=4, sticky=W, padx=(8, 0))
        self.target_lang = tk.StringVar(value="en")
        _lang_combo(form, self.target_lang, self.t, 11).grid(
            row=1, column=4, sticky=W, padx=(8, 0))

        buttons = ttk.Frame(self.frame)
        buttons.pack(fill=X, padx=10)
        ttk.Button(buttons, text=self.t("btn.add"), command=self.add).pack(side=LEFT)
        ttk.Button(buttons, text=self.t("btn.delete"),
                   command=self.delete).pack(side=LEFT, padx=6)
        ttk.Button(buttons, text=self.t("btn.refresh"), command=self.refresh).pack(side=LEFT)
        self.count_var = tk.StringVar(value="")
        ttk.Label(buttons, textvariable=self.count_var,
                  style="Hint.TLabel").pack(side=RIGHT)

        columns = ("source", "target", "langs", "notes", "created")
        holder = ttk.Frame(self.frame)
        holder.pack(fill=BOTH, expand=True, padx=10, pady=10)
        self.tree = ttk.Treeview(holder, columns=columns, show="headings", selectmode="extended")
        for key, column, width in (("col.source", "source", 300), ("col.target", "target", 300),
                                   ("col.langs", "langs", 80), ("col.notes", "notes", 200),
                                   ("col.created", "created", 140)):
            self.tree.heading(column, text=self.t(key))
            self.tree.column(column, width=width, anchor=W)
        scroll = ttk.Scrollbar(holder, orient=VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side=LEFT, fill=BOTH, expand=True)
        scroll.pack(side=RIGHT, fill=Y)
        self.frame.bind("<Visibility>", lambda e: self.refresh())

    def refresh(self) -> None:
        def work():
            return self.app.client.glossary()

        def done(rows: list[dict]) -> None:
            self.tree.delete(*self.tree.get_children())
            for row in rows:
                self.tree.insert("", END, iid=str(row["id"]), values=(
                    row["source"], row["target"],
                    f"{row['src_lang']} ↔ {row['tgt_lang']}", row.get("notes", ""),
                    row.get("created_at", ""),
                ))
            self.count_var.set(f"{len(rows)}")

        self.app.run_async(work, done, lambda m: None)

    def add(self) -> None:
        source, target = self.source_var.get().strip(), self.target_var.get().strip()
        if not source or not target:
            messagebox.showinfo(self.t("msg.error"), self.t("msg.term_required"))
            return
        notes = self.notes_var.get().strip()
        src, tgt = self.source_lang.get(), self.target_lang.get()

        def work():
            return self.app.client.glossary_add(source, target, src, tgt, notes)

        def done(_result) -> None:
            self.source_var.set("")
            self.target_var.set("")
            self.notes_var.set("")
            self.refresh()

        self.app.run_async(work, done)

    def delete(self) -> None:
        selected = self.tree.selection()
        if not selected:
            return
        if not messagebox.askyesno(self.t("btn.delete"), self.t("msg.confirm_delete")):
            return

        def work():
            for item in selected:
                self.app.client.glossary_delete(int(item))
            return True

        self.app.run_async(work, lambda _r: self.refresh())


# ======================================================================
class SettingsTab:
    def __init__(self, parent, app: TranslatorApp):
        self.app = app
        self.t = app.t
        self.frame = ttk.Frame(parent)
        cfg = app.cfg

        model_box = ttk.LabelFrame(self.frame, text=self.t("lbl.model_path"))
        model_box.pack(fill=X, padx=10, pady=(10, 6))
        row = ttk.Frame(model_box)
        row.pack(fill=X, padx=8, pady=8)
        self.model_path = tk.StringVar(value=cfg.get("model.path", ""))
        ttk.Entry(row, textvariable=self.model_path).pack(side=LEFT, fill=X, expand=True)
        ttk.Button(row, text=self.t("btn.browse"),
                   command=self.browse_model).pack(side=LEFT, padx=(8, 0))

        actions = ttk.Frame(model_box)
        actions.pack(fill=X, padx=8, pady=(0, 8))
        self.load_button = ttk.Button(actions, text=self.t("btn.load_model"),
                                      style="Accent.TButton", command=self.load_model)
        self.load_button.pack(side=LEFT)
        ttk.Button(actions, text=self.t("btn.unload_model"),
                   command=self.unload_model).pack(side=LEFT, padx=8)
        self.model_status = tk.StringVar(value=self.t("status.model_missing"))
        ttk.Label(actions, textvariable=self.model_status).pack(side=LEFT, padx=12)
        self.model_busy = ttk.Progressbar(actions, mode="indeterminate", length=160)
        self.model_busy.pack(side=RIGHT)

        grid = ttk.LabelFrame(self.frame, text=self.t("tab.settings"))
        grid.pack(fill=BOTH, expand=True, padx=10, pady=6)
        inner = ttk.Frame(grid)
        inner.pack(fill=X, padx=10, pady=10)

        self.temperature = tk.DoubleVar(value=float(cfg.get("translation.temperature", 0.1)))
        self.n_ctx = tk.IntVar(value=int(cfg.get("model.n_ctx", 8192)))
        self.gpu_layers = tk.IntVar(value=int(cfg.get("model.n_gpu_layers", -1)))
        self.chunk = tk.IntVar(value=int(cfg.get("translation.chunk_target_tokens", 500)))
        self.workers = tk.IntVar(value=int(cfg.get("translation.pipeline_workers", 4)))
        self.port = tk.IntVar(value=int(cfg.get("server.port", 8765)))
        self.ui_language = tk.StringVar(value=cfg.get("ui.language", "ru"))
        self.tesseract = tk.StringVar(value=cfg.get("ocr.tesseract_cmd", ""))
        self.ocr_langs = tk.StringVar(value=cfg.get("ocr.languages", "rus+eng"))
        self.glossary_mode = tk.StringVar(value=cfg.get("glossary.mode", "hybrid"))
        self.autoload = tk.BooleanVar(value=bool(cfg.get("model.autoload_on_server_start", False)))

        self.temperature_label = ttk.Label(inner, text=f"{self.temperature.get():.2f}", width=6)
        scale = ttk.Scale(inner, from_=0.0, to=1.0, variable=self.temperature,
                          command=lambda v: self.temperature_label.configure(
                              text=f"{float(v):.2f}"))

        rows = [
            (self.t("lbl.temperature"), scale, self.temperature_label),
            (self.t("lbl.context"), ttk.Spinbox(inner, from_=1024, to=131072, increment=1024,
                                                textvariable=self.n_ctx, width=12), None),
            (self.t("lbl.gpu_layers"), ttk.Spinbox(inner, from_=-1, to=200,
                                                   textvariable=self.gpu_layers, width=12), None),
            (self.t("lbl.chunk"), ttk.Spinbox(inner, from_=100, to=2000, increment=50,
                                              textvariable=self.chunk, width=12), None),
            (self.t("lbl.workers"), ttk.Spinbox(inner, from_=1, to=16,
                                                textvariable=self.workers, width=12), None),
            (self.t("lbl.port"), ttk.Spinbox(inner, from_=1024, to=65535,
                                             textvariable=self.port, width=12), None),
            (self.t("lbl.glossary_mode"), ttk.Combobox(
                inner, textvariable=self.glossary_mode, width=14, state="readonly",
                values=("hybrid", "prompt", "placeholder")), None),
            (self.t("lbl.ui_language"), _lang_combo(inner, self.ui_language, self.t, 14), None),
            (self.t("lbl.ocr_langs"), ttk.Entry(inner, textvariable=self.ocr_langs,
                                                width=20), None),
        ]
        for index, (label, widget, extra) in enumerate(rows):
            ttk.Label(inner, text=label).grid(row=index, column=0, sticky=W, pady=4)
            widget.grid(row=index, column=1, sticky=W, padx=10, pady=4)
            if extra is not None:
                extra.grid(row=index, column=2, sticky=W)

        tess_row = len(rows)
        ttk.Label(inner, text=self.t("lbl.tesseract")).grid(row=tess_row, column=0,
                                                            sticky=W, pady=4)
        tess_frame = ttk.Frame(inner)
        tess_frame.grid(row=tess_row, column=1, columnspan=2, sticky=W, padx=10)
        ttk.Entry(tess_frame, textvariable=self.tesseract, width=46).pack(side=LEFT)
        ttk.Button(tess_frame, text=self.t("btn.browse"),
                   command=self.browse_tesseract).pack(side=LEFT, padx=6)

        ttk.Checkbutton(inner, text=self.t("chk.autoload"), variable=self.autoload).grid(
            row=tess_row + 1, column=0, columnspan=3, sticky=W, pady=(8, 0))

        footer = ttk.Frame(self.frame)
        footer.pack(fill=X, padx=10, pady=(0, 10))
        ttk.Button(footer, text=self.t("btn.save_settings"), style="Accent.TButton",
                   command=self.save).pack(side=LEFT)
        ttk.Label(footer, text=str(app.cfg.path), style="Hint.TLabel").pack(side=RIGHT)

    # ---------------- actions ----------------
    def browse_model(self) -> None:
        path = filedialog.askopenfilename(
            title=self.t("lbl.model_path"),
            filetypes=[("GGUF model", "*.gguf"), ("All files", "*.*")],
            initialdir=str(Path(self.model_path.get()).parent)
            if self.model_path.get() else str(Path.home()),
        )
        if path:
            self.model_path.set(path)

    def browse_tesseract(self) -> None:
        path = filedialog.askopenfilename(
            title=self.t("lbl.tesseract"),
            filetypes=[("Tesseract", "tesseract.exe"), ("All files", "*.*")])
        if path:
            self.tesseract.set(path)

    def refresh_model_state(self, model: dict) -> None:
        if model.get("loaded"):
            self.model_status.set(
                f"{self.t('status.model_loaded')} · {model.get('model', '')} "
                f"· {model.get('size_gb', '?')} GB · n_ctx {model.get('n_ctx', '?')}")
        else:
            self.model_status.set(self.t("status.model_missing"))

    def load_model(self) -> None:
        path = self.model_path.get().strip('" ')
        if not path or not Path(path).exists():
            messagebox.showerror(self.t("msg.error"), self.t("msg.model_not_found"))
            return
        self.load_button.state(["disabled"])
        self.model_busy.start(12)
        self.model_status.set(self.t("status.loading_model"))
        options = {
            "n_ctx": int(self.n_ctx.get()),
            "n_gpu_layers": int(self.gpu_layers.get()),
        }

        def work():
            return self.app.client.load_model(path, **options)

        def done(info: dict) -> None:
            self.model_busy.stop()
            self.load_button.state(["!disabled"])
            self.refresh_model_state(info)
            self.app.model_ready = bool(info.get("loaded"))

        def failed(message: str) -> None:
            self.model_busy.stop()
            self.load_button.state(["!disabled"])
            self.model_status.set(self.t("status.model_missing"))
            messagebox.showerror(self.t("msg.error"), message)

        self.app.run_async(work, done, failed)

    def unload_model(self) -> None:
        self.app.run_async(self.app.client.unload_model,
                           lambda _r: self.model_status.set(self.t("status.model_missing")))

    def save(self) -> None:
        cfg = self.app.cfg
        cfg.set("model.path", self.model_path.get().strip('" '))
        cfg.set("model.n_ctx", int(self.n_ctx.get()))
        cfg.set("model.n_gpu_layers", int(self.gpu_layers.get()))
        cfg.set("model.autoload_on_server_start", bool(self.autoload.get()))
        cfg.set("translation.temperature", round(float(self.temperature.get()), 3))
        cfg.set("translation.chunk_target_tokens", int(self.chunk.get()))
        cfg.set("translation.pipeline_workers", int(self.workers.get()))
        cfg.set("server.port", int(self.port.get()))
        cfg.set("ui.language", self.ui_language.get())
        cfg.set("ocr.tesseract_cmd", self.tesseract.get().strip('" '))
        cfg.set("ocr.languages", self.ocr_langs.get().strip())
        cfg.set("glossary.mode", self.glossary_mode.get())
        cfg.save()

        payload = cfg.as_dict()
        self.app.run_async(lambda: self.app.client.set_config(payload), lambda _r: None,
                           lambda _m: None)
        messagebox.showinfo(self.t("msg.done"), self.t("msg.restart_needed"))


# ======================================================================
# helpers
# ======================================================================
def _lang_combo(parent, code_var: tk.StringVar, t, width: int = 14):
    """Combobox showing localised language names while storing the code."""
    labels = [t(LANGUAGE_LABELS[code]) for code in LANGUAGES]
    display = tk.StringVar(value=t(LANGUAGE_LABELS.get(code_var.get(), "lang.ru")))
    combo = ttk.Combobox(parent, textvariable=display, values=labels,
                         width=width, state="readonly")

    def on_pick(_event=None):
        try:
            code_var.set(LANGUAGES[labels.index(display.get())])
        except ValueError:
            pass

    def on_code(*_args):
        display.set(t(LANGUAGE_LABELS.get(code_var.get(), "lang.ru")))

    combo.bind("<<ComboboxSelected>>", on_pick)
    code_var.trace_add("write", on_code)
    return combo


def _scrolled_text(parent, height: int = 18) -> tk.Text:
    holder = ttk.Frame(parent)
    holder.pack(fill=BOTH, expand=True, padx=6, pady=6)
    text = tk.Text(holder, wrap="word", height=height, undo=True,
                   font=("Segoe UI", 11), relief="flat", padx=8, pady=6)
    scroll = ttk.Scrollbar(holder, orient=VERTICAL, command=text.yview)
    text.configure(yscrollcommand=scroll.set)
    text.pack(side=LEFT, fill=BOTH, expand=True)
    scroll.pack(side=RIGHT, fill=Y)
    return text


def _enable_drop(widget, callback) -> None:
    """Wire drag & drop when tkinterdnd2 is available; ignore it when not."""
    try:
        from tkinterdnd2 import DND_FILES
    except ImportError:
        return
    try:
        widget.drop_target_register(DND_FILES)
        widget.dnd_bind("<<Drop>>", lambda event: callback(_first_path(event.data)))
    except (AttributeError, tk.TclError):
        log.debug("drag and drop is not available for %s", widget)


def _first_path(data: str) -> str:
    data = (data or "").strip()
    if data.startswith("{") and "}" in data:
        return data[1:data.index("}")]
    return data.split()[0] if data else ""


def _sentence_around(widget: tk.Text, text: str, index: str) -> tuple[str, str, str]:
    """The sentence containing a text index, with its start/end Tk indices."""
    from ..engine.chunker import split_sentences

    offset = _tk_offset(widget, index)
    position = 0
    for sentence in split_sentences(text):
        end = position + len(sentence)
        if position <= offset < end or end >= len(text):
            start_index = _tk_index(widget, position)
            end_index = _tk_index(widget, end)
            return sentence.strip(), start_index, end_index
        position = end
    return text, "1.0", END


def _tk_offset(widget: tk.Text, index: str) -> int:
    return len(widget.get("1.0", index))


def _tk_index(widget: tk.Text, offset: int) -> str:
    return widget.index(f"1.0 + {offset} chars")


def _matching_source_sentence(source_all: str, translated_all: str, sentence: str) -> str:
    """Best-effort alignment: same ordinal sentence in the source text."""
    from ..engine.chunker import split_sentences

    target_sentences = [s.strip() for s in split_sentences(translated_all) if s.strip()]
    source_sentences = [s.strip() for s in split_sentences(source_all) if s.strip()]
    if sentence in target_sentences:
        index = target_sentences.index(sentence)
        if index < len(source_sentences):
            return source_sentences[index]
    return source_all[:600]


# ======================================================================
def main() -> None:
    setup_logging("gui")
    try:
        from tkinterdnd2 import TkinterDnD

        root = TkinterDnD.Tk()
    except Exception:
        log.info("tkinterdnd2 unavailable - drag and drop disabled")
        root = tk.Tk()

    TranslatorApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
