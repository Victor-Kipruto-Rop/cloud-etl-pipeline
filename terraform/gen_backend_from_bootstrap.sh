#!/usr/bin/env bash
set -euo pipefail
# Render to stdout only, without writing account bindings to tracked files.
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$root/scripts"
python3 - "${1:-}" <<'PY'
import json
import sys
from terraform_ci import backend
for k, v in backend(sys.argv[1]).items():
    print(f"{k} = {json.dumps(v)}")
PY
