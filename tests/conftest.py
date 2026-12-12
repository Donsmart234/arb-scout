import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("TZ_NAME", "Africa/Lagos")
FIX = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIX / name).read_text())
