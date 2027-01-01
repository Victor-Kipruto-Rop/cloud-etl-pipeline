"""Synthetic local Spark acceptance. No credentials, downloads or external services."""
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "etl"))
os.environ["SPARK_LOCAL_IP"] = "127.0.0.1"
from pyspark.sql import SparkSession
from common.domain import run
import healthcare_transform as health
import finance_transform as finance
import sports_transform as sports
import climate_transform as climate

DAY = "2027-01-01"


class Domains(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spark = (SparkSession.builder.master("local[2]").appName("offline-etl")
                     .config("spark.ui.enabled", "false")
                     .config("spark.ui.showConsoleProgress", "false")
                     .config("spark.sql.shuffle.partitions", "2").getOrCreate())
        cls.spark.sparkContext.setLogLevel("ERROR")

    @classmethod
    def tearDownClass(cls):
        cls.spark.stop()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(self.spark.catalog.clearCache)
        self.spark.catalog.clearCache()
        self.root = Path(tmp.name)
        self.dest = self.root / "out"

    def process(self, module, n):
        names = run(self.spark, module.transform, str(self.root), str(self.dest), DAY)
        self.assertEqual(len(names), n)
        for name in names:
            self.assertTrue(list((self.dest / name).rglob("*.parquet")))
        return self.spark.read.parquet(str(self.dest / names[0]))

    def test_healthcare(self):
        heading = "age,sex,cp,trestbps,chol,fbs,restecg,thalach,exang,oldpeak,slope,ca,thal,target\n"
        row = "51,1,2,135,210,0,0,160,0,1.5,1,0,2,1\n"
        file = self.root / "heart.csv"
        file.write_text(heading + row * 2)
        facts = self.process(health, 4).collect()
        self.assertEqual(len(facts), 1)
        self.assertEqual((facts[0].observations, facts[0].age_group), (2, "40-59"))
        self.spark.catalog.clearCache()
        file.write_text(heading + row.replace("51,", "151,"))
        with self.assertRaises(ValueError):
            health.transform(self.spark, str(self.root), DAY)

    def test_finance(self):
        for folder in ("Stocks", "ETFs"):
            path = self.root / folder
            path.mkdir()
            file = path / "test.us.txt"
            file.write_text("Date,Open,High,Low,Close,Volume,OpenInt\n"
                            "2020-01-01,10,11,9,10,2,0\n2020-01-02,11,13,10,12,3,0\n")
        bars = self.process(finance, 4).collect()
        self.assertEqual(len(bars), 4)
        self.assertEqual(len(set(b.stock_id for b in bars)), 2)
        self.assertAlmostEqual(float(next(b.daily_return for b in bars if b.daily_return)), 0.2)
        self.spark.catalog.clearCache()
        file.write_text(file.read_text().replace(",13,", ",1,"))
        with self.assertRaises(ValueError):
            finance.transform(self.spark, str(self.root), DAY)

    def test_sports(self):
        with sqlite3.connect(self.root / "database.sqlite") as db:
            db.executescript("""
            CREATE TABLE Team(team_api_id,team_long_name,team_short_name);
            INSERT INTO Team VALUES(1,'Alphas','AL'),(2,'Betas','BE');
            CREATE TABLE League(id,country_id,name);
            INSERT INTO League VALUES(7,10,'Premier');
            CREATE TABLE Player(player_api_id,player_name);
            INSERT INTO Player VALUES(9,'Example');
            CREATE TABLE Match(id,league_id,season,date,home_team_api_id,away_team_api_id,home_team_goal,away_team_goal);
            INSERT INTO Match VALUES(3,7,'2019/2020','2020-01-02 00:00:00',1,2,3,1);
            """)
        match = self.process(sports, 5).first()
        self.assertEqual((match.result, match.season_year), ("home", 2019))
        with sqlite3.connect(self.root / "database.sqlite") as db:
            db.execute("UPDATE Match SET home_team_api_id=99")
        with self.assertRaisesRegex(ValueError, "reference"):
            sports.transform(self.spark, str(self.root), DAY)

    def test_climate(self):
        for suffix, extra, value in [("Temperatures","",""),("LandTemperaturesByCountry",",Country",",X"),
                                     ("LandTemperaturesByState",",Country,State",",X,Y"),
                                     ("LandTemperaturesByCity",",Country,City,Latitude,Longitude",",X,Y,2N,3W")]:
            key = ("Land" if not extra else "") + "AverageTemperature"
            file = self.root / f"Global{suffix}.csv"
            file.write_text(f"dt,{key},{key}Uncertainty{extra}\n2020-01-01,19.5,0.5{value}\n2020-02-01,,{value}\n")
        rows = self.process(climate, 4).collect()
        self.assertEqual({r.grain for r in rows}, {"global","country","city","state"})
        self.assertEqual(len(rows), 4)
        file.write_text("bad\nrow\n")
        with self.assertRaisesRegex(ValueError, "missing"):
            climate.transform(self.spark, str(self.root), DAY)


if __name__ == "__main__":
    unittest.main(verbosity=2)
