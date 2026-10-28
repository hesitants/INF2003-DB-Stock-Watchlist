from collections import defaultdict
import csv
import os
from dotenv import load_dotenv
import psycopg2
from psycopg2.extras import execute_values
from pymongo import MongoClient

# Load environment variables
load_dotenv()

# Connect to PostgreSQL (Neon) and MongoDB Atlas
pg_conn = psycopg2.connect(os.getenv("DATABASE_URL"))
pg_cur = pg_conn.cursor()

mongo_client = MongoClient(os.getenv("MONGO_URI"))
mongo_db = mongo_client["stock_watchlist_db"]
price_collection = mongo_db["price_history_collection"]

print("⏳ Loading S&P 500 companies into PostgreSQL...")
with open("sp500_companies.csv", "r", encoding="utf-8") as f:
  reader = csv.DictReader(f)
  company_data = [
      (
          row["Symbol"],
          row["Shortname"],
          row["Sector"],
          row["Industry"],
          row["Exchange"],
      )
      for row in reader
  ]

execute_values(
    pg_cur,
    """
    INSERT INTO securities (ticker, security_name, sector, industry, listing_exchange)
    VALUES %s
    ON CONFLICT (ticker) DO NOTHING;
""",
    company_data,
)
pg_conn.commit()
print("✅ Companies successfully loaded into PostgreSQL!")

print("⏳ Processing and loading daily stock prices into MongoDB...")
stock_data = defaultdict(list)
with open("sp500_stocks.csv", "r", encoding="utf-8") as f:
  reader = csv.DictReader(f)
  for row in reader:
    if not row["Close"]:
      continue
    raw_volume = row.get("Volume", "").replace(",", "").strip()
    volume_val = int(float(raw_volume)) if raw_volume else 0

    stock_data[row["Symbol"]].append({
        "date": row["Date"],
        "open": float(row["Open"]) if row["Open"] else None,
        "high": float(row["High"]) if row["High"] else None,
        "low": float(row["Low"]) if row["Low"] else None,
        "close": float(row["Close"]) if row["Close"] else None,
        "adj_close": float(row["Adj Close"]) if row["Adj Close"] else None,
        "volume": volume_val,
    })

documents = [
    {"ticker": ticker, "prices": prices} for ticker, prices in stock_data.items()
]

if documents:
  price_collection.delete_many({})
  price_collection.insert_many(documents)

print("✅ Daily stock prices successfully loaded into MongoDB Atlas!")

pg_cur.close()
pg_conn.close()
mongo_client.close()