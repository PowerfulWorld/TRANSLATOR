"""Open the GUI and capture each tab to PNG for visual review."""
import os, sys, tempfile, threading, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="localtr_shot_")

from localtr.config import get_config
cfg = get_config()
cfg.set("model.backend", "mock"); cfg.set("server.port", 8793); cfg.save()

import tkinter as tk
from localtr.gui.app import TranslatorApp
try:
    from tkinterdnd2 import TkinterDnD
    root = TkinterDnD.Tk()
except Exception:
    root = tk.Tk()

app = TranslatorApp(root)
app.text_tab.source_text.insert("1.0",
    "В соответствии с пунктом 1 части 2 статьи 6 Федерального закона "
    "\"О безопасности критической информационной инфраструктуры Российской Федерации\" "
    "Правительство Российской Федерации постановляет:")
app.text_tab.target_text.insert("1.0",
    "In accordance with clause 1 of part 2 of article 6 of the Federal Law "
    "\"On the Security of the Critical Information Infrastructure of the Russian Federation\", "
    "the Government of the Russian Federation hereby resolves:")
app.doc_tab.path_var.set(r"C:\Users\345\Desktop\Postanovlenie-Pravitelstva-RF-ot-8-fevralya-2018-g.pdf")
app.doc_tab.log_line("→ Postanovlenie-Pravitelstva-RF-ot-8-fevralya-2018-g.pdf")
app.doc_tab.log_line("✔ ..._translated.pdf  (392 segments, 41.6 s)")
app.settings_tab.model_path.set(r"C:\models\gemma-3-12b-it-Q4_K_M.gguf")

OUT = ROOT / "tests" / "_out" / "gui"
OUT.mkdir(parents=True, exist_ok=True)

def shots():
    time.sleep(5)
    from PIL import ImageGrab
    for index, name in enumerate(("text", "documents", "glossary", "settings")):
        def switch(i=index):
            app.notebook.select(i)
        root.after(0, switch)
        time.sleep(1.2)
        x, y = root.winfo_rootx(), root.winfo_rooty()
        w, h = root.winfo_width(), root.winfo_height()
        ImageGrab.grab(bbox=(x, y, x + w, y + h)).save(OUT / f"tab_{name}.png")
        print("saved", name)
    root.after(200, app.on_close)

root.after(300, lambda: (root.lift(), root.attributes("-topmost", True),
                         root.after(500, lambda: root.attributes("-topmost", False))))
threading.Thread(target=shots, daemon=True).start()
root.after(40000, app.on_close)
root.mainloop()
print("done")
