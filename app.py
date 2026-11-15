import os
from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request
from flask_cors import CORS
load_dotenv()
from auth import auth_bp, login_required
from transaction import tx_bp
from watchlist import wl_bp
from notes import notes_bp
import psycopg2
from psycopg2.extras import RealDictCursor
from pymongo import MongoClient

# Load environment variables from .env file
load_dotenv()

app = Flask(__name__)
app.register_blueprint(auth_bp)
app.register_blueprint(tx_bp)
app.register_blueprint(wl_bp)
app.register_blueprint(notes_bp)
CORS(app)


# Helper function for PostgreSQL connection
def get_pg_connection():
  return psycopg2.connect(os.getenv("DATABASE_URL"), cursor_factory=RealDictCursor)


# Helper function for MongoDB connection
def get_mongo_collection():
  client = MongoClient(os.getenv("MONGO_URI"))
  return client["stock_watchlist_db"]["price_history_collection"]


# Render the frontend homepage
@app.route("/")
def index():
  return render_template("index.html")


# Route 1: Get all companies from PostgreSQL (Relational Database)
@app.route("/api/companies", methods=["GET"])
def get_companies():
  try:
    conn = get_pg_connection()
    cur = conn.cursor()
    cur.execute(
        "SELECT ticker, security_name, sector, industry, listing_exchange FROM"
        " securities ORDER BY ticker;"
    )
    companies = cur.fetchall()
    cur.close()
    conn.close()
    return jsonify(companies)
  except Exception as e:
    return jsonify({"error": str(e)}), 500


# Route 2: Get historical stock prices for a specific ticker from MongoDB (NoSQL Database)
@app.route("/api/stock/<ticker>", methods=["GET"])
def get_stock_prices(ticker):
  try:
    collection = get_mongo_collection()
    clean_ticker = ticker.strip().upper()

    # Query all price records matching this ticker, sorted by date
    cursor = collection.find(
        {"$or": [{"ticker": clean_ticker}, {"Symbol": clean_ticker}]},
        {"_id": 0},
    ).sort("date", 1)
    price_docs = list(cursor)

    if not price_docs:
      return jsonify({"error": "Stock ticker not found"}), 404

    # RETURN A FLAT ARRAY DIRECTLY under the "prices" key
    return jsonify({"ticker": clean_ticker, "prices": price_docs})
  except Exception as e:
    return jsonify({"error": str(e)}), 500
  
  # Route 3: Moving averages + 52-week stats via MongoDB aggregation pipeline
@app.route("/api/stock/<ticker>/indicators", methods=["GET"])
def get_indicators(ticker):
  try:
    collection = get_mongo_collection()
    clean_ticker = ticker.strip().upper()

    pipeline = [
        {"$match": {"ticker": clean_ticker}},             #1 doc per ticker
        {"$unwind": "$prices"},                           #1 row per day
        {"$replaceRoot": {"newRoot": "$prices"}},
        {"$match": {"close": {"$ne": None}}},             #drop empty rows
        {"$setWindowFields": {                            #rolling averages
            "sortBy": {"date": 1},
            "output": {
                "ma20": {"$avg": "$close", "window": {"documents": [-19, 0]}},
                "ma50": {"$avg": "$close", "window": {"documents": [-49, 0]}},
            },
        }},
        {"$sort": {"date": -1}},
        {"$facet": { 
            "series": [
                {"$limit": 252},
                {"$sort": {"date": 1}},
                {"$project": {"_id": 0, "date": 1, "close": 1,
                              "ma20": {"$round": ["$ma20", 2]},
                              "ma50": {"$round": ["$ma50", 2]}}},
            ],
            "stats_52w": [
                {"$limit": 252},
                {"$group": {"_id": None,
                            "high_52w": {"$max": "$high"},
                            "low_52w": {"$min": "$low"},
                            "avg_volume": {"$avg": "$volume"},
                            "latest_date": {"$first": "$date"},
                            "latest_close": {"$first": "$close"}}},
                {"$project": {"_id": 0}},
            ],
        }},
    ]

    result = list(collection.aggregate(pipeline))
    if not result or not result[0]["series"]:
      return jsonify({"error": "Stock ticker not found"}), 404

    return jsonify({
        "ticker": clean_ticker,
        "stats_52w": result[0]["stats_52w"][0],
        "series": result[0]["series"],
    })
  except Exception as e:
    return jsonify({"error": str(e)}), 500
  
  # Route 4: Latest closing price for every ticker in one query
