"""Load daily prices from sp500_stocks.csv into the PostgreSQL `prices` table.

This is the PostgreSQL copy of the price data used to benchmark against MongoDB.
Run once from the project folder:  python load_pg_prices.py
Safe to re-run: it empties the prices table first.
"""
import csv
import io
import os
import time

from dotenv import load_dotenv
import psycopg2

load_dotenv()
conn = psycopg2.connect(os.getenv("DATABASE_URL"))
cur = conn.cursor()

# 1. Check the prices table has the columns from our ERD
cur.execute("""
    SELECT column_name FROM information_schema.columns
    WHERE table_name = 'prices' ORDER BY ordinal_position;
""")
columns = [r[0] for r in cur.fetchall()]
expected = ["security_id", "price_date", "open", "high", "low", "close", "adj_close", "volume"]
print(f"prices table columns: {columns}")
missing = [c for c in expected if c not in columns]
if missing:
  raise SystemExit(f"❌ prices table is missing columns {missing} - check the schema with De Qian.")

# 2. Map ticker -> security_id from the securities table
cur.execute("SELECT ticker, security_id FROM securities;")
ticker_to_id = dict(cur.fetchall())
print(f"Found {len(ticker_to_id)} securities in PostgreSQL")


def val(x):
  """Blank CSV cell -> \\N, which COPY reads as NULL."""
  x = (x or "").strip()
  return x if x else r"\N"


# 3. Build the rows (same cleaning as etl.py: skip rows with no Close price)
print("⏳ Reading sp500_stocks.csv...")
buffer = io.StringIO()
rows = skipped_unknown = 0
with open("sp500_stocks.csv", "r", encoding="utf-8") as f:
  for row in csv.DictReader(f):
    if not row["Close"]:
      continue
    security_id = ticker_to_id.get(row["Symbol"])
    if security_id is None:
      skipped_unknown += 1
      continue
    volume = row["Volume"].replace(",", "").strip()
    volume = str(int(float(volume))) if volume else r"\N"
    buffer.write("\t".join([
        str(security_id), row["Date"],
        val(row["Open"]), val(row["High"]), val(row["Low"]),
        val(row["Close"]), val(row["Adj Close"]), volume,
    ]) + "\n")
    rows += 1
print(f"   {rows:,} rows ready ({skipped_unknown} skipped: ticker not in securities)")

# 4. Empty the table and bulk-load with COPY (much faster than INSERTs over the internet)
print("⏳ Uploading to PostgreSQL (this can take a few minutes)...")
start = time.time()
cur.execute("TRUNCATE prices;")
buffer.seek(0)
cur.copy_expert(
    "COPY prices (security_id, price_date, open, high, low, close, adj_close, volume) FROM STDIN",
    buffer,
)
conn.commit()
print(f"✅ Loaded {rows:,} rows in {time.time() - start:.0f} s")

# 5. Report what's in the table and which indexes exist (matters for the benchmark)
cur.execute("SELECT COUNT(*), COUNT(DISTINCT security_id), MIN(price_date), MAX(price_date) FROM prices;")
count, tickers, first, last = cur.fetchone()
print(f"   prices table: {count:,} rows, {tickers} tickers, {first} to {last}")

cur.execute("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'prices';")
indexes = cur.fetchall()
print("   indexes on prices:" if indexes else "   indexes on prices: none")
for name, definition in indexes:
  print(f"     {name}: {definition}")

cur.close()
conn.close()
