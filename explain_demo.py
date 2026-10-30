"""Show what MongoDB's indexes do, using explain(). Output goes in the report.

Run after load_profiles.py:  python explain_demo.py
"""
import os

from dotenv import load_dotenv
from pymongo import MongoClient

load_dotenv()
client = MongoClient(os.getenv("MONGO_URI"))
db = client["stock_watchlist_db"]


def stages(plan):
  """List the stage names in a query plan, e.g. ['FETCH', 'IXSCAN']."""
  found = []
  if isinstance(plan, dict):
    if "stage" in plan:
      found.append(plan["stage"])
    for v in plan.values():
      found += stages(v)
  elif isinstance(plan, list):
    for v in plan:
      found += stages(v)
  return found


def report(title, explain):
  stats = explain["executionStats"]
  plan = explain["queryPlanner"]["winningPlan"]
  print(f"\n{title}")
  print(f"   plan stages      : {' -> '.join(stages(plan))}")
  print(f"   docs examined    : {stats['totalDocsExamined']}")
  print(f"   keys examined    : {stats['totalKeysExamined']}")
  print(f"   docs returned    : {stats['nReturned']}")
  print(f"   execution time   : {stats['executionTimeMillis']} ms")


prices = db["price_history_collection"]
profiles = db["company_profiles"]
total = prices.count_documents({})
print(f"price_history_collection has {total} documents")

# 1. Price lookup by ticker: forced full scan vs ticker index
query = {"ticker": "MSFT"}
report("1a. BEFORE - find MSFT with NO index (forced collection scan)",
       prices.find(query, {"prices": 0}).hint([("$natural", 1)]).explain())
report("1b. AFTER  - find MSFT using the unique ticker index",
       prices.find(query, {"prices": 0}).hint("ticker_unique").explain())

# 2. Text search on company descriptions
report("2.  Text search 'electric vehicles' on company_profiles (text index)",
       profiles.find({"$text": {"$search": "electric vehicles"}}).explain())

# 3. Sector filter with vs without index
report("3a. BEFORE - companies in Technology with NO index",
       profiles.find({"sector": "Technology"}).hint([("$natural", 1)]).explain())
report("3b. AFTER  - companies in Technology using sector index",
       profiles.find({"sector": "Technology"}).hint("sector_idx").explain())

client.close()
