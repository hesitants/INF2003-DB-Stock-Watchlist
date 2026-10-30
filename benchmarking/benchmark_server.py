"""Server-side benchmark: time spent INSIDE each database, with network removed.

benchmark.py measures what the user experiences (database + internet).
This script asks each database how long it spent working on the query itself:
  - PostgreSQL: EXPLAIN ANALYZE  -> "Execution Time"
  - MongoDB:    explain("executionStats") -> executionTimeMillis
So the ~185 ms extra network distance to Atlas no longer affects the comparison.

Run after load_pg_prices.py:  python benchmark_server.py
Results are printed and saved in the benchmarking/ folder.
"""
import csv
import os
import re
import statistics
import time

from dotenv import load_dotenv
import psycopg2
from pymongo import MongoClient

RUNS = 10
TICKERS = ["MSFT", "NVDA", "AMZN", "TSLA", "META"]
START, END = "2023-12-20", "2024-12-20"
OUT_DIR = "benchmarking"                          # every run is saved here
RUN_ID = time.strftime("%Y-%m-%d_%H%M%S")         # so runs never overwrite each other
os.makedirs(OUT_DIR, exist_ok=True)

load_dotenv()
pg = psycopg2.connect(os.getenv("DATABASE_URL"))
pg.autocommit = True
cur = pg.cursor()
mongo = MongoClient(os.getenv("MONGO_URI"))
db = mongo["stock_watchlist_db"]
COLL = "price_history_collection"

PG_SQL = {
    "1. Full history (1 ticker)": """
        SELECT p.price_date, p.open, p.high, p.low, p.close, p.adj_close, p.volume
        FROM prices p JOIN securities s ON s.security_id = p.security_id
        WHERE s.ticker = %s ORDER BY p.price_date""",
    "2. 1-year range (1 ticker)": """
        SELECT p.price_date, p.close
        FROM prices p JOIN securities s ON s.security_id = p.security_id
        WHERE s.ticker = %s AND p.price_date BETWEEN %s AND %s ORDER BY p.price_date""",
    "3. 20-day moving average": """
        SELECT p.price_date, p.close,
               AVG(p.close) OVER (ORDER BY p.price_date ROWS BETWEEN 19 PRECEDING AND CURRENT ROW)
        FROM prices p JOIN securities s ON s.security_id = p.security_id
        WHERE s.ticker = %s ORDER BY p.price_date""",
    "4. Latest close (all tickers)": """
        SELECT DISTINCT ON (security_id) security_id, price_date, close
        FROM prices ORDER BY security_id, price_date DESC""",
}


def pg_set_index(enabled):
  flag = "on" if enabled else "off"
  for setting in ("enable_indexscan", "enable_bitmapscan", "enable_indexonlyscan"):
    cur.execute(f"SET {setting} = {flag};")


def pg_server_ms(test, ticker):
  """Run EXPLAIN ANALYZE and return the database's own execution time in ms."""
  sql = "EXPLAIN (ANALYZE) " + PG_SQL[test]
  if test.startswith("4"):
    cur.execute(sql)
  elif test.startswith("2"):
    cur.execute(sql, (ticker, START, END))
  else:
    cur.execute(sql, (ticker,))
  plan = "\n".join(r[0] for r in cur.fetchall())
  return float(re.search(r"Execution Time: ([\d.]+) ms", plan).group(1)), plan


def mongo_pipeline(test, ticker):
  if test.startswith("2"):
    return [
        {"$match": {"ticker": ticker}},
        {"$unwind": "$prices"},
        {"$match": {"prices.date": {"$gte": START, "$lte": END}}},
        {"$replaceRoot": {"newRoot": "$prices"}},
        {"$project": {"_id": 0, "date": 1, "close": 1}},
    ]
  if test.startswith("3"):
    return [
        {"$match": {"ticker": ticker}},
        {"$unwind": "$prices"},
        {"$replaceRoot": {"newRoot": "$prices"}},
        {"$setWindowFields": {
            "sortBy": {"date": 1},
            "output": {"ma20": {"$avg": "$close", "window": {"documents": [-19, 0]}}},
        }},
        {"$project": {"_id": 0, "date": 1, "close": 1, "ma20": 1}},
    ]
  return [{"$project": {"_id": 0, "ticker": 1, "latest": {"$last": "$prices"}}}]


