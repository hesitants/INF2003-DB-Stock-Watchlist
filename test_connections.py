import os
from dotenv import load_dotenv
import psycopg2
from pymongo import MongoClient

# Load variables from your .env file
load_dotenv()

print("🔍 Testing database connections...\n")

# 1. Test PostgreSQL (Neon) Connection
try:
  pg_conn = psycopg2.connect(os.getenv("DATABASE_URL"))
  pg_cur = pg_conn.cursor()
  pg_cur.execute("SELECT version();")
  db_version = pg_cur.fetchone()
  print(f"✅ PostgreSQL (Neon) Connected Successfully!")
  print(f"   Server version: {db_version[0]}")
  pg_cur.close()
  pg_conn.close()
except Exception as e:
  print(f"❌ PostgreSQL Connection Failed: {e}")

print("-" * 40)

# 2. Test MongoDB Atlas Connection
try:
  mongo_client = MongoClient(os.getenv("MONGO_URI"))
  # Ping the cluster to verify connection
  mongo_client.admin.command("ping")
  print("✅ MongoDB Atlas Connected Successfully!")
  mongo_client.close()
except Exception as e:
  print(f"❌ MongoDB Connection Failed: {e}")