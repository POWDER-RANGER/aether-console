#!/usr/bin/env bash
# Sets up bot training on Linux, at home or on a rented machine.
#   ./setup.sh        for a machine with an NVIDIA card
#   ./setup.sh cpu    for one without (a much smaller download)
set -euo pipefail
cd "$(dirname "$0")"
index=cu126
[ "${1:-}" = cpu ] && index=cpu
echo "[1/4] Python 3.12 environment in .venv"
if command -v uv >/dev/null; then uv venv --python 3.12 .venv; pip=(uv pip install --python .venv/bin/python)
else python3.12 -m venv .venv; pip=(.venv/bin/python -m pip install); fi
echo "[2/4] PyTorch ($index)"
"${pip[@]}" -r requirements-torch.txt --index-url "https://download.pytorch.org/whl/$index"
echo "[3/4] Simulator, RLGym and RLBot's Python side"
"${pip[@]}" -r requirements.txt
echo "[4/4] Check"
.venv/bin/python -m rltrain doctor
.venv/bin/python -m pytest -q -p no:cacheprovider tests
