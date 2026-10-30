"""Load company profiles into MongoDB and create all MongoDB indexes.

Run once:  python load_profiles.py
Safe to re-run (it replaces the company_profiles collection).
Does NOT touch the price data, so it only takes a few seconds.
"""
import csv
import os

from dotenv import load_dotenv
from pymongo import ASCENDING, TEXT, MongoClient

load_dotenv()
client = MongoClient(os.getenv("MONGO_URI"))
db = client["stock_watchlist_db"]
profiles = db["company_profiles"]
prices = db["price_history_collection"]


def num(value, cast=float):
  """Turn a CSV string into a number, or None if it's blank."""
  value = (value or "").strip()
  return cast(float(value)) if value else None


print("⏳ Loading company profiles into MongoDB...")
docs = []
with open("sp500_companies.csv", "r", encoding="utf-8") as f:
  for row in csv.DictReader(f):
    doc = {
        "ticker": row["Symbol"],
        "name": row["Shortname"],
        "long_name": row["Longname"],
        "sector": row["Sector"],
        "industry": row["Industry"],
        "exchange": row["Exchange"],
        "location": {"city": row["City"], "state": row["State"], "country": row["Country"]},
        "financials": {
            "current_price": num(row["Currentprice"]),
            "market_cap": num(row["Marketcap"], int),
            "ebitda": num(row["Ebitda"], int),
            "revenue_growth": num(row["Revenuegrowth"]),
        },
        "employees": num(row["Fulltimeemployees"], int),
        "index_weight": num(row["Weight"]),
        "summary": row["Longbusinesssummary"],
    }
    # Flexible schema: drop fields that are empty for this company
    # instead of storing nulls (e.g. some companies have no EBITDA).
    doc["financials"] = {k: v for k, v in doc["financials"].items() if v is not None}
    doc = {k: v for k, v in doc.items() if v not in (None, "")}
    docs.append(doc)

profiles.drop()
profiles.insert_many(docs)
print(f"✅ Loaded {profiles.count_documents({})} company profiles")

print("⏳ Creating indexes...")
# 1. Unique ticker index on both collections (fast lookups + no duplicates)
profiles.create_index([("ticker", ASCENDING)], unique=True, name="ticker_unique")
prices.create_index([("ticker", ASCENDING)], unique=True, name="ticker_unique")

# 2. Full-text index on company name + business description.
#    Weights: a match in the name counts 10x more than one in the summary.
profiles.create_index(
    [("name", TEXT), ("long_name", TEXT), ("industry", TEXT), ("summary", TEXT)],
    weights={"name": 10, "long_name": 10, "industry": 5, "summary": 1},
    name="company_text_search",
)

# 3. Sector index for the sector stats aggregation
profiles.create_index([("sector", ASCENDING)], name="sector_idx")

print("✅ Indexes created:")
for coll in (profiles, prices):
  print(f"   {coll.name}: {list(coll.index_information().keys())}")

client.close()
