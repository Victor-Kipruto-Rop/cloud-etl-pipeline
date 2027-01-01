"""Run only against a configured, existing workspace. No bootstrap or migration."""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from cloud_guard import ROOT, Blocked, aws, context, identity, require, setting, summary

TF = ROOT / "terraform"
TARGETS = ("dev", "staging", "prod")


def modules():
    sources = re.findall(r'^\s*source\s*=\s*"(\./modules/[^"]+)"', (TF / "main.tf").read_text(), re.M)
    missing = [s for s in sources if not any((TF / s).glob("*.tf"))]
    require(sources and not missing, "Missing Terraform module sources: " + ", ".join(missing))


def backend(target):
    require(target in TARGETS, "Unknown environment")
    account = setting("AWS_ACCOUNT_ID", "[0-9]{12}")
    region = setting("AWS_REGION", "[a-z]{2}-[a-z]+-[0-9]+")
    entry = json.loads(os.getenv("TF_BACKENDS_JSON") or "{}").get(target, {})
    bucket, table = entry.get("bucket", ""), entry.get("table", "")
    require(re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", bucket) and
            re.fullmatch(r"[A-Za-z0-9_.-]{3,255}", table) and
            entry.get("account") == account and entry.get("region") == region,
            f"{target}: missing or invalid backend binding")
    require(set(entry) == {"bucket", "table", "account", "region", "topic"},
            "Unexpected backend fields. Verify the existing workspace layout.")
    require(re.fullmatch(f"arn:aws:sns:{region}:{account}:[A-Za-z0-9_-]+", entry["topic"]),
            "Missing or invalid monitoring topic")
    # Preserve existing repository workspace layout exactly.
    return dict(bucket=bucket, dynamodb_table=table, region=region,
                key=f"cloud-etl-pipeline/{target}/terraform.tfstate",
                workspace_key_prefix="env", encrypt=True)


def check_state(target, config):
    account = identity()
    owner = ["--bucket", config["bucket"], "--expected-bucket-owner", account]
    version = aws("s3api", "get-bucket-versioning", *owner)
    require(version.get("Status") == "Enabled", "State bucket versioning is not enabled")
    obj = aws("s3api", "head-object", *owner, "--key",
              f"{config['workspace_key_prefix']}/{target}/{config['key']}")
    require(obj.get("ContentLength", 0) > 0, "Missing or empty workspace state")
    table = aws("dynamodb", "describe-table", "--table-name", config["dynamodb_table"])["Table"]
    require(table["TableStatus"] == "ACTIVE" and
            table["KeySchema"] == [{"AttributeName": "LockID", "KeyType": "HASH"}] and
            {"AttributeName": "LockID", "AttributeType": "S"} in table["AttributeDefinitions"],
            "Invalid DynamoDB lock table")


def apply_gate(target, sha):
    require(os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch" and
            os.getenv("GITHUB_RUN_ATTEMPT") == "1" and
            os.getenv("TF_APPLY_ENABLED") == "true" and
            os.getenv("TF_STATE_REVIEW_SHA") == sha and
            os.getenv("TF_OPERATION") == "apply" and
            os.getenv("TF_TARGET") == target and target in TARGETS and
            os.getenv("CONFIRM") == f"APPLY {target} {sha}", "Apply gate closed")
    return setting("REVIEWED_PLAN", "[a-f0-9]{64}")


