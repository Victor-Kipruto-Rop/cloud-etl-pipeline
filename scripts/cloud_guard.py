"""Small command boundary shared by the opt-in cloud workflows."""
import json
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class Blocked(RuntimeError):
    pass


def require(ok, reason):
    if not ok:
        raise Blocked(reason)


def setting(name, pattern):
    value = os.getenv(name, "")
    require(re.fullmatch(pattern, value), f"Missing or invalid {name}")
    return value


def context(scheduled=False):
    require(os.getenv("GITHUB_ACTIONS") == "true" and
            os.getenv("GITHUB_REPOSITORY") == "Victor-Kipruto-Rop/cloud-etl-pipeline" and
            os.getenv("GITHUB_REF") == "refs/heads/main", "Only the canonical main branch is eligible")
    event = os.getenv("GITHUB_EVENT_NAME")
    require(event == "workflow_dispatch" or scheduled and event == "schedule",
            "Unexpected trigger")
    return setting("GITHUB_SHA", "[0-9a-f]{40}")


def aws(service, operation, *args):
    # Retrying an ambiguous start can duplicate work. Never replay writes here.
    env = dict(os.environ, AWS_PAGER="", AWS_MAX_ATTEMPTS="1",
               AWS_EC2_METADATA_DISABLED="true", AWS_IGNORE_CONFIGURED_ENDPOINT_URLS="true")
    try:
        p = subprocess.run(["aws", service, operation, *args, "--output", "json",
                            "--cli-connect-timeout", "5", "--cli-read-timeout", "20"],
                           check=True, capture_output=True, timeout=55, env=env)
        return json.loads(p.stdout or b"{}")
    except (subprocess.SubprocessError, ValueError, OSError) as exc:
        raise Blocked(f"AWS {service} {operation} failed. Check service history before retrying.") from exc


def identity():
    account = setting("AWS_ACCOUNT_ID", "[0-9]{12}")
    require(aws("sts", "get-caller-identity").get("Account") == account,
            "Unexpected AWS account")
    return account


def summary(message):
    print(message, flush=True)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
            print(message, file=out)
