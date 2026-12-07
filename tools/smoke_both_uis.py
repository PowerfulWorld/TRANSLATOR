"""Both front ends against one server: the desktop app must adopt it, not fight it."""
import os, subprocess, sys, tempfile, threading, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="localtr_both_")

PORT = 8797
from localtr.config import get_config
cfg = get_config()
cfg.set("model.backend", "mock")
cfg.set("server.port", PORT)
cfg.set("server.autostart_with_gui", True)
cfg.set("server.shutdown_with_gui", True)
cfg.save()

# 1. a standalone server, as if started by hand or as a service
server = subprocess.Popen(
    [sys.executable, str(ROOT / "run_server.py"), "--port", str(PORT), "--backend", "mock"],
    cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
)
import requests
base = f"http://127.0.0.1:{PORT}"
for _ in range(60):
    try:
        requests.get(f"{base}/api/health", timeout=1)
        break
    except requests.RequestException:
        time.sleep(0.5)
print("server up:", requests.get(f"{base}/api/health", timeout=5).json()["status"])
print("web page :", requests.get(base, timeout=5).status_code)

# 2. the browser client translates a document by upload
sample = Path(tempfile.mkdtemp()) / "Постановление.txt"
sample.write_text("Правила категорирования объектов.", encoding="utf-8")
with open(sample, "rb") as handle:
    response = requests.post(f"{base}/api/document",
                             files={"file": (sample.name, handle, "text/plain")},
                             data={"source_lang": "ru", "target_lang": "en"}, timeout=60)
job = response.json()["id"]
for _ in range(120):
    status = requests.get(f"{base}/api/jobs/{job}", timeout=10).json()
    if status["state"] not in ("pending", "running"):
        break
    time.sleep(0.3)
download = requests.get(f"{base}/api/jobs/{job}/download", timeout=30)
print("web upload:", status["state"], "| downloaded", len(download.content), "bytes")

# 3. the Tkinter app starts while that server is already listening
import tkinter as tk
from localtr.gui.app import TranslatorApp
try:
    from tkinterdnd2 import TkinterDnD
    root = TkinterDnD.Tk()
except Exception:
    root = tk.Tk()
app = TranslatorApp(root)

results = {}

def scenario():
    time.sleep(6)
    results["gui_adopted_server"] = app.server.adopted
    results["gui_spawned_process"] = app.server.process is not None
    app.text_tab.source_text.insert("1.0", "Правила категорирования объектов.")
    app.text_tab.translate()
    time.sleep(3)
    results["gui_translation"] = app.text_tab.target_text.get("1.0", "end").strip()
    root.after(200, finish)

def finish():
    for key, value in results.items():
        print(f"  {key}: {value}")
    app.on_close()

threading.Thread(target=scenario, daemon=True).start()
root.after(40000, app.on_close)
root.mainloop()

# 4. closing the GUI must NOT kill a server it did not start
time.sleep(1.5)
try:
    alive = requests.get(f"{base}/api/health", timeout=3).status_code == 200
except requests.RequestException:
    alive = False
print("server still alive after the GUI closed:", alive)

server.terminate()
try:
    server.wait(timeout=10)
except subprocess.TimeoutExpired:
    server.kill()
print("done")
