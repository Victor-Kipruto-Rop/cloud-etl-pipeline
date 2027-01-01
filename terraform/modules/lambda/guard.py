"""State machines accept a date only. Never forward caller-supplied paths."""
import os
import time
from datetime import date


def handler(event, context):
    import boto3
    domain = event["domain"]
    day = event["date"]
    if domain not in os.environ["DOMAINS"].split(",") or date.fromisoformat(day).isoformat() != day:
        raise ValueError("Invalid domain or date")
    bucket = os.environ["BUCKET"]
    key = f"processed/{domain}/{day}"
    crawler = os.environ["PREFIX"] + domain + "-crawler"
    glue = boto3.client("glue")
    if event["op"] == "prepare":
        if glue.get_crawler(Name=crawler)["Crawler"]["State"] != "READY":
            raise ValueError("Crawler busy")
        if boto3.client("s3").list_objects_v2(Bucket=bucket, Prefix=key + "/", MaxKeys=1)["KeyCount"]:
            raise ValueError("Date already populated")
        return {"domain": domain, "date": day, "args": {
            "--RAW_S3_PATH": f"s3://{bucket}/raw/{domain}/{day}",
            "--PROCESSED_S3_PATH": f"s3://{bucket}/{key}",
            "--INGESTION_DATE": day}}
    if event["op"] == "crawl":
        start = int(time.time())
        glue.start_crawler(Name=crawler)
        return {"domain": domain, "date": day, "start": start}
    if event["op"] != "poll" or time.time() - event["start"] > 1800:
        raise ValueError("Crawl deadline or operation error")
    recent = [c for c in glue.list_crawls(CrawlerName=crawler)["Crawls"]
              if c["StartTime"].timestamp() >= event["start"]]
    if len(recent) > 1 or (recent and recent[0]["State"] not in ("RUNNING", "COMPLETED")):
        raise ValueError("Ambiguous or unsuccessful crawl")
    return dict(event, done=bool(recent and recent[0]["State"] == "COMPLETED"))
