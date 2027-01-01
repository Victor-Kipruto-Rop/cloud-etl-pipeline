"""Guarded Glue release and execution. No cloud calls during import or preflight."""
import base64
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import time
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path

from cloud_guard import ROOT, Blocked, aws, context, identity, require, setting, summary

DOMAINS = ("ecommerce", "healthcare", "finance", "sports", "climate")
# Add a contract only once the transform, required input set and crawler are reviewed.
CONTRACTS = {
    "ecommerce": ("ecommerce-transform-job", "ecommerce-crawler", (
        "olist_orders_dataset.csv", "olist_customers_dataset.csv",
        "olist_products_dataset.csv", "olist_sellers_dataset.csv",
        "olist_order_items_dataset.csv", "product_category_name_translation.csv",
    )),
    "healthcare": ("healthcare-transform-job", "healthcare-crawler", ("heart.csv",)),
    "finance": ("finance-transform-job", "finance-crawler", ("Stocks/", "ETFs/")),
    "sports": ("sports-transform-job", "sports-crawler", ("database.sqlite",)),
    "climate": ("climate-transform-job", "climate-crawler", (
        "GlobalTemperatures.csv", "GlobalLandTemperaturesByCity.csv",
        "GlobalLandTemperaturesByCountry.csv", "GlobalLandTemperaturesByState.csv")),
}
SCRIPT_DIR = ROOT / "etl"


def selection(domain, day):
    require(domain in (*DOMAINS, "all"), "Invalid domain")
    targets = DOMAINS if domain == "all" else (domain,)
    missing = [d for d in targets if d not in CONTRACTS or
               not (SCRIPT_DIR / f"{d}_transform.py").is_file()]
    require(not missing, "No deployable contract for " + ", ".join(missing))
    require(re.fullmatch("[0-9]{4}-[0-9]{2}-[0-9]{2}", day), "Expected YYYY-MM-DD")
    try:
        date.fromisoformat(day)
    except ValueError as exc:
        raise Blocked("Invalid calendar date") from exc
    return targets


def release():
    # A stable archive makes independent builds of this revision comparable.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for path in sorted((SCRIPT_DIR / "common").glob("*.py")):
            archive.writestr(zipfile.ZipInfo("common/" + path.name), path.read_bytes())
        require("common/__init__.py" in archive.namelist(), "Missing Glue package")
    files = {"common.zip": buf.getvalue()}
    for d in CONTRACTS:
        name = f"{d}_transform.py"
        files[name] = (SCRIPT_DIR / name).read_bytes()
    digest = hashlib.sha256()
    for name, data in sorted(files.items()):
        digest.update(name.encode() + b"\0" + hashlib.sha256(data).digest())
    return "glue/releases/" + digest.hexdigest(), files


def assets(upload=False):
    bucket = setting("GLUE_SCRIPTS_BUCKET", "[a-z0-9][a-z0-9-]{1,61}[a-z0-9]")
    prefix, files = release()
    owner = setting("AWS_ACCOUNT_ID", "[0-9]{12}")
    with tempfile.TemporaryDirectory() as work:
        for name, data in files.items():
            key = f"{prefix}/{name}"
            args = ["--bucket", bucket, "--expected-bucket-owner", owner, "--key", key]
            checksum = base64.b64encode(hashlib.sha256(data).digest()).decode()
            if upload:
                path = Path(work) / name
                path.write_bytes(data)
                existing = aws("s3api", "list-objects-v2", "--bucket", bucket,
                               "--expected-bucket-owner", owner, "--prefix", key, "--page-size", "1", "--max-items", "1")
                if not any(x["Key"] == key for x in existing.get("Contents", [])):
                    aws("s3api", "put-object", *args, "--body", str(path),
                        "--if-none-match", "*", "--checksum-sha256", checksum)
            info = aws("s3api", "head-object", *args, "--checksum-mode", "ENABLED")
            require(info.get("ChecksumSHA256") == checksum, f"Unverified Glue asset: {name}")
    return f"s3://{bucket}/{prefix}"


def inputs(domain, day, scripts):
    job, crawler, files = CONTRACTS[domain]
    env = setting("ETL_TARGET", "dev|staging|prod")
    if env != "prod":
        job, crawler = f"{env}-{job}", f"{env}-{crawler}"
    data = setting("ETL_DATA_BUCKET", "[a-z0-9][a-z0-9-]{1,61}[a-z0-9]")
    require(data != os.getenv("GLUE_SCRIPTS_BUCKET"), "Separate data and scripts buckets required")
    raw = f"raw/{domain}/{day}"
    dest = f"processed/{domain}/{day}"
    owner = setting("AWS_ACCOUNT_ID", "[0-9]{12}")
    args = {"--RAW_S3_PATH": f"s3://{data}/{raw}",
            "--PROCESSED_S3_PATH": f"s3://{data}/{dest}",
            "--INGESTION_DATE": day, "--extra-py-files": scripts + "/common.zip"}
    definition = aws("glue", "get-job", "--job-name", job)["Job"]
    require(definition["Command"]["ScriptLocation"] == f"{scripts}/{domain}_transform.py",
            "Glue job must point to the verified release")
    require(not set(args).intersection(definition.get("NonOverridableArguments", {})),
            "Job settings override requested paths, date or dependencies")
    require(aws("glue", "get-crawler", "--name", crawler)["Crawler"]["State"] == "READY",
            "Crawler is busy")
    for name in files:
        if name.endswith("/"):
            objects = aws("s3api", "list-objects-v2", "--bucket", data,
                          "--expected-bucket-owner", owner, "--prefix", f"{raw}/{name}")
            require(any(o["Key"].endswith(".txt") and o["Size"] > 0
                        for o in objects.get("Contents", [])), f"Missing finance data in {name}")
            continue
        obj = aws("s3api", "head-object", "--bucket", data, "--key", f"{raw}/{name}",
                  "--expected-bucket-owner", owner)
        require(obj.get("ContentLength", 0) > 0, f"Empty raw input: {name}")
    listing = aws("s3api", "list-objects-v2", "--bucket", data, "--expected-bucket-owner", owner,
                  "--prefix", dest + "/", "--page-size", "1", "--max-items", "1")
    require(not listing.get("Contents") and not listing.get("NextToken"), "Destination already populated. Review before replay.")
    return job, crawler, args