@app.route("/api/prices/latest", methods=["GET"])
def get_latest_prices():
  try:
    pipeline = [{"$project": {"_id": 0, "ticker": 1, "latest": {"$last": "$prices"}}}]
    return jsonify(list(get_mongo_collection().aggregate(pipeline)))
  except Exception as e:
    return jsonify({"error": str(e)}), 500
  
def get_profiles_collection():
  client = MongoClient(os.getenv("MONGO_URI"))
  return client["stock_watchlist_db"]["company_profiles"]
 
 
# Route 5: Full-text search over company descriptions (MongoDB $text + $lookup)
# e.g. /api/companies/search?q=electric vehicles
@app.route("/api/companies/search", methods=["GET"])
def search_companies():
  try:
    q = request.args.get("q", "").strip()
    if not q:
      return jsonify({"error": "Missing ?q= search term"}), 400

    # Multi-word search: try the exact phrase first ("electric vehicles"),
    # and only fall back to matching any of the words if nothing is found.
    attempts = [("phrase", f'"{q}"'), ("words", q)] if " " in q else [("words", q)]

    for match_type, search_term in attempts:
      pipeline = [
          {"$match": {"$text": {"$search": search_term}}},     # uses the text index
          {"$addFields": {"score": {"$meta": "textScore"}}},   # relevance score
          {"$sort": {"score": -1}},
          {"$limit": 20},
          {"$lookup": {                                        # join to price collection
              "from": "price_history_collection",
              "localField": "ticker",
              "foreignField": "ticker",
              "pipeline": [{"$project": {"_id": 1}}],
              "as": "price_doc",
          }},
          {"$project": {
              "_id": 0, "ticker": 1, "name": 1, "sector": 1, "industry": 1,
              "market_cap": "$financials.market_cap",
              "score": {"$round": ["$score", 2]},
              "has_price_data": {"$gt": [{"$size": "$price_doc"}, 0]},
              "snippet": {"$substrCP": ["$summary", 0, 160]},
          }},
      ]
      results = list(get_profiles_collection().aggregate(pipeline))
      if results:
        break

    return jsonify({"query": q, "match": match_type, "count": len(results), "results": results})
  except Exception as e:
    return jsonify({"error": str(e)}), 500


# Route 6: Sector summary from company profiles (MongoDB $group aggregation)
@app.route("/api/sectors/stats", methods=["GET"])
def sector_stats():
  try:
    pipeline = [
        {"$sort": {"financials.market_cap": -1}},            # biggest first, so $first = largest
        {"$group": {
            "_id": "$sector",
            "companies": {"$sum": 1},
            "total_market_cap": {"$sum": "$financials.market_cap"},
            "avg_revenue_growth": {"$avg": "$financials.revenue_growth"},
            "total_index_weight": {"$sum": "$index_weight"},
            "largest_company": {"$first": "$ticker"},
        }},
        {"$sort": {"total_market_cap": -1}},
        {"$project": {
            "_id": 0, "sector": "$_id", "companies": 1, "largest_company": 1,
            "total_market_cap_bn": {"$round": [{"$divide": ["$total_market_cap", 1e9]}, 1]},
            "avg_revenue_growth_pct": {"$round": [{"$multiply": ["$avg_revenue_growth", 100]}, 1]},
            "index_weight_pct": {"$round": [{"$multiply": ["$total_index_weight", 100]}, 1]},
        }},
    ]
    return jsonify(list(get_profiles_collection().aggregate(pipeline)))
  except Exception as e:
    return jsonify({"error": str(e)}), 500

if __name__ == "__main__":
  app.run(debug=True, port=5000)