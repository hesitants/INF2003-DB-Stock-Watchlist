import os
from dotenv import load_dotenv
from flask import Flask, jsonify, render_template
from flask_cors import CORS
import psycopg2
from psycopg2.extras import RealDictCursor
from pymongo import MongoClient

# Load environment variables from .env file
load_dotenv()

app = Flask(__name__)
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
def home():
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
    return jsonify({"error": str()}), 500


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

if __name__ == "__main__":
  app.run(debug=True, port=5000)