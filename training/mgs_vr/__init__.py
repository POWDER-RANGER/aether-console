"""Practice in VR Missions before the main game. Start with README.md in this folder."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIVE = ROOT / "agent-eval" / "live"  # the live tools are plain modules in a folder with a dash in its name

if str(LIVE) not in sys.path:
    sys.path.insert(0, str(LIVE))
