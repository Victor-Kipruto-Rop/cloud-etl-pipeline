"""Read European soccer SQLite snapshots via fixed, read-only projections."""
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from pyspark.sql import functions as F
from common.domain import checked, dates, main

TABLES = {
    "matches": ("Match", "id match_id,league_id,season,date match_date,home_team_api_id home_team,"
                "away_team_api_id away_team,home_team_goal home_goals,away_team_goal away_goals"),
    "teams": ("Team", "team_api_id team_id,team_long_name team_name,team_short_name short_name"),
    "leagues": ("League", "id league_id,country_id,name league_name"),
    "players": ("Player", "player_api_id player_id,player_name"),
}


def extract(spark, raw):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(raw) / "database.sqlite"
        if raw.startswith("s3://"):
            import boto3
            obj = urlsplit(raw)
            path = Path(tmp) / "database.sqlite"
            boto3.client("s3").download_file(obj.netloc, obj.path.lstrip("/") + "/database.sqlite", str(path))
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            result = {}
            for key, (table, fields) in TABLES.items():
                if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                    raise ValueError(f"Missing table {table}")
                cursor = db.execute(f'SELECT {fields} FROM "{table}"')
                rows = cursor.fetchmany(500001)
                if not rows or len(rows) > 500000:
                    raise ValueError(f"Invalid snapshot size for {table}")
                result[key] = spark.createDataFrame(rows, [c[0] for c in cursor.description])
            return result


def transform(spark, raw, day):
    frames = extract(spark, raw)
    teams = checked(frames["teams"].cache(), ["team_id"])
    leagues = checked(frames["leagues"].cache(), ["league_id"])
    players = checked(frames["players"], ["player_id"])
    matches = frames["matches"].withColumn("match_date", F.to_date("match_date"))
    matches = matches.withColumn("season_year", F.substring("season", 1, 4).cast("int")).cache()
    checked(matches, ["match_id"], F.expr(
        "match_date is null or season_year is null or home_goals<0 or away_goals<0 or home_team=away_team"))
    for key, dim, ref in [("home_team",teams,"team_id"),("away_team",teams,"team_id"),
                          ("league_id",leagues,"league_id")]:
        if matches.join(dim, matches[key] == dim[ref], "left_anti").take(1):
            raise ValueError(f"Invalid match reference {key}")
    matches = matches.withColumn("result", F.expr(
        "case when home_goals>away_goals then 'home' when home_goals<away_goals then 'away' else 'draw' end"))
    return {
        "fact_matches": (matches, ["season_year","league_id"]),
        "dim_teams": (teams, []), "dim_leagues": (leagues, []), "dim_players": (players, []),
        "dim_dates": (dates(matches, "match_date"), []),
    }


if __name__ == "__main__":
    main("sports", transform)
