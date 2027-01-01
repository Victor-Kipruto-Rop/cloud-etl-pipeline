"""Offline regression suite. Use bash scripts/verify_cloud.sh from any checkout."""
import ast
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest
from unittest.mock import patch
import zipfile

import cloud_guard as guard
import glue_ci as glue
import terraform_ci as tf

ROOT = guard.ROOT
WF = ROOT / ".github/workflows"
SHA = "b" * 40
ACCOUNT = "123456789012"
DAY = "2027-01-01"
CONFIG = {e: dict(account=ACCOUNT, region="us-east-1", bucket="test-state-" + e,
                  table="test-lock-" + e, topic=f"arn:aws:sns:us-east-1:{ACCOUNT}:alerts")
          for e in tf.TARGETS}
PLAN = {"timestamp": "first", "resource_changes": [
    {"address": "module.example.bucket", "change": {"actions": ["update"]}}]}


def workflow(name):
    return (WF / (name + ".yml")).read_text()


class Offline(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.enterContext(patch.dict(os.environ, dict(
            GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_ACTIONS="true",
            GITHUB_REF="refs/heads/main", GITHUB_RUN_ATTEMPT="1", GITHUB_SHA=SHA,
            GITHUB_REPOSITORY="Victor-Kipruto-Rop/cloud-etl-pipeline",
            GITHUB_OUTPUT=str(self.tmp / "output"), GITHUB_STEP_SUMMARY=str(self.tmp / "summary"),
            AWS_ACCOUNT_ID=ACCOUNT, AWS_REGION="us-east-1", TF_BACKENDS_JSON=json.dumps(CONFIG),
            TF_CLOUD_ENABLED="true", TF_DRIFT_ENABLED="true", TF_APPLY_ENABLED="true", TF_OPERATION="apply", TF_STATE_REVIEW_SHA=SHA,
            PROCESSING_IMAGE=ACCOUNT + ".dkr.ecr.us-east-1.amazonaws.com/features@sha256:" + "a"*64, TF_TARGET="dev",
            CONFIRM="APPLY dev " + SHA, ETL_DATA_BUCKET="data-fixture", ETL_ENABLED="true", ETL_TARGET="prod",
            GLUE_SCRIPTS_BUCKET="scripts-fixture", DOMAIN="ecommerce", DATA_DATE=DAY)))
        self.enterContext(patch.object(guard, "aws", side_effect=AssertionError("unexpected AWS")))
        self.enterContext(patch.object(glue, "aws", side_effect=AssertionError("unexpected Glue")))
        self.enterContext(patch.object(tf, "aws", side_effect=AssertionError("unexpected backend")))
        self.enterContext(patch.object(glue.time, "sleep"))
        self.enterContext(patch.object(glue.time, "time", return_value=100))


class Infrastructure(Offline):
    def setUp(self):
        super().setUp()
        self.calls = []
        self.tf = self.tmp / "terraform"
        self.tf.mkdir()
        (self.tf / "main.tf").write_text('module "x" {\n source = "./modules/x"\n}\n')
        (self.tf / "modules/x").mkdir(parents=True)
        (self.tf / "modules/x/main.tf").write_text('# local test fixture')
        self.enterContext(patch.object(tf, "TF", self.tf))
        self.enterContext(patch.object(tf, "identity", return_value=ACCOUNT))
        self.enterContext(patch.object(tf, "aws", side_effect=self.state))
        self.enterContext(patch.object(subprocess, "run", side_effect=self.cli))
        self.rc, self.workspace, self.version = 2, "dev", "Enabled"
        self.lock = "ACTIVE"
        self.state_size = 12
        self.document = PLAN
        self.failure = ""
        os.environ["REVIEWED_PLAN"] = tf.review(PLAN, SHA, "dev", tf.backend("dev"))[0]

    def state(self, service, operation, *args):
        if operation == "head-object":
            self.assertIn("env/dev/cloud-etl-pipeline/dev/terraform.tfstate", args)
            return {"ContentLength": self.state_size}
        if operation == "get-bucket-versioning":
            return {"Status": self.version}
        self.assertEqual(operation, "describe-table")
        return {"Table": {"TableStatus": self.lock,
                          "KeySchema": [{"AttributeName": "LockID", "KeyType": "HASH"}],
                          "AttributeDefinitions": [{"AttributeName": "LockID", "AttributeType": "S"}]}}

    def cli(self, cmd, *, cwd, env, **kwargs):
        self.calls.append(cmd)
        self.assertEqual(cmd[0], "terraform")
        self.assertEqual(cwd, self.tf)
        self.assertEqual(env["TF_VAR_environment"], "dev")
        self.assertNotIn("TF_WORKSPACE", env)
        self.assertNotIn("TF_CLI_ARGS", env)
        self.assertNotIn("new", cmd)
        self.assertNotIn("-auto-approve", cmd)
        self.work = Path(env["TF_DATA_DIR"])
        self.assertTrue(self.work.is_dir())
        if cmd[1] == self.failure:
            raise subprocess.CalledProcessError(2, cmd)
        if cmd[1] == "init":
            backend = Path(cmd[-1].split("=", 1)[1]).read_text()
            self.assertIn('bucket = "test-state-dev"', backend)
        if cmd[1] == "plan" and cmd[-1].startswith("-out="):
            Path(cmd[-1][5:]).write_bytes(b"reviewed")
        if cmd[1] == "apply":
            self.assertEqual(Path(cmd[-1]).read_bytes(), b"reviewed")
        data = json.dumps(self.document) if cmd[1] == "show" else self.workspace
        return subprocess.CompletedProcess(cmd, self.rc if cmd[1] == "plan" else 0, data.encode())

    def test_plan_review_no_apply(self):
        self.assertEqual(tf.main("plan", "dev"), 0)
        self.assertNotIn("apply", [cmd[1] for cmd in self.calls])
        self.assertFalse(self.work.exists())

    def test_reviewed_apply_exact_saved_plan(self):
        self.document = dict(PLAN, timestamp="later")
        self.assertEqual(tf.main("apply", "dev"), 0)
        self.assertEqual(self.calls[-1][1], "apply")
        self.assertEqual(self.calls[-1][-1], self.calls[-2][-1])
        self.assertFalse(self.work.exists())

    def test_drift_exit_codes(self):
        for self.rc in (0, 1, 2, 42, 127, 255):
            self.assertEqual(tf.main("drift", "dev"), self.rc)
            self.assertIn("-refresh-only", self.calls[-1])
            self.assertNotIn("apply", [cmd[1] for cmd in self.calls])

    def test_closed_gates(self):
        for key, invalid in [
            ("GITHUB_REF", "refs/heads/feature"), ("GITHUB_EVENT_NAME", "push"),
            ("GITHUB_EVENT_NAME", "schedule"), ("GITHUB_EVENT_NAME", "pull_request"),
            ("GITHUB_RUN_ATTEMPT", "2"), ("GITHUB_REPOSITORY", "other/repo"),
            ("TF_STATE_REVIEW_SHA", ""), ("TF_OPERATION", "plan"), ("TF_APPLY_ENABLED", "false"), ("TF_CLOUD_ENABLED", ""),
            ("CONFIRM", "APPLY prod " + SHA), ("TF_TARGET", "prod"), ("REVIEWED_PLAN", ""),
            ("GITHUB_SHA", "f" * 40),
        ]:
            with self.subTest(key=key), patch.dict(os.environ, {key: invalid}):
                with self.assertRaises(guard.Blocked):
                    tf.main("apply", "dev")
                self.assertEqual(self.calls, [])

    def test_delete_replace_rejected(self):
        for actions in (["delete"], ["create", "delete"], ["forget"]):
            self.document = {"resource_changes": [{"change": {"actions": actions}}]}
            with self.assertRaises(guard.Blocked):
                tf.main("apply", "dev")
        self.assertNotIn("apply", [cmd[1] for cmd in self.calls])

    def test_changed_plan_rejected(self):
        self.document = dict(PLAN, variables={"other": "value"})
        with self.assertRaisesRegex(guard.Blocked, "differs"):
            tf.main("apply", "dev")
        self.assertNotIn("apply", [cmd[1] for cmd in self.calls])

    def test_missing_module(self):
        (self.tf / "modules/x/main.tf").unlink()
        with self.assertRaisesRegex(guard.Blocked, "modules/x"):
            tf.main("plan", "dev")
        self.assertFalse(self.calls)

    def test_incomplete_backend(self):
        for key in ("account", "region", "bucket", "topic", "table"):
            with patch.dict(os.environ, TF_BACKENDS_JSON=json.dumps(
                    {"dev": dict(CONFIG["dev"], **{key: "<invalid>"})})):
                with self.assertRaises(guard.Blocked):
                    tf.main("plan", "dev")
        self.assertFalse(self.calls)

    def test_lock_version_and_state(self):
        for attr, value in (("lock", "CREATING"), ("version", "Suspended"), ("state_size", 0)):
            with patch.object(self, attr, value), self.assertRaises(guard.Blocked):
                tf.main("drift", "dev")
        self.assertFalse(self.calls)

    def test_workspace_mismatch(self):
        self.workspace = "prod"
        with self.assertRaises(guard.Blocked):
            tf.main("drift", "dev")
        self.assertNotIn("plan", [cmd[1] for cmd in self.calls])

    def test_no_change_cannot_apply(self):
        self.rc = 0
        with self.assertRaises(guard.Blocked):
            tf.main("apply", "dev")
        self.assertNotIn("apply", [cmd[1] for cmd in self.calls])

    def test_setup_exit_2(self):
        self.failure = "init"
        with self.assertRaises(subprocess.CalledProcessError):
            tf.main("drift", "dev")
        self.assertFalse(self.work.exists())
        self.assertEqual(len(self.calls), 1)


class Workflow(Offline):
    def test_no_inline_apply_or_auto_approve(self):
        for p in WF.glob("*.yml"):
            body = p.read_text()
            self.assertNotIn("-auto-approve", body)
            self.assertNotRegex(body, r"terraform\s+apply\b")
            if "terraform_ci.py apply" in body:
                self.assertEqual(p.name, "deploy_terraform.yml")
        self.assertNotIn("id-token", workflow("bootstrap-state"))

    def test_apply_workflow(self):
        body = workflow("deploy_terraform")
        apply = body.split("\n  apply:\n")[1]
        self.assertEqual(body.count("terraform_ci.py apply"), 1)
        for token in ("needs: [verify, production-approval]", "needs.verify.result == 'success'",
                      "needs['production-approval'].result == 'success'", "github.event_name == 'workflow_dispatch'",
                      "refs/heads/main", "inputs.operation == 'apply'", "inputs.confirm ==",
                      "TF_APPLY_ENABLED == 'true'", "environment:", "production",
                      "TF_APPLY_ROLE_ARN", "inputs.digest", "github.run_attempt == 1"):
            self.assertIn(token, apply)
        self.assertNotIn("id-token", body.split("\n  plan:\n")[0])

    def test_real_drift_shell(self):
        body = workflow("terraform-drift-detection")
        self.assertIn("fail-fast: false", body)
        self.assertIn("target: [dev, staging, prod]", body)
        self.assertIn("terraform_wrapper: false", body)
        script = textwrap.dedent(body.split("        run: |\n")[-1])
        (self.tmp / "terraform").mkdir()
        (self.tmp / "terraform/drift_check.sh").write_text('exit "$CODE"\n')
        for rc in (0, 1, 2, 42, 127):
            result = subprocess.run(["/bin/bash", "-eo", "pipefail", "-c", script],
                                    cwd=self.tmp, env=dict(os.environ, CODE=str(rc), TF_TARGET="dev"),
                                    timeout=5, capture_output=True, text=True)
            self.assertEqual(result.returncode, 1 if rc == 2 else rc)
            self.assertEqual("drift detected" in result.stdout, rc == 2)

    def test_no_glue_push_delete_or_untrusted_shell(self):
        deploy, run = workflow("deploy_glue"), workflow("run_pipeline")
        self.assertNotIn("push:", deploy)
        for text in (deploy, run):
            self.assertNotIn("--delete", text)
            self.assertNotIn("aws glue wait", text)
            self.assertNotIn("AWS_SECRET_ACCESS_KEY", text)
            self.assertIn("id-token: write", text)
            self.assertNotRegex(text, r"run: .*\$\{\{")
        self.assertIn("ETL_SCHEDULE_ENABLED == 'true'", run)

    def test_backend_and_helper(self):
        root = (ROOT / "terraform/main.tf").read_text()
        self.assertIn('backend "s3" {}', root)
        self.assertNotIn("module.monitoring.sns_topic_arn", root)
        for p in (ROOT / "terraform").rglob("*.tf"):
            self.assertNotIn("</oldString>", p.read_text())
        p = subprocess.run(["bash", "terraform/gen_backend_from_bootstrap.sh", "prod"],
                           cwd=ROOT, check=True, capture_output=True, text=True)
        self.assertIn("cloud-etl-pipeline/prod/terraform.tfstate", p.stdout)

    def test_wrong_account(self):
        with patch.object(guard, "aws", return_value={"Account": "987654321012"}):
            with self.assertRaises(guard.Blocked):
                guard.identity()


class CommandBoundary(Offline):
    """Exercise the actual helper, argument parsing and exception mapping."""

    def setUp(self):
        super().setUp()
        import shutil
        for name in ("scripts", "terraform", "bin"):
            (self.tmp / name).mkdir()
        shutil.copytree(ROOT / "etl", self.tmp / "etl")
        for path in ("scripts/glue_ci.py", "scripts/cloud_guard.py", "scripts/terraform_ci.py",
                     "terraform/drift_check.sh", "terraform/main.tf"):
            shutil.copyfile(ROOT / path, self.tmp / path)
        self.env = dict(os.environ, PATH=str(self.tmp / "bin"), FAKE_RC="0",
                        CALLS=str(self.tmp / "calls"))
        for tool in ("bash", "python3", "dirname"):
            (self.tmp / "bin" / tool).symlink_to(shutil.which(tool))
        for exe, body in {
            "terraform": """#!/bin/bash
echo "$*" >> "$CALLS"
case "$1 $2" in
  'init '*) exit "${SETUP_RC:-0}" ;;
  'workspace select'|'validate '*) exit 0 ;;
  'workspace show') echo dev ;;
  'plan '*) exit "$FAKE_RC" ;;
  *) exit 91 ;;
esac
""",
            "aws": """#!/bin/bash
echo "$1 $2" >> "$CALLS"
case "$2" in
  get-caller-identity) echo '{"Account":"123456789012"}' ;;
  get-bucket-versioning) echo '{"Status":"Enabled"}' ;;
  head-object) echo '{"ContentLength":100}' ;;
  describe-table) echo '{"Table":{"TableStatus":"ACTIVE","KeySchema":[{"AttributeName":"LockID","KeyType":"HASH"}],"AttributeDefinitions":[{"AttributeName":"LockID","AttributeType":"S"}]}}' ;;
  *) exit 92 ;;
esac
""",
        }.items():
            file = self.tmp / "bin" / exe
            file.write_text(body)
            file.chmod(0o700)

    def run_helper(self, **env):
        return subprocess.run(["/bin/bash", "terraform/drift_check.sh", "dev"],
                              env=dict(self.env, **env), cwd=self.tmp, timeout=8,
                              capture_output=True, text=True)

    def fixture(self):
        # Minimal synthetic module for command routing only, never part of the real root.
        (self.tmp / "terraform/main.tf").write_text('module "test" {\n source = "./modules/test"\n}\n')
        file = self.tmp / "terraform/modules/test/main.tf"
        file.parent.mkdir(parents=True)
        file.write_text("# test only")

    def test_absent_sources_before_auth(self):
        p = self.run_helper()
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("Missing Terraform module sources", p.stderr)
        self.assertFalse(Path(self.env["CALLS"]).exists())

    def test_setup_two_is_not_drift(self):
        self.fixture()
        p = self.run_helper(SETUP_RC="2")
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("exit 2", p.stderr)
        self.assertNotIn("plan ", Path(self.env["CALLS"]).read_text())

    def test_real_drift_helper(self):
        self.fixture()
        for rc in (0, 1, 2, 42, 127):
            result = self.run_helper(FAKE_RC=str(rc))
            self.assertEqual(result.returncode, rc, result.stderr)
        calls = Path(self.env["CALLS"]).read_text()
        self.assertEqual(calls.count("-refresh-only"), 5)
        self.assertNotIn("apply", calls)
        self.assertNotIn("workspace new", calls)

    def test_disabled_drift(self):
        self.fixture()
        p = self.run_helper(TF_DRIFT_ENABLED="false")
        self.assertEqual(p.returncode, 1)
        self.assertFalse(Path(self.env["CALLS"]).exists())


class ETL(Offline):
    def setUp(self):
        super().setUp()
        self.ops = []
        self.jobs = ["WAITING", "STARTING", "RUNNING", "SUCCEEDED"]
        self.history = [[], [self.row("RUNNING")], [self.row("COMPLETED")]]
        self.release, self.files = glue.release()
        self.enterContext(patch.object(glue, "aws", side_effect=self.api))
        self.script = f"s3://scripts-fixture/{self.release}/ecommerce_transform.py"
        self.input_size = 1
        self.existing = 0
        self.run_id = "jr_fixture"
        self.actual_id = self.run_id
        self.enterContext(patch.object(glue, "identity", return_value=ACCOUNT))
        os.environ["CONFIRM"] = "RUN " + SHA

    @staticmethod
    def row(state, uid="crawl-1", start="1970-01-01T00:01:41Z"):
        return {"State": state, "CrawlId": uid, "StartTime": start}

    def api(self, service, op, *args):
        self.ops.append(op)
        def val(flag):
            return args[args.index(flag) + 1]
        if op == "head-object":
            if val("--bucket") == "data-fixture":
                self.assertTrue(val("--key").startswith("raw/ecommerce/" + DAY + "/"))
                return {"ContentLength": self.input_size}
            blob = self.files[val("--key").split("/")[-1]]
            return {"ChecksumSHA256": base64.b64encode(hashlib.sha256(blob).digest()).decode()}
        if op == "list-objects-v2":
            if val("--prefix").startswith("raw/finance/"):
                return {"Contents":[]}
            self.assertEqual(val("--max-items"), "1")
            self.assertEqual(val("--page-size"), "1")
            return {"Contents": [{"Key": "already-written"}] if self.existing else []}
        if op == "put-object":
            self.assertEqual(val("--if-none-match"), "*")
            self.assertTrue(Path(val("--body")).is_file())
            return {}
        self.assertEqual(service, "glue")
        if op == "get-job":
            return {"Job": {"Command": {"ScriptLocation": self.script}}}
        if op == "start-job-run":
            self.arguments = json.loads(val("--arguments"))
            return {"JobRunId": self.run_id}
        if op == "get-job-run":
            self.assertEqual(val("--run-id"), "jr_fixture")
            return {"JobRun": {"JobName": val("--job-name"), "Id": self.actual_id,
                               "JobRunState": self.jobs.pop(0)}}
        if op == "get-crawler":
            return {"Crawler": {"State": "READY"}}
        if op == "list-crawls":
            return {"Crawls": self.history.pop(0)}
        if op == "start-crawler":
            return {}
        raise AssertionError(op)

    def test_all_domains_with_distinct_run_ids(self):
        import threading
        calls = []
        targets = {}
        lock = threading.Lock()
        def api(service, op, *args):
            def arg(key):
                return args[args.index(key)+1]
            with lock:
                calls.append(op)
            if op == "get-job":
                name = arg("--job-name").split("-")[1]
                uri = f"s3://scripts-fixture/{self.release}/{name}_transform.py"
                return {"Job":{"Command":{"ScriptLocation":uri}}}
            if op == "head-object" and arg("--bucket") == "data-fixture":
                return {"ContentLength": 18}
            if op == "list-objects-v2":
                prefix = arg("--prefix")
                if prefix.startswith("raw/finance/"):
                    return {"Contents":[{"Key":prefix+"f.txt","Size":128}]}
                return {}
            if op == "start-job-run":
                job = arg("--job-name")
                self.assertTrue(job.startswith("dev-"))
                targets[job] = json.loads(arg("--arguments"))
                return {"JobRunId":"jr_" + job}
            if op == "get-job-run":
                job = arg("--job-name")
                self.assertEqual(arg("--run-id"), "jr_" + job)
                return {"JobRun":{"Id":"jr_"+job, "JobName":job,"JobRunState":"SUCCEEDED"}}
            return self.api(service,op,*args)
        with patch.dict(os.environ,DOMAIN="all",ETL_TARGET="dev"), patch.object(
                glue,"aws",side_effect=api), patch.object(glue,"crawl",return_value="fresh") as crawl:
            glue.main("execute")
        self.assertEqual(crawl.call_count,5)
        self.assertEqual(calls[:calls.index("start-job-run")].count("get-job"),5)
        self.assertEqual(len(targets),5)
        for name in glue.DOMAINS:
            args = targets[f"dev-{name}-transform-job"]
            self.assertEqual(args["--PROCESSED_S3_PATH"],f"s3://data-fixture/processed/{name}/{DAY}")

    def test_finance_requires_both_file_groups(self):
        self.script = f"s3://scripts-fixture/{self.release}/finance_transform.py"
        with patch.dict(os.environ,DOMAIN="finance"), self.assertRaisesRegex(guard.Blocked,"finance data"):
            glue.main("execute")
        self.assertNotIn("start-job-run",self.ops)

    def test_guard_lambda(self):
        import importlib.util
        import sys
        from unittest.mock import MagicMock
        from datetime import datetime, timezone
        spec = importlib.util.spec_from_file_location("guard_lambda", ROOT / "terraform/modules/lambda/guard.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        sdk = MagicMock()
        client = sdk.client.return_value
        client.get_crawler.return_value = {"Crawler":{"State":"READY"}}
        client.list_objects_v2.return_value = {"KeyCount":0}
        with patch.dict(sys.modules, boto3=sdk), patch.dict(
                os.environ, BUCKET="fixture", DOMAINS="climate,sports", PREFIX="dev-"):
            e = dict(domain="sports",date=DAY,op="prepare")
            result = module.handler(e,None)
            self.assertEqual(result["args"]["--RAW_S3_PATH"],f"s3://fixture/raw/sports/{DAY}")
            client.list_objects_v2.return_value = {"KeyCount":1}
            with self.assertRaises(ValueError):
                module.handler(e,None)
            with self.assertRaises(ValueError):
                module.handler(dict(e,domain="unknown"),None)
            event = module.handler(dict(e,op="crawl"),None)
            client.start_crawler.assert_called_once_with(Name="dev-sports-crawler")
            client.list_crawls.return_value = {"Crawls":[{"StartTime":datetime.fromtimestamp(105,timezone.utc),"State":"COMPLETED"}]}
            self.assertTrue(module.handler(dict(event,op="poll"),None)["done"])

    def test_complete_manual(self):
        glue.main("preflight")
        self.assertEqual(self.ops, [])
        self.assertEqual((self.tmp / "output").read_text(), "day=" + DAY + "\n")
        glue.main("execute")
        self.assertEqual(self.arguments["--RAW_S3_PATH"], "s3://data-fixture/raw/ecommerce/" + DAY)
        self.assertEqual(self.arguments["--PROCESSED_S3_PATH"], "s3://data-fixture/processed/ecommerce/" + DAY)
        self.assertEqual(self.arguments["--INGESTION_DATE"], DAY)
        self.assertTrue(self.arguments["--extra-py-files"].endswith("/common.zip"))
        self.assertEqual(self.ops.count("start-job-run"), 1)
        self.assertEqual(self.ops.count("start-crawler"), 1)
        self.assertIn("crawl-1", (self.tmp / "summary").read_text())

    def test_schedule(self):
        with patch.dict(os.environ, GITHUB_EVENT_NAME="schedule", DOMAIN="", DATA_DATE=""):
            with self.assertRaises(guard.Blocked):
                glue.main("preflight")
            os.environ["ETL_SCHEDULE_ENABLED"] = "true"
            glue.main("preflight")
            self.assertRegex((self.tmp / "output").read_text(), r"^day=\d{4}-\d{2}-\d{2}\n$")

    def test_reject_partial_all(self):
        self.assertEqual(glue.selection("all", DAY), glue.DOMAINS)
        with patch.dict(glue.CONTRACTS, {}, clear=True), self.assertRaises(guard.Blocked):
            glue.selection("all", DAY)
        for d in ("", "../test"):
            with patch.dict(os.environ, DOMAIN=d), self.assertRaises(guard.Blocked):
                glue.main("execute")
        self.assertFalse(self.ops)

    def test_calendar_and_shell_input(self):
        for value in ("2027-02-29", "20270101", "2027-01-31\nextra", "$(date)", "2027-13-01"):
            with self.assertRaises(guard.Blocked):
                glue.selection("ecommerce", value)
        self.assertEqual(glue.selection("ecommerce", "2028-02-29"), ("ecommerce",))

    def test_unauthorized_dispatch_and_retry(self):
        for k, v in [("CONFIRM", ""), ("ETL_ENABLED", "false"), ("GITHUB_RUN_ATTEMPT", "2"),
                     ("GITHUB_EVENT_NAME", "push"), ("GITHUB_REF", "refs/heads/dev")]:
            with patch.dict(os.environ, {k: v}), self.assertRaises(guard.Blocked):
                glue.main("execute")
        self.assertFalse(self.ops)

    def test_existing_output(self):
        self.existing = 1
        with self.assertRaisesRegex(guard.Blocked, "populated"):
            glue.main("execute")
        self.assertNotIn("start-job-run", self.ops)

    def test_missing_input(self):
        self.input_size = 0
        with self.assertRaisesRegex(guard.Blocked, "Empty"):
            glue.main("execute")
        self.assertNotIn("start-job-run", self.ops)

    def test_wrong_release(self):
        self.script = "s3://old/script"
        with self.assertRaisesRegex(guard.Blocked, "release"):
            glue.main("execute")
        self.assertNotIn("start-job-run", self.ops)

    def test_bad_checksum(self):
        self.files["common.zip"] = b"unexpected"
        with self.assertRaisesRegex(guard.Blocked, "asset"):
            glue.main("execute")
        self.assertNotIn("start-job-run", self.ops)

    def test_missing_id(self):
        self.run_id = ""
        with self.assertRaises(guard.Blocked):
            glue.main("execute")
        self.assertNotIn("get-job-run", self.ops)

    def test_other_job(self):
        self.actual_id = "jr_wrong"
        with self.assertRaises(guard.Blocked):
            glue.main("execute")
        self.assertNotIn("start-crawler", self.ops)

    def test_terminal_failures(self):
        for state in ("STOPPED", "STOPPING", "ERROR", "FAILED", "TIMEOUT", "EXPIRED", "UNKNOWN"):
            self.jobs = [state]
            with self.assertRaises(guard.Blocked):
                glue.main("execute")
        self.assertNotIn("start-crawler", self.ops)

    def test_job_deadline(self):
        with self.assertRaisesRegex(guard.Blocked, "timed out"):
            glue.wait_job("job", self.run_id, attempts=2)
        self.assertEqual(self.ops, ["get-job-run"] * 2)

    def test_old_success(self):
        self.history = [[self.row("COMPLETED")], [self.row("COMPLETED")],
                        [self.row("COMPLETED", "late-old", "1970-01-01T00:00:01Z")]]
        with self.assertRaisesRegex(guard.Blocked, "timeout"):
            glue.crawl("test", attempts=2)

    def test_crawler_terminal_errors(self):
        for state in ("FAILED", "STOPPED", "UNKNOWN"):
            self.history = [[], [self.row(state)]]
            with self.assertRaisesRegex(guard.Blocked, "failed"):
                glue.crawl("test", attempts=1)

    def test_concurrent_crawls(self):
        self.history = [[], [self.row("RUNNING"), self.row("COMPLETED", "second")]]
        with self.assertRaisesRegex(guard.Blocked, "ambiguous"):
            glue.crawl("test", attempts=1)

    def test_release_package(self):
        with zipfile.ZipFile(io.BytesIO(self.files["common.zip"])) as bundle:
            for member in ("common/__init__.py", "common/utils.py", "common/data_quality.py",
                           "common/transformations.py"):
                self.assertIn(member, bundle.namelist())
        with self.assertRaises(guard.Blocked):
            glue.main("publish")
        with patch.dict(os.environ, CONFIRM="PUBLISH " + SHA, GLUE_PUBLISH_ENABLED="true"):
            glue.main("publish")
        self.assertEqual(self.ops.count("put-object"), 6)
        self.assertNotIn("start-job-run", self.ops)

    def test_quality_and_output_guards(self):
        tree = ast.parse(self.files["ecommerce_transform.py"])
        writes = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and
                  getattr(node.func, "id", "") == "write_to_s3_parquet"]
        self.assertEqual(len(writes), 5)
        for call in writes:
            self.assertEqual(next(k.value.value for k in call.keywords if k.arg == "mode"), "errorifexists")
        method = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
                      and n.name == "run_quality_checks")
        self.assertTrue(any(isinstance(n, ast.Raise) for n in ast.walk(method)))


if __name__ == "__main__":
    unittest.main(verbosity=2, buffer=True)