def wait_job(job, run_id, attempts=300):
    for _ in range(attempts):
        run = aws("glue", "get-job-run", "--job-name", job, "--run-id", run_id)["JobRun"]
        require(run.get("Id") == run_id and run.get("JobName") == job, "Job run mismatch")
        state = run["JobRunState"]
        if state == "SUCCEEDED":
            return
        require(state in {"STARTING", "WAITING", "RUNNING"}, f"Glue job failed ({state})")
        time.sleep(15)
    raise Blocked("Glue job poll timed out. Inspect the original run before retrying.")


def crawls(name):
    rows = aws("glue", "list-crawls", "--crawler-name", name, "--no-paginate").get("Crawls", [])
    return {r["CrawlId"]: r for r in rows}


def crawl(name, attempts=100):
    require(aws("glue", "get-crawler", "--name", name)["Crawler"]["State"] == "READY",
            "Crawler no longer ready")
    before = crawls(name)
    start = int(time.time())
    aws("glue", "start-crawler", "--name", name)
    current = None
    for _ in range(attempts):
        rows = crawls(name)
        fresh = []
        for uid in rows.keys() - before.keys():
            stamp = datetime.fromisoformat(rows[uid]["StartTime"].replace("Z", "+00:00"))
            require(stamp.tzinfo is not None, "Unzoned crawl timestamp")
            if stamp.timestamp() >= start:
                fresh.append(uid)
        require(len(fresh) <= 1, "Concurrent crawls are ambiguous")
        if fresh:
            uid = fresh[0]
            require(uid and (current is None or current == uid), "Unexpected crawl ID")
            current = uid
            state = rows[uid]["State"]
            if state == "COMPLETED":
                require(re.fullmatch("[A-Za-z0-9_-]+", uid), "Invalid crawl ID")
                return uid
            require(state == "RUNNING", f"Crawler failed ({state})")
        time.sleep(15)
    raise Blocked("No fresh successful crawl before timeout")


def execute(targets, day):
    scripts = assets()
    ready = [(d, inputs(d, day, scripts)) for d in targets]
    # Preflight all targets first. Bound parallel work to two independent domains.
    from concurrent.futures import ThreadPoolExecutor
    def run_one(item):
        domain, (job, crawler, args) = item
        result = aws("glue", "start-job-run", "--job-name", job, "--arguments", json.dumps(args))
        run_id = result.get("JobRunId", "")
        require(re.fullmatch("jr_[A-Za-z0-9_-]+", run_id), "Missing or invalid Glue run ID")
        summary(f"{domain} | {day} | Glue run `{run_id}` started")
        wait_job(job, run_id, attempts=400)
        uid = crawl(crawler)
        summary(f"{domain} | {day} | Glue `{run_id}` succeeded | crawl `{uid}` completed")


    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(run_one, ready))


def main(mode):
    publish = mode == "publish"
    sha = context(scheduled=not publish)
    require(os.getenv("GITHUB_RUN_ATTEMPT") == "1", "Do not rerun a potentially started job")
    require(mode in {"publish", "preflight", "execute"}, "Invalid command")
    setting("AWS_REGION", "[a-z]{2}-[a-z]+-[0-9]+")
    setting("AWS_ACCOUNT_ID", "[0-9]{12}")
    setting("GLUE_SCRIPTS_BUCKET", "[a-z0-9][a-z0-9-]{1,61}[a-z0-9]")
    if publish:
        require(os.getenv("GLUE_PUBLISH_ENABLED") == "true" and
                os.getenv("CONFIRM") == "PUBLISH " + sha, "Publication gate closed")
        identity()
        summary("Verified release " + assets(upload=True))
        return
    require(os.getenv("ETL_ENABLED") == "true", "ETL gate closed")
    setting("ETL_DATA_BUCKET", "[a-z0-9][a-z0-9-]{1,61}[a-z0-9]")
    if os.getenv("GITHUB_EVENT_NAME") == "schedule":
        require(os.getenv("ETL_SCHEDULE_ENABLED") == "true", "Schedule disabled")
        domain = "ecommerce"
    else:
        domain = os.getenv("DOMAIN", "")
        require(os.getenv("CONFIRM") == "RUN " + sha, "Dispatch confirmation missing")
    day = os.getenv("DATA_DATE") or datetime.now(timezone.utc).date().isoformat()
    setting("ETL_TARGET", "dev|staging|prod")
    targets = selection(domain, day)
    if mode == "preflight":
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            print("day=" + day, file=output)
        return
    identity()
    execute(targets, day)


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except (Blocked, KeyError, ValueError, TypeError, OSError, AttributeError) as exc:
        print(str(exc) if isinstance(exc, Blocked) else f"Invalid configuration or service response ({type(exc).__name__})", file=sys.stderr)
        sys.exit(1)
