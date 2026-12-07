#!/usr/bin/env python3
"""Start the graphical interface (it launches the API server itself)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from localtr.gui.app import main

if __name__ == "__main__":
    main()
