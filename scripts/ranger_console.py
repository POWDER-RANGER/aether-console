"""Old name of aether_console.py, kept so existing shortcuts and commands keep working.

The game workbench is the Æther Console. Ranger Console is a separate application (POWDER-RANGER/ranger-console:
MSI host health, Ollama evidence tasks and the Kali VM), so the workbench no longer uses that name.
"""

import runpy
from pathlib import Path

if __name__ == "__main__":
    runpy.run_path(str(Path(__file__).with_name("aether_console.py")), run_name="__main__")
