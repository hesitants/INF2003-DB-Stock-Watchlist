"""Show holdings_view working, for the report and video.

Usage:  python demo_holdings_view.py
Creates a temporary test user with a few trades inside ONE database transaction,
prints what holdings_view calculates, then ROLLS BACK - nothing is left behind.
"""
import os

from dotenv import load_dotenv
import psycopg2

load_dotenv()
connection = psycopg2.connect(os.getenv("DATABASE_URL"))
cursor = connection.cursor()

try:
  cursor.execute("SELECT 1 FROM information_schema.views WHERE table_name = 'holdings_view'")
  if cursor.fetchone() is None:
    raise SystemExit("❌ holdings_view not found - run: python run_sql.py sql/holdings_view.sql")

  cursor.execute("""INSERT INTO users (username, email, password_hash, created_at)
                    VALUES ('view_demo_user', 'view_demo@example.com', 'x', NOW())
                    RETURNING user_id""")
  demo_user_id = cursor.fetchone()[0]

  demo_trades = [   # (ticker, action, shares, date, price)
      ("MSFT", "BUY", 10, "2024-01-10", 380.00),
      ("MSFT", "BUY", 10, "2024-06-03", 420.00),
      ("MSFT", "SELL", 5, "2024-09-02", 410.00),
      ("NVDA", "BUY", 20, "2024-02-01", 63.00),
      ("TSLA", "BUY", 4, "2024-03-01", 200.00),
      ("TSLA", "SELL", 4, "2024-08-01", 220.00),
  ]
  print("Trades entered for a test user:")
  for ticker, action, shares, trade_date, price in demo_trades:
    cursor.execute(
        """INSERT INTO transactions (user_id, security_id, action, shares, transaction_date, price)
           SELECT %s, security_id, %s, %s, %s, %s FROM securities WHERE ticker = %s""",
        (demo_user_id, action, shares, trade_date, price, ticker))
    print(f"   {trade_date}  {action:<4} {shares:>3} {ticker:<5} @ ${price:,.2f}")

  cursor.execute(
      """SELECT ticker, total_bought, total_sold, net_shares, avg_cost, cost_basis
         FROM holdings_view WHERE user_id = %s ORDER BY ticker""",
      (demo_user_id,))
  print("\nSELECT * FROM holdings_view WHERE user_id = <test user>:")
  print(f"   {'Ticker':<7}{'Bought':>7}{'Sold':>6}{'Net':>6}{'Avg cost':>11}{'Cost basis':>13}")
  for ticker, bought, sold, net, avg_cost, cost_basis in cursor.fetchall():
    print(f"   {ticker:<7}{bought:>7}{sold:>6}{net:>6}{'$' + format(avg_cost, ',.2f'):>11}"
          f"{'$' + format(cost_basis, ',.2f'):>13}")
  print("\n   MSFT avg cost = (10 x $380 + 10 x $420) / 20 = $400.00; 15 shares left -> $6,000.00")
  print("   TSLA is fully sold (net 0): kept in the view, hidden by the app (WHERE net_shares > 0)")
finally:
  connection.rollback()   # remove the test user and all demo trades
  cursor.close()
  connection.close()
  print("\nRolled back - the demo left nothing in the database.")
