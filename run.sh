
#!/usr/bin/env bash
set -euo pipefail
APPDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
python3 -m venv "$APPDIR/.venv"
source "$APPDIR/.venv/bin/activate"
pip install -U pip wheel
pip install -r "$APPDIR/requirements.txt"
uvicorn app.main:app --host 0.0.0.0 --port 8080
