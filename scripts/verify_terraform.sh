#!/usr/bin/env bash
# Linux amd64. No state, cloud credentials, real plans or apply.
set -euo pipefail
cd "$(dirname "$0")/.."
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cp terraform/{main,outputs,variables}.tf terraform/.terraform.lock.hcl "$work/"
mkdir "$work/modules" "$work/tests"
for name in airflow glue iam kinesis lambda monitoring networking redshift s3 sagemaker secrets step_functions; do
  mkdir "$work/modules/$name"
  cp "terraform/modules/$name/main.tf" "$work/modules/$name/"
done
cp terraform/modules/lambda/guard.py "$work/modules/lambda/"
cp terraform/tests/contract.tftest.hcl "$work/tests/"
# Pass a trusted provider mirror config only when explicitly requested.
config=()
if [[ -n ${LOCAL_TF_MIRROR_CONFIG:-} ]]; then
  config=("TF_CLI_CONFIG_FILE=$(realpath "$LOCAL_TF_MIRROR_CONFIG")")
fi
tf() {
  env -i PATH="$PATH" HOME="$work" CHECKPOINT_DISABLE=1 TF_IN_AUTOMATION=true \
    AWS_EC2_METADATA_DISABLED=true AWS_CONFIG_FILE=/dev/null AWS_SHARED_CREDENTIALS_FILE=/dev/null \
    "${config[@]}" terraform -chdir="$work" "$@"
}
tf fmt -check -recursive
tf init -backend=false -input=false -lockfile=readonly -no-color
tf validate -no-color
tf test -filter=tests/contract.tftest.hcl -no-color