def review(plan, sha, target, config):
    # Wall clock changes between review and dispatch. Any other difference blocks.
    plan = dict(plan)
    plan.pop("timestamp", None)
    require(not plan.get("errored") and not plan.get("deferred_changes") and
            plan.get("complete", True) and plan.get("applyable", True), "Incomplete plan")
    actions = []
    for change in plan.get("resource_changes", []):
        ops = change["change"]["actions"]
        require(ops in (["no-op"], ["read"], ["create"], ["update"]),
                "Delete, replacement or unsupported action requires separate review")
        if ops != ["no-op"]:
            actions.append(f"{change['address']} ({', '.join(ops)})")
    body = json.dumps([sha, target, config, plan], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest(), actions


def execute(target, mode, sha):
    require(mode in ("drift", "plan", "apply", "init"), "Bad Terraform operation")
    expected = apply_gate(target, sha) if mode == "apply" else None
    modules()
    cfg = backend(target)
    from glue_ci import release
    image = setting("PROCESSING_IMAGE", r"[0-9]{12}\.dkr\.ecr\.[a-z0-9-]+\.amazonaws\.com/[a-z0-9_./-]+@sha256:[a-f0-9]{64}")
    require(image.startswith(f"{os.environ['AWS_ACCOUNT_ID']}.dkr.ecr.{cfg['region']}."), "Image registry mismatch")
    topic = json.loads(os.getenv("TF_BACKENDS_JSON") or "{}")[target].get("topic", "")
    check_state(target, cfg)
    with tempfile.TemporaryDirectory() as work:
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("TF_", "CONFIRM", "REVIEWED_PLAN"))}
        env.update(TF_VAR_glue_release=release()[0], TF_VAR_processing_image=image,
                   TF_DATA_DIR=work, TF_IN_AUTOMATION="true", TF_INPUT="0",
                   TF_VAR_environment=target, TF_VAR_alert_topic_arn=topic, TF_VAR_aws_account_id=env["AWS_ACCOUNT_ID"],
                   TF_VAR_aws_region=cfg["region"])
        def tf(*args, check=True, capture=False):
            return subprocess.run(["terraform", *args], cwd=TF, check=check, env=env,
                                  stdout=subprocess.PIPE if capture else None, timeout=6600 if args[0] == "apply" else 1500)
        file = Path(work) / "backend.hcl"
        file.write_text("".join(f"{k} = {json.dumps(v)}\n" for k, v in cfg.items()))
        tf("init", "-input=false", "-lockfile=readonly", "-backend-config=" + str(file))
        tf("workspace", "select", target)
        require(tf("workspace", "show", capture=True).stdout.strip().decode() == target,
                "Selected workspace mismatch")
        tf("validate", "-no-color")
        if mode == "init":
            return 0
        plan = str(Path(work) / "review.tfplan")
        options = ["-refresh-only"] if mode == "drift" else ["-out=" + plan]
        rc = tf("plan", "-input=false", "-no-color", "-lock-timeout=60s",
                "-detailed-exitcode", *options, check=False).returncode
        if rc != 2:
            if rc == 0:
                require(mode != "apply", "Reviewed changes are no longer present")
                summary(f"{target}: no changes")
            else:
                summary(f"{target}: plan failed (exit {rc})")
            return rc if rc >= 0 else 1
        if mode == "drift":
            summary(f"{target}: refresh-only plan reports drift (exit 2)")
            return 2
        document = json.loads(tf("show", "-json", plan, capture=True).stdout)
        digest, actions = review(document, sha, target, cfg)
        summary(f"{target} | {sha} | {len(actions)} resource actions | review digest `{digest}`")
        if mode == "apply":
            require(expected == digest, "Plan differs from the reviewed digest")
            tf("apply", "-input=false", "-lock-timeout=60s", plan)
            summary(f"{target}: applied the verified saved plan")
        return 0


def main(mode, target):
    require(target in TARGETS, "Unknown environment")
    sha = context(scheduled=mode == "drift")
    require(os.getenv("TF_CLOUD_ENABLED") == "true", "Terraform cloud operations disabled")
    require(os.getenv("TF_TARGET") == target, "Wrong target")
    if mode == "drift":
        require(os.getenv("TF_DRIFT_ENABLED") == "true", "Drift gate closed")
    if mode == "preflight":
        modules()
        backend(target)
        return 0
    return execute(target, mode, sha)


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["modules"]:
            modules()
            sys.exit(0)
        sys.exit(main(*sys.argv[1:]))
    except subprocess.CalledProcessError as exc:
        print(f"Terraform setup or execution error (exit {exc.returncode})", file=sys.stderr)
        sys.exit(1 if exc.returncode <= 0 or exc.returncode == 2 else exc.returncode)
    except (Blocked, OSError, ValueError, TypeError, AttributeError, KeyError, subprocess.TimeoutExpired) as exc:
        print(str(exc) if isinstance(exc, Blocked) else f"Setup error: {type(exc).__name__}", file=sys.stderr)
        sys.exit(1)
