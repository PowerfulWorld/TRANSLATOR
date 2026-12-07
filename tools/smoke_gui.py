"""Build the GUI, let it talk to a real server, exercise the tabs, close it."""
import os, sys, tempfile, threading, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# isolated settings so the developer's own configuration is untouched
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="localtr_gui_")

from localtr.config import get_config
cfg = get_config()
cfg.set("model.backend", "mock")
cfg.set("server.port", 8791)
cfg.set("server.autostart_with_gui", True)
cfg.save()

import tkinter as tk
from localtr.gui.app import TranslatorApp

try:
    from tkinterdnd2 import TkinterDnD
    root = TkinterDnD.Tk()
    dnd = True
except Exception as error:
    root = tk.Tk()
    dnd = False
    print("drag & drop unavailable:", error)
print("drag & drop:", "enabled" if dnd else "disabled")

app = TranslatorApp(root)
print("tabs:", [root.nametowidget(t).winfo_class() for t in app.notebook.tabs()])
print("tab labels:", [app.notebook.tab(i, "text") for i in range(len(app.notebook.tabs()))])

results = {}

def scenario():
    time.sleep(6)                                   # let the server come up
    results["server_ready"] = app.server_ready
    results["model_ready"] = app.model_ready

    app.text_tab.source_text.insert("1.0", "Правила категорирования объектов "
                                           "критической информационной инфраструктуры.")
    app.text_tab.translate()
    time.sleep(3)
    results["translation"] = app.text_tab.target_text.get("1.0", "end").strip()

    app.glossary_tab.source_var.set("договор")
    app.glossary_tab.target_var.set("agreement")
    app.glossary_tab.add()
    time.sleep(2)
    results["glossary_rows"] = len(app.glossary_tab.tree.get_children())

    sample = Path(tempfile.mkdtemp()) / "doc.txt"
    sample.write_text("Правила категорирования объектов.\n\nВторой абзац.", encoding="utf-8")
    app.doc_tab.path_var.set(str(sample))
    app.doc_tab.start()
    for _ in range(60):
        time.sleep(0.5)
        if app.doc_tab.result_path:
            break
    results["document"] = str(app.doc_tab.result_path or "")
    results["doc_exists"] = bool(app.doc_tab.result_path and app.doc_tab.result_path.exists())

    root.after(200, finish)

def finish():
    for key, value in results.items():
        print(f"  {key}: {value}")
    app.on_close()

threading.Thread(target=scenario, daemon=True).start()
root.after(45000, lambda: (print("TIMEOUT"), app.on_close()))
root.mainloop()
print("GUI closed cleanly")
