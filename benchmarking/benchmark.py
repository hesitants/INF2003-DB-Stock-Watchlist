"""Benchmark MongoDB vs PostgreSQL on the same price data.

Run after load_pg_prices.py:  python benchmark.py
Takes about 5-10 minutes. Results are printed and saved to benchmarking/benchmark_results_<date_time>.csv.

Each test runs the same question on both databases:
  1. Full price history for one ticker
  2. One year of prices for one ticker (date range)
  3. 20-day moving average for one ticker
  4. Latest closing price for every ticker
Each is run with and without indexes, RUNS times, cycling through 5 tickers.
"""
import csv
import os
import statistics
import time

from dotenv import load_dotenv
import psycopg2
from pymongo import MongoClient

RUNS = 30            # timed runs per test
WARMUP = 3           # untimed runs first, so connection setup isn't counted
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
prices = mongo["stock_watchlist_db"]["price_history_collection"]


# ---------------- PostgreSQL queries ----------------
PG_SQL = {
    "1. Full history (1 ticker)": """
        SELECT p.price_date, p.open, p.high, p.low, p.close, p.adj_close, p.volume
        FROM prices p JOIN securities s ON s.security_id = p.security_id
        WHERE s.ticker = %s ORDER BY p.price_date;""",
    "2. 1-year range (1 ticker)": """
        SELECT p.price_date, p.close
        FROM prices p JOIN securities s ON s.security_id = p.security_id
        WHERE s.ticker = %s AND p.price_date BETWEEN %s AND %s ORDER BY p.price_date;""",
    "3. 20-day moving average": """
        SELECT p.price_date, p.close,
               AVG(p.close) OVER (ORDER BY p.price_date ROWS BETWEEN 19 PRECEDING AND CURRENT ROW)
        FROM prices p JOIN securities s ON s.security_id = p.security_id
        WHERE s.ticker = %s ORDER BY p.price_date;""",
    "4. Latest close (all tickers)": """
        SELECT DISTINCT ON (security_id) security_id, price_date, close
        FROM prices ORDER BY security_id, price_date DESC;""",
}


def pg_run(test, ticker):
  sql = PG_SQL[test]
  if test.startswith("4"):
    cur.execute(sql)
  elif test.startswith("2"):
    cur.execute(sql, (ticker, START, END))
  else:
    cur.execute(sql, (ticker,))
  return len(cur.fetchall())


def pg_set_index(enabled):
  """Turn index use on/off for this session only. Nothing is dropped."""
  flag = "on" if enabled else "off"
  for setting in ("enable_indexscan", "enable_bitmapscan", "enable_indexonlyscan"):
    cur.execute(f"SET {setting} = {flag};")


# ---------------- MongoDB queries ----------------
def mongo_run(test, ticker, use_index):
  hint = "ticker_unique" if use_index else {"$natural": 1}   # $natural = force full scan
  if test.startswith("1"):
    doc = prices.find({"ticker": ticker}, {"_id": 0, "prices": 1}).hint(hint).limit(1).next()
    return len(doc["prices"])
  if test.startswith("2"):
    pipeline = [
        {"$match": {"ticker": ticker}},
        {"$unwind": "$prices"},
        {"$match": {"prices.date": {"$gte": START, "$lte": END}}},
        {"$replaceRoot": {"newRoot": "$prices"}},
        {"$project": {"_id": 0, "date": 1, "close": 1}},
    ]
  elif test.startswith("3"):
    pipeline = [
        {"$match": {"ticker": ticker}},
        {"$unwind": "$prices"},
        {"$replaceRoot": {"newRoot": "$prices"}},
        {"$setWindowFields": {
            "sortBy": {"date": 1},
            "output": {"ma20": {"$avg": "$close", "window": {"documents": [-19, 0]}}},
        }},
        {"$project": {"_id": 0, "date": 1, "close": 1, "ma20": 1}},
    ]
  else:
    pipeline = [{"$project": {"_id": 0, "ticker": 1, "latest": {"$last": "$prices"}}}]
    return len(list(prices.aggregate(pipeline)))   # reads every document either way
  return len(list(prices.aggregate(pipeline, hint=hint)))


# ---------------- timing ----------------
def measure(fn):
  for i in range(WARMUP):
    fn(TICKERS[i % len(TICKERS)])
  times, rows = [], 0
  for i in range(RUNS):
    t0 = time.perf_counter()
    rows = fn(TICKERS[i % len(TICKERS)])
    times.append((time.perf_counter() - t0) * 1000)
  times.sort()
  mean = statistics.mean(times)
  return {
      "median_ms": round(statistics.median(times), 1),
      "mean_ms": round(mean, 1),
      "p95_ms": round(times[int(len(times) * 0.95) - 1], 1),
      "queries_per_sec": round(1000 / mean, 1),
      "rows_returned": rows,
  }


# Network baseline: a query that does no work, so you can see how much is just internet delay
print("⏳ Measuring network round-trip (baseline)...")
baseline = {
    "PostgreSQL": measure(lambda t: cur.execute("SELECT 1;") or 1),
    "MongoDB": measure(lambda t: mongo.admin.command("ping") and 1),
}
for db, r in baseline.items():
  print(f"   {db:<10} empty query: {r['median_ms']} ms median")

results = []
for test in PG_SQL:
  for indexed in (False, True):
    label = "with index" if indexed else "no index"
    print(f"⏳ {test} - {label}")

    pg_set_index(indexed)
    r = measure(lambda t: pg_run(test, t))
    results.append({"test": test, "database": "PostgreSQL", "index": label, **r})

    if test.startswith("4") and not indexed:
      results.append({"test": test, "database": "MongoDB", "index": label,
                      "median_ms": "", "mean_ms": "", "p95_ms": "", "queries_per_sec": "",
                      "rows_returned": "n/a - reads all documents, index not used"})
    else:
      r = measure(lambda t: mongo_run(test, t, indexed))
      results.append({"test": test, "database": "MongoDB", "index": label, **r})

pg_set_index(True)

# ---------------- output ----------------
print(f"\nResults ({RUNS} runs each, tickers cycled: {', '.join(TICKERS)})")
print(f"{'Test':<32}{'Database':<12}{'Index':<12}{'Median ms':>10}{'p95 ms':>9}{'Q/s':>10}{'Rows':>7}")
print("-" * 95)
for r in results:
  print(f"{r['test']:<32}{r['database']:<12}{r['index']:<12}{str(r['median_ms']):>10}"
        f"{str(r['p95_ms']):>9}{str(r['queries_per_sec']):>10}  {r['rows_returned']}")
print("-" * 95)
print(f"Network baseline (empty query): PostgreSQL {baseline['PostgreSQL']['median_ms']} ms, "
      f"MongoDB {baseline['MongoDB']['median_ms']} ms")
print("Rows: test 1 & 3 = days of history for the last ticker run; both databases should match.")

out_path = os.path.join(OUT_DIR, f"benchmark_results_{RUN_ID}.csv")
with open(out_path, "w", newline="") as f:
  writer = csv.DictWriter(f, fieldnames=list(results[0].keys()))
  writer.writeheader()
  writer.writerows(results)
  for db, r in baseline.items():
    writer.writerow({"test": "0. Network baseline (empty query)", "database": db, "index": "-", **r})
print(f"\n✅ Saved {out_path}")

cur.close()
pg.close()
mongo.close()