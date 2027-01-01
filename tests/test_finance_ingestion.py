from unittest.mock import Mock

import pytest

from ingest.kaggle_ingest import KaggleIngestor


def test_finance_preserves_source_groups(tmp_path):
    ingestor = KaggleIngestor.__new__(KaggleIngestor)
    ingestor.domain = "finance"
    ingestor.kaggle_dataset = "fixture/prices"
    ingestor.bucket_name = "fixture"
    ingestor.retry_attempts = 1
    ingestor.s3_client = Mock()
    paths = []
    for name in [
        "stocks/a.us.txt",
        "ETFs/a.us.TXT",
        "Stocks/b.txt",
        "stocks/example.csv",
        "README",
    ]:
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("" if name == "Stocks/b.txt" else "fixture")
        paths.append(str(path))
    prefix = "raw/finance/2027-01-01"
    assert ingestor.upload_to_s3(paths, prefix) == [
        f"s3://fixture/{prefix}/Stocks/a.us.txt",
        f"s3://fixture/{prefix}/ETFs/a.us.txt",
    ]
    assert ingestor.s3_client.upload_file.call_count == 2
    with pytest.raises(ValueError, match="No supported"):
        ingestor.upload_to_s3(paths[2:], prefix)


@pytest.mark.parametrize(
    "domain", ["finance", "sports", "healthcare", "climate", "ecommerce"]
)
def test_ingestion_uses_configured_target(domain, monkeypatch):
    from ingest.config import IngestConfig

    monkeypatch.setenv("ETL_DATA_BUCKET", "fixture-bucket")
    monkeypatch.setenv("AWS_REGION", "us-east-2")
    config = IngestConfig.from_domain(domain)
    assert config.aws_region == "us-east-2"
    assert (
        config.get_s3_path("2027-01-01")
        == f"s3://fixture-bucket/raw/{domain}/2027-01-01/"
    )
