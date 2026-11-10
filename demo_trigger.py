"""Show the oversell trigger working, for the report and video.

Usage:  python demo_trigger.py
Creates a temporary test user and trades inside ONE database transaction,
tries some illegal changes, then ROLLS BACK - nothing is left in the database.
"""
import os

from dotenv import load_dotenv
import psycopg2
from psycopg2 import errors

load_dotenv()
connection = psycopg2.connect(os.getenv("DATABASE_URL"))
cursor = connection.cursor()


def attempt(description, sql, params):
  """Run one statement; report whether the trigger allowed or blocked it."""
  cursor.execute("SAVEPOINT before_attempt")
  try:
    cursor.execute(sql, params)
    print(f"   ALLOWED  {description}")
  except errors.CheckViolation as error:
    cursor.execute("ROLLBACK TO SAVEPOINT before_attempt")
    print(f"   BLOCKED  {description}")
    print(f"              trigger said: {error.diag.message_primary}")


try:
  cursor.execute("""SELECT trigger_name, action_timing, string_agg(event_manipulation, ', ')
                    FROM information_schema.triggers
                    WHERE event_object_table = 'transactions'
                    GROUP BY trigger_name, action_timing""")
  triggers = cursor.fetchall()
  if not triggers:
    raise SystemExit("❌ No trigger on transactions - run: python run_sql.py sql/oversell_trigger.sql")
  for name, timing, events in triggers:
    print(f"Trigger installed: {name} ({timing} {events})\n")

  cursor.execute("SELECT security_id FROM securities WHERE ticker = 'MSFT'")
  msft_id = cursor.fetchone()[0]
  cursor.execute("""INSERT INTO users (username, email, password_hash, created_at)
                    VALUES ('trigger_demo_user', 'trigger_demo@example.com', 'x', NOW())
                    RETURNING user_id""")
  demo_user_id = cursor.fetchone()[0]

  insert_trade = """INSERT INTO transactions
                        (user_id, security_id, action, shares, transaction_date, price)
                    VALUES (%s, %s, %s, %s, %s, 400) RETURNING transaction_id"""

  print("Scenario: test user trades MSFT")
  cursor.execute(insert_trade, (demo_user_id, msft_id, "BUY", 10, "2024-01-10"))
  first_buy_id = cursor.fetchone()[0]
  print("   ALLOWED  BUY 10 on 2024-01-10            (holding: 10)")

  attempt("SELL 15 on 2024-03-01           (would be -5)",
          insert_trade, (demo_user_id, msft_id, "SELL", 15, "2024-03-01"))
  attempt("SELL 6 on 2024-03-01            (holding: 4)",
          insert_trade, (demo_user_id, msft_id, "SELL", 6, "2024-03-01"))
  attempt("Back-dated SELL 5 on 2023-12-01 (before the BUY)",
          insert_trade, (demo_user_id, msft_id, "SELL", 5, "2023-12-01"))
  attempt("Edit the BUY down to 3 shares   (the SELL 6 would go short)",
          "UPDATE transactions SET shares = 3 WHERE transaction_id = %s", (first_buy_id,))
  attempt("Delete the BUY                  (the SELL 6 would have nothing)",
          "DELETE FROM transactions WHERE transaction_id = %s", (first_buy_id,))
finally:
  connection.rollback()   # remove the test user and all demo trades
  cursor.close()
  connection.close()
  print("\nRolled back - the demo left nothing in the database.")
