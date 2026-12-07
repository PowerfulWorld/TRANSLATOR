"""Download a translation model, or check the one that is already there.

Run this once on a machine with internet access; the application itself never
goes online.  Every URL below was verified to resolve, and the sizes are what a
16 GB card has to hold alongside its KV cache.

    python tools/download_model.py --list
    python tools/download_model.py gemma3-12b
    python tools/download_model.py --check "C:/models/model.gguf"
"""
from __future__ import annotations

import argparse
import shutil
import struct
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DIR = PROJECT_ROOT / "models"

MODELS = {
    "gemma3-12b": {
        "url": "https://huggingface.co/bartowski/google_gemma-3-12b-it-GGUF/"
               "resolve/main/google_gemma-3-12b-it-Q4_K_M.gguf",
        "file": "gemma-3-12b-it-Q4_K_M.gguf",
        "size_gb": 6.8,
        "note": "Recommended. Strong ru<->en on formal and legal register, "
                "leaves ~7 GB of the card free for a long context.",
    },
    "qwen3-14b": {
        "url": "https://huggingface.co/Qwen/Qwen3-14B-GGUF/"
               "resolve/main/Qwen3-14B-Q4_K_M.gguf",
        "file": "Qwen3-14B-Q4_K_M.gguf",
        "size_gb": 8.4,
        "note": "Slightly better terminology, slower. Reasoning mode must stay "
                "off - the prompt already asks for the translation only.",
    },
    "qwen25-14b": {
        "url": "https://huggingface.co/bartowski/Qwen2.5-14B-Instruct-GGUF/"
               "resolve/main/Qwen2.5-14B-Instruct-Q4_K_M.gguf",
        "file": "Qwen2.5-14B-Instruct-Q4_K_M.gguf",
        "size_gb": 8.4,
        "note": "Predictable, no reasoning mode at all. A safe fallback.",
    },
}

CHUNK = 1024 * 1024


def human(bytes_count: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if bytes_count < 1024 or unit == "GB":
            return f"{bytes_count:.1f} {unit}"
        bytes_count /= 1024
    return f"{bytes_count:.1f} GB"


def download(name: str, target_dir: Path) -> Path:
    import requests

    spec = MODELS[name]
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / spec["file"]
    partial = target.with_suffix(target.suffix + ".part")

    if target.exists():
        print(f"already downloaded: {target} ({human(target.stat().st_size)})")
        return target

    free = shutil.disk_usage(target_dir).free
    if free < spec["size_gb"] * 1.1 * 2 ** 30:
        print(f"WARNING: only {human(free)} free, the file needs "
              f"~{spec['size_gb']} GB", file=sys.stderr)

    resume_from = partial.stat().st_size if partial.exists() else 0
    headers = {"Range": f"bytes={resume_from}-"} if resume_from else {}
    print(f"downloading {spec['file']} ({spec['size_gb']} GB)")
    if resume_from:
        print(f"  resuming at {human(resume_from)}")

    with requests.get(spec["url"], stream=True, timeout=60, headers=headers) as response:
        response.raise_for_status()
        total = int(response.headers.get("Content-Length", 0)) + resume_from
        done = resume_from
        started = time.time()
        with open(partial, "ab" if resume_from else "wb") as handle:
            for block in response.iter_content(CHUNK):
                handle.write(block)
                done += len(block)
                if total:
                    elapsed = max(time.time() - started, 0.1)
                    speed = (done - resume_from) / elapsed
                    remaining = (total - done) / speed if speed else 0
                    print(f"\r  {done * 100 / total:5.1f}%  {human(done)} / {human(total)}"
                          f"  {human(speed)}/s  ETA {remaining / 60:4.1f} min",
                          end="", flush=True)
    print()
    partial.replace(target)
    print(f"saved to {target}")
    return target


def inspect(path: Path) -> None:
    """Read the GGUF header so the user can see what they actually have."""
    if not path.exists():
        print(f"not found: {path}", file=sys.stderr)
        raise SystemExit(2)
    with open(path, "rb") as handle:
        magic = handle.read(4)
        if magic != b"GGUF":
            print(f"{path.name}: not a GGUF file (magic {magic!r})", file=sys.stderr)
            raise SystemExit(2)
        version, tensor_count, kv_count = struct.unpack("<IQQ", handle.read(20))
    size_gb = path.stat().st_size / 2 ** 30
    print(f"{path.name}")
    print(f"  GGUF version : {version}")
    print(f"  tensors      : {tensor_count}")
    print(f"  metadata keys: {kv_count}")
    print(f"  size         : {size_gb:.2f} GB")
    headroom = 16 - size_gb
    print(f"  on a 16 GB card this leaves ~{headroom:.1f} GB for the KV cache "
          f"and compute buffers")
    if headroom < 3:
        print("  WARNING: expect to reduce n_ctx, or use a smaller quantisation")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("model", nargs="?", choices=sorted(MODELS), help="which model to fetch")
    parser.add_argument("--dir", default=str(DEFAULT_DIR), help="where to put it")
    parser.add_argument("--list", action="store_true", help="show the available models")
    parser.add_argument("--check", metavar="PATH", help="inspect an existing .gguf file")
    args = parser.parse_args()

    if args.check:
        inspect(Path(args.check))
        return
    if args.list or not args.model:
        print("Models suited to an RTX 5080 (16 GB), Russian <-> English:\n")
        for name, spec in MODELS.items():
            print(f"  {name:12s} {spec['size_gb']:>5} GB  {spec['file']}")
            print(f"               {spec['note']}\n")
        print("Usage: python tools/download_model.py <name> [--dir PATH]")
        return

    path = download(args.model, Path(args.dir))
    inspect(path)
    print("\nNow start the application and point Settings -> GGUF model file at:")
    print(f"  {path}")


if __name__ == "__main__":
    main()
