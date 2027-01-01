#!/usr/bin/env bash
# No credentials, Docker, SDK, Terraform installation or network required.
set -euo pipefail
cd "$(dirname "$0")/.."
for file in terraform/{init_workspace,drift_check,gen_backend_from_bootstrap}.sh; do
  bash -n "$file"
done
sandbox=$(mktemp -d)
trap 'rm -rf -- "$sandbox"' EXIT
py=$(command -v python3)
for cmd in bash dirname python3; do ln -s "$(command -v "$cmd")" "$sandbox/$cmd"; done
# Do not expose any installed aws/terraform executables or inherited cloud variables.
env -i PATH="$sandbox" HOME="$sandbox" TMPDIR="$sandbox" "$py" -B scripts/test_cloud.py
python3 -m compileall -q src ingest etl tests dags scripts
echo 'Offline checks passed. Run the separate module inventory before cloud validation.'
