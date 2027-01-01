"""Daily OHLCV bars. Source directories distinguish equities from ETFs."""
from pyspark.sql import functions as F, Window
from common.domain import checked, dates, main, read


def transform(spark, raw, day):
    cols = "Date Open High Low Close Volume"
    bars = read(spark, raw, "{Stocks,ETFs}/*.txt", cols)
    path = F.input_file_name()
    bars = bars.select(
        F.upper(F.regexp_extract(path, r"/([^/]+)\.[Tt][Xx][Tt]$", 1)).alias("symbol"),
        F.regexp_extract(path, r"/(Stocks|ETFs)/", 1).alias("instrument_type"),
        F.to_date("Date").alias("trade_date"),
        *(F.col(c).cast("decimal(22,8)").alias(c.lower()) for c in ["Open","High","Low","Close"]),
        F.col("Volume").cast("long").alias("volume"))
    bars = bars.withColumn("stock_id", F.concat_ws(":", "instrument_type", "symbol")).cache()
    invalid = F.expr("volume < 0 or low <= 0 or high < greatest(open,close) or low > least(open,close) "
                     "or open is null or high is null or low is null or close is null "
                     "or symbol='' or instrument_type=''")
    checked(bars, ["stock_id","trade_date"], invalid)
    window = Window.partitionBy("stock_id").orderBy("trade_date")
    facts = bars.withColumn("daily_return", F.col("close") / F.lag("close").over(window) - 1)
    facts = facts.withColumn("trade_year", F.year("trade_date")).withColumn("trade_month", F.month("trade_date"))
    return {
        "fact_stock_prices": (facts, ["trade_year", "trade_month"]),
        "dim_stocks": (bars.select("stock_id", "symbol", "instrument_type").distinct(), []),
        "dim_exchanges": (bars.selectExpr("stock_id", "'unknown' as exchange",
                                          "element_at(split(symbol, '[.]'), -1) AS market_suffix").distinct(), []),
        "dim_dates": (dates(bars, "trade_date"), []),
    }


if __name__ == "__main__":
    main("finance", transform)
