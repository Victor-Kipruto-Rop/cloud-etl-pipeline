"""UCI heart observations. No clinical date or persistent patient identifier is inferred."""
from pyspark.sql import functions as F
from common.domain import checked, main, read


def transform(spark, raw, day):
    cols = "age sex cp trestbps chol fbs restecg thalach exang oldpeak slope ca thal target"
    source = read(spark, raw, "heart.csv", cols)
    source = source.select(*(F.col(c).cast("double" if c == "oldpeak" else "int").alias(c)
                             for c in cols.split()))
    source = source.withColumn("age_group", F.expr(
        "case when age < 40 then 'under40' when age < 60 then '40-59' else '60plus' end"))
    source = source.withColumn("observation_id", F.sha2(F.to_json(F.struct(*cols.split())), 256))
    # Preserve multiplicity without pretending identical observations are distinct people.
    source = source.groupBy(*source.columns).count().withColumnRenamed("count", "observations").cache()
    invalid = F.expr("age not between 1 and 120 or sex not in (0,1) or target not in (0,1) "
                     "or trestbps <= 0 or chol < 0 or thalach <= 0 or isnan(oldpeak) or abs(oldpeak)>100")
    checked(source, cols.split(), invalid, unique=False)
    facts = source.drop("age", "sex").withColumn("snapshot_year", F.lit(int(day[:4])))
    return {
        "fact_diagnoses": (facts, ["snapshot_year", "age_group"]),
        "dim_patients": (source.select("observation_id", "age", "sex", "age_group"), []),
        "dim_medical_tests": (source.select("observation_id", "trestbps", "chol", "fbs",
                                             "restecg", "thalach", "exang", "oldpeak"), []),
        "dim_dates": (spark.sql(f"SELECT DATE '{day}' AS snapshot_date"), []),
    }


if __name__ == "__main__":
    main("healthcare", transform)
