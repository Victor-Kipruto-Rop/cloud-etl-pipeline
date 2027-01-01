"""Normalize Berkeley Earth land temperatures at four independent geographic grains."""
from pyspark.sql import functions as F
from common.domain import checked, dates, main, read


def transform(spark, raw, day):
    combined = None
    for grain, suffix, attrs in (
        ("global", "Temperatures", []), ("country", "LandTemperaturesByCountry", ["Country"]),
        ("state", "LandTemperaturesByState", ["Country","State"]),
        ("city", "LandTemperaturesByCity", ["Country","City","Latitude","Longitude"])):
        metric = "LandAverageTemperature" if grain == "global" else "AverageTemperature"
        error = metric + "Uncertainty"
        df = read(spark, raw, f"Global{suffix}.csv", " ".join(["dt",metric,error]+attrs))
        # Unmeasured months have no observed temperature. Never impute zero.
        df = df.filter(F.col(metric).isNotNull())
        if not df.take(1):
            raise ValueError(f"No observations at {grain} grain")
        df = df.select(F.lit(grain).alias("grain"), F.to_date("dt").alias("measurement_date"),
                       F.col(metric).cast("double").alias("temperature_c"),
                       F.col(error).cast("double").alias("uncertainty_c"),
                       *(F.trim(F.col(a)).alias(a.lower()) for a in attrs))
        combined = df if combined is None else combined.unionByName(df, allowMissingColumns=True)
    places = ["grain","country","state","city","latitude","longitude"]
    combined = combined.withColumn("location_id", F.sha2(F.to_json(F.struct(*places)),256)).cache()
    invalid = F.expr("temperature_c is null or isnan(temperature_c) or abs(temperature_c)>100 "
                     "or coalesce(uncertainty_c,0) not between 0 and 100 "
                     "or (grain!='global' and coalesce(country,'')='') "
                     "or (grain='state' and coalesce(state,'')='') "
                     "or (grain='city' and (coalesce(city,'')='' or latitude is null or longitude is null))")
    checked(combined, ["location_id","measurement_date"], invalid)
    fact = combined.select("location_id","grain","measurement_date","temperature_c","uncertainty_c",
                           F.year("measurement_date").alias("measurement_year"),
                           F.month("measurement_date").alias("measurement_month"))
    return {
        "fact_temperatures": (fact, ["measurement_year","measurement_month"]),
        "dim_locations": (combined.select("location_id",*places).distinct(), []),
        "dim_countries": (combined.select("country").dropna().distinct(), []),
        "dim_dates": (dates(combined, "measurement_date"), []),
    }


if __name__ == "__main__":
    main("climate", transform)
