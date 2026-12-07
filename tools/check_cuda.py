"""Verify that llama-cpp-python was built with CUDA and really uses the GPU.

    python tools/check_cuda.py
    python tools/check_cuda.py --model C:/models/gemma-3-12b-it-Q4_K_M.gguf
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def gpu_report() -> list[dict]:
    try:
        output = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total,memory.used,driver_version",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=20, check=True,
        ).stdout.strip()
    except Exception:
        return []
    rows = []
    for line in output.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) == 4:
            rows.append({"name": parts[0], "total_mb": int(parts[1]),
                         "used_mb": int(parts[2]), "driver": parts[3]})
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", default="", help="a .gguf file to actually load")
    parser.add_argument("--n-ctx", type=int, default=4096)
    args = parser.parse_args()

    print("=" * 66)
    print("1. Graphics card")
    gpus = gpu_report()
    if not gpus:
        print("   nvidia-smi not found - no NVIDIA driver, or it is not on PATH")
    for gpu in gpus:
        print(f"   {gpu['name']}  {gpu['total_mb']} MB  driver {gpu['driver']}"
              f"  (in use: {gpu['used_mb']} MB)")
        if "50" in gpu["name"] and gpu["total_mb"] < 17000:
            print("   -> Blackwell: the build must use CMAKE_CUDA_ARCHITECTURES=120")

    print("\n2. llama-cpp-python")
    try:
        import llama_cpp
    except ImportError:
        print("   NOT INSTALLED - see docs/INSTALL.md, section 3")
        return 2
    print(f"   version {getattr(llama_cpp, '__version__', '?')}")

    cuda = None
    for attribute in ("llama_supports_gpu_offload", "llama_backend_supports_gpu_offload"):
        function = getattr(llama_cpp, attribute, None)
        if callable(function):
            try:
                cuda = bool(function())
                break
            except Exception:
                pass
    if cuda is None:
        print("   cannot query GPU support directly - loading a model is the real test")
    else:
        print(f"   GPU offload support: {'YES' if cuda else 'NO - CPU-only build'}")
        if not cuda:
            print("   -> rebuild with CUDA, see docs/INSTALL.md section 3")
            return 3

    if not args.model:
        print("\nPass --model <file.gguf> to load a model and measure the speed.")
        return 0

    model_path = Path(args.model)
    if not model_path.exists():
        print(f"\n   model not found: {model_path}")
        return 2

    print(f"\n3. Loading {model_path.name} ({model_path.stat().st_size / 2**30:.1f} GB)")
    before = gpu_report()
    from llama_cpp import Llama

    started = time.time()
    llm = Llama(model_path=str(model_path), n_gpu_layers=-1, n_ctx=args.n_ctx,
                offload_kqv=True, use_mmap=True, verbose=True)
    print(f"   loaded in {time.time() - started:.1f} s")

    after = gpu_report()
    if before and after:
        delta = after[0]["used_mb"] - before[0]["used_mb"]
        print(f"   VRAM taken by the model: {delta} MB")
        if delta < 500:
            print("   -> the weights did NOT go to the GPU: this is a CPU build")
            return 3
        free = after[0]["total_mb"] - after[0]["used_mb"]
        print(f"   free VRAM left: {free} MB")
        if free < 1500:
            print("   -> tight: reduce n_ctx or pick a smaller quantisation")

    print("\n4. Generation speed")
    prompt = [
        {"role": "system", "content": "You are a professional Russian to English translator. "
                                      "Reply with the translation only."},
        {"role": "user", "content": "Переведите: Категорированию подлежат объекты "
                                    "критической информационной инфраструктуры "
                                    "Российской Федерации."},
    ]
    started = time.time()
    result = llm.create_chat_completion(messages=prompt, temperature=0.1, max_tokens=128)
    elapsed = time.time() - started
    tokens = (result.get("usage") or {}).get("completion_tokens", 0)
    print(f"   {tokens} tokens in {elapsed:.2f} s = {tokens / max(elapsed, 0.01):.1f} tok/s")
    print(f"   output: {result['choices'][0]['message']['content'].strip()[:160]}")
    if tokens and tokens / max(elapsed, 0.01) < 8:
        print("   -> slower than a 16 GB card should be; check that CUDA is really in use")

    del llm
    print("\nDone.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
