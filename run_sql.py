"""Run a .sql file against the PostgreSQL database in .env (DATABASE_URL).

Usage:  python run_sql.py sql/oversell_trigger.sql
Use it for any schema change (triggers, views, indexes) so the SQL is saved in
the repo and anyone in the group can re-apply it.
"""
import os
import sys

from dotenv import load_dotenv
import psycopg2

if len(sys.argv) != 2:
  raise SystemExit("Usage: python run_sql.py <path/to/file.sql>")

sql_path = sys.argv[1]
with open(sql_path, encoding="utf-8") as sql_file:
  sql_text = sql_file.read()

load_dotenv()
connection = psycopg2.connect(os.getenv("DATABASE_URL"))
try:
  with connection, connection.cursor() as cursor:   # one transaction: all or nothing
    cursor.execute(sql_text)
  print(f"Applied {sql_path}")
finally:
  connection.close()
