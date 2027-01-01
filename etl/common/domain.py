"""Shared Glue and local Spark execution. Actions run before any output is written."""
import re
from datetime import date

from pyspark.sql import functions as F


def read(spark, root, name, fields):
    df = spark.read.option("header", True).option("mode", "FAILFAST").csv(f"{root}/{name}")
    missing = set(fields.split()) - set(df.columns)
    if missing:
        raise ValueError(f"{name} missing {sorted(missing)}")
    return df


def checked(df, keys, invalid=None, *, unique=True):
    if not df.take(1):
        raise ValueError("Empty dataset")
    bad = F.lit(False) if invalid is None else F.coalesce(invalid, F.lit(True))
    for key in keys:
        bad = bad | F.col(key).isNull() | (F.trim(F.col(key).cast("string")) == "")
    if df.filter(bad).take(1):
        raise ValueError(f"Invalid rows for {keys}")
    if unique and df.groupBy(*keys).count().where("count > 1").take(1):
        raise ValueError(f"Duplicate keys for {keys}")
    return df


def dates(df, field):
    return df.select(F.col(field).alias("date")).distinct().selectExpr(
        "date", "year(date) year", "month(date) month", "quarter(date) quarter",
        "dayofmonth(date) day")


def run(spark, transform, raw, destination, day):
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError("Expected an ISO calendar date")
    tables = transform(spark, raw.rstrip("/"), day)
    for name, (frame, partitions) in tables.items():
        writer = frame.withColumn("ingestion_date", F.lit(day).cast("date")).write.mode("errorifexists")
        if partitions:
            writer = writer.partitionBy(*partitions)
        writer.parquet(destination.rstrip("/") + "/" + name)
    return list(tables)


def main(domain, transform):
    import sys
    from common.utils import initialize_glue_job
    _, ctx, job, args = initialize_glue_job(
        domain, ["RAW_S3_PATH", "PROCESSED_S3_PATH", "INGESTION_DATE"])
    day = args["INGESTION_DATE"]
    raw, dest = (args[k].rstrip("/") for k in ("RAW_S3_PATH", "PROCESSED_S3_PATH"))
    if not re.fullmatch(f"s3://[a-z0-9.-]+/raw/{domain}/[0-9-]+", raw) or not raw.endswith("/" + day):
        raise ValueError("Unexpected raw path")
    if dest != raw.replace("/raw/", "/processed/", 1):
        raise ValueError("Unexpected destination")
    run(ctx.spark_session, transform, raw, dest, day)
    job.commit()