def max_time(obj):
  """Largest executionTimeMillis(/Estimate) anywhere in an explain result.
  For pipelines the last stage's estimate includes all the stages before it."""
  best = 0
  if isinstance(obj, dict):
    for k, v in obj.items():
      if k in ("executionTimeMillis", "executionTimeMillisEstimate") and isinstance(v, (int, float)):
        best = max(best, v)
      else:
        best = max(best, max_time(v))
  elif isinstance(obj, list):
    for v in obj:
      best = max(best, max_time(v))
  return best


def mongo_server_ms(test, ticker, use_index):
  hint = "ticker_unique" if use_index else {"$natural": 1}
  if test.startswith("1"):
    cmd = {"find": COLL, "filter": {"ticker": ticker}, "projection": {"_id": 0, "prices": 1},
           "hint": hint}
  else:
    cmd = {"aggregate": COLL, "pipeline": mongo_pipeline(test, ticker), "cursor": {}}
    if not test.startswith("4"):
      cmd["hint"] = hint
  result = db.command("explain", cmd, verbosity="executionStats")
  return float(max_time(result)), result


def run(fn):
  times = []
  for i in range(RUNS):
    ms, _ = fn(TICKERS[i % len(TICKERS)])
    times.append(ms)
  return round(statistics.median(times), 2), round(min(times), 2), round(max(times), 2)


results = []
for test in PG_SQL:
  for indexed in (False, True):
    label = "with index" if indexed else "no index"
    print(f"⏳ {test} - {label}")
    pg_set_index(indexed)
    med, lo, hi = run(lambda t: pg_server_ms(test, t))
    results.append({"test": test, "database": "PostgreSQL", "index": label,
                    "server_median_ms": med, "server_min_ms": lo, "server_max_ms": hi})
    if test.startswith("4") and not indexed:
      continue   # MongoDB reads every document for this one; an index can't help
    med, lo, hi = run(lambda t: mongo_server_ms(test, t, indexed))
    results.append({"test": test, "database": "MongoDB", "index": label,
                    "server_median_ms": med, "server_min_ms": lo, "server_max_ms": hi})
pg_set_index(True)

print(f"\nServer-side execution time ({RUNS} runs each, network excluded)")
print(f"{'Test':<32}{'Database':<12}{'Index':<12}{'Median ms':>10}{'Min':>9}{'Max':>9}")
print("-" * 84)
for r in results:
  print(f"{r['test']:<32}{r['database']:<12}{r['index']:<12}{r['server_median_ms']:>10}"
        f"{r['server_min_ms']:>9}{r['server_max_ms']:>9}")
print("-" * 84)
print("Note: MongoDB reports whole milliseconds, so very fast queries show as 0 or 1 ms.")

out_path = os.path.join(OUT_DIR, f"benchmark_server_results_{RUN_ID}.csv")
with open(out_path, "w", newline="") as f:
  writer = csv.DictWriter(f, fieldnames=list(results[0].keys()))
  writer.writeheader()
  writer.writerows(results)
print(f"\n✅ Saved {out_path}")

# Save one example plan from each database for the report
pg_set_index(True)
_, plan = pg_server_ms("2. 1-year range (1 ticker)", "MSFT")
plan_path = os.path.join(OUT_DIR, f"example_plan_postgres_{RUN_ID}.txt")
with open(plan_path, "w") as f:
  f.write(plan)
print(f"✅ Saved {plan_path} (EXPLAIN ANALYZE for the 1-year range query)")

cur.close()
pg.close()
mongo.close()