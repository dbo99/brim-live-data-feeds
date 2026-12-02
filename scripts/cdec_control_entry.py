"""Invoke the reviewed writer from an isolated Python interpreter."""
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cdec_live_jobs import control

try:
    control(os.environ)
except Exception as exc:
    # Upstream body text and child data are not admissible public diagnostics.
    sys.exit("CDEC control refused (" + type(exc).__name__ + ")")
