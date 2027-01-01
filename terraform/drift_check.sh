#!/usr/bin/env bash
set -euo pipefail
# Thin compatibility entry point. Only the guarded workflow can access remote state.
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
exec python3 "$root/scripts/terraform_ci.py" drift "${1:-}"
