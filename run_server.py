#!/usr/bin/env python3
"""Start the translation API server (can be run standalone or by the GUI)."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from localtr.config import get_config
from localtr.server.app import run

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Local LLM translator - API server")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--model", default=None, help="path to a .gguf model to load at start")
    parser.add_argument("--backend", choices=("llama", "mock"), default=None)
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()

    cfg = get_config()
    if args.model:
        cfg.set("model.path", args.model)
        cfg.set("model.autoload_on_server_start", True)
    if args.backend:
        cfg.set("model.backend", args.backend)
    run(host=args.host, port=args.port, debug=args.debug)
