"""
Buy / sell transactions and holdings for the logged-in user (PostgreSQL).

- The execution price is NOT typed by the user. It is looked up from the
  `prices` table: the closing price on the chosen date, or the last trading
  day before it (weekends / holidays).
- A user can never hold negative shares. After every insert, edit or delete
  we run a window-function query that replays the user's trades in date order;
  if the running share count ever drops below 0, the change is rolled back.
"""
import os
from datetime import date

import psycopg2
from psycopg2.extras import RealDictCursor
from flask import Blueprint, jsonify, request, session

tx_bp = Blueprint("transactions", __name__)


class TradeError(Exception):
    """A user mistake (bad input, oversell, no price) -> HTTP 400."""


def get_pg():
    return psycopg2.connect(os.getenv("DATABASE_URL"), cursor_factory=RealDictCursor)


def current_user_id():
    return session.get("user_id")


def need_login():
    return jsonify({"error": "Please sign in first."}), 401


# ---------------------------------------------------------------------------
# Helpers (all run inside the caller's DB transaction)
# ---------------------------------------------------------------------------
def parse_trade_date(raw):
    try:
        d = date.fromisoformat(raw)
    except (TypeError, ValueError):
        raise TradeError("Please choose a valid date.")
    if d > date.today():
        raise TradeError("Trade date cannot be in the future.")
    return d


def parse_shares(raw):
    try:
        n = int(raw)
    except (TypeError, ValueError):
        raise TradeError("Shares must be a whole number.")
    if n <= 0:
        raise TradeError("Shares must be more than 0.")
    return n


def lookup_price(cur, ticker, trade_date):
    """Closing price on trade_date, or the most recent trading day before it."""
    cur.execute(
        """SELECT s.security_id, p.close, p.price_date
           FROM securities s
           JOIN prices p ON p.security_id = s.security_id
           WHERE s.ticker = %s
             AND p.price_date <= %s
             AND p.close IS NOT NULL
           ORDER BY p.price_date DESC
           LIMIT 1""",
        (ticker, trade_date),
    )
    row = cur.fetchone()
    if row is None:
        raise TradeError(f"No price data for {ticker} on or before {trade_date}.")
    return row["security_id"], round(float(row["close"]), 2), row["price_date"]


def check_never_negative(cur, user_id, security_id):
    """Replay this user's trades for one stock in date order (window function).
    Raise if the running share count ever goes below zero."""
    cur.execute(
        """SELECT transaction_date, running_shares
           FROM (
               SELECT transaction_date,
                      SUM(CASE WHEN action = 'BUY' THEN shares ELSE -shares END)
                          OVER (ORDER BY transaction_date, transaction_id) AS running_shares
               FROM transactions
               WHERE user_id = %s AND security_id = %s
           ) t
           WHERE running_shares < 0
           ORDER BY transaction_date
           LIMIT 1""",
        (user_id, security_id),
    )
    bad = cur.fetchone()
    if bad:
        raise TradeError(
            f"Not enough shares: this would leave you with {bad['running_shares']} "
            f"shares on {bad['transaction_date']}. You can't sell more than you hold."
        )


def lock_user(cur, user_id):
    """Stop two requests from the same user changing trades at the same time."""
    cur.execute("SELECT pg_advisory_xact_lock(%s)", (user_id,))


# ---------------------------------------------------------------------------
# Price preview for the trade form (no login needed)
# ---------------------------------------------------------------------------
@tx_bp.route("/api/price", methods=["GET"])
def price_on_date():
    ticker = (request.args.get("ticker") or "").strip().upper()
    conn = get_pg()
    try:
        with conn.cursor() as cur:
            trade_date = parse_trade_date(request.args.get("date"))
            _, price, price_date = lookup_price(cur, ticker, trade_date)
        return jsonify({"ticker": ticker, "price": price,
                        "price_date": price_date.isoformat()})
    except TradeError as e:
        return jsonify({"error": str(e)}), 400
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# READ: transaction history
# ---------------------------------------------------------------------------
@tx_bp.route("/api/transactions", methods=["GET"])
def list_transactions():
    user_id = current_user_id()
    if not user_id:
        return need_login()
    conn = get_pg()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT t.transaction_id, t.action, t.shares,
                          t.price::float AS price,
                          to_char(t.transaction_date, 'YYYY-MM-DD') AS date,
                          s.ticker, s.security_name
                   FROM transactions t
                   JOIN securities s ON s.security_id = t.security_id
                   WHERE t.user_id = %s
                   ORDER BY t.transaction_date DESC, t.transaction_id DESC""",
                (user_id,),
            )
            return jsonify(cur.fetchall())
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# CREATE: record a buy or sell
# ---------------------------------------------------------------------------
@tx_bp.route("/api/transactions", methods=["POST"])
def create_transaction():
    user_id = current_user_id()
    if not user_id:
        return need_login()
    data = request.get_json(silent=True) or {}
    conn = get_pg()
    try:
        with conn, conn.cursor() as cur:  # one DB transaction: all or nothing
            ticker = (data.get("ticker") or "").strip().upper()
            action = (data.get("action") or "").strip().upper()
            if action not in ("BUY", "SELL"):
                raise TradeError("Action must be BUY or SELL.")
            shares = parse_shares(data.get("shares"))
            trade_date = parse_trade_date(data.get("date"))

            lock_user(cur, user_id)
            security_id, price, _ = lookup_price(cur, ticker, trade_date)
            cur.execute(
                """INSERT INTO transactions
                       (user_id, security_id, action, shares, transaction_date, price)
                   VALUES (%s, %s, %s, %s, %s, %s)
                   RETURNING transaction_id""",
                (user_id, security_id, action, shares, trade_date, price),
            )
            new_id = cur.fetchone()["transaction_id"]
            check_never_negative(cur, user_id, security_id)
        return jsonify({"transaction_id": new_id, "ticker": ticker, "action": action,
                        "shares": shares, "price": price}), 201
    except TradeError as e:
        return jsonify({"error": str(e)}), 400
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# UPDATE: change shares and/or date (price is looked up again)
# ---------------------------------------------------------------------------
@tx_bp.route("/api/transactions/<int:tx_id>", methods=["PUT"])
def update_transaction(tx_id):
    user_id = current_user_id()
    if not user_id:
        return need_login()
    data = request.get_json(silent=True) or {}
    conn = get_pg()
    try:
        with conn, conn.cursor() as cur:
            shares = parse_shares(data.get("shares"))
            trade_date = parse_trade_date(data.get("date"))

            lock_user(cur, user_id)
            cur.execute(
                """SELECT s.ticker FROM transactions t
                   JOIN securities s ON s.security_id = t.security_id
                   WHERE t.transaction_id = %s AND t.user_id = %s""",
                (tx_id, user_id),
            )
            row = cur.fetchone()
            if row is None:  # not found, or belongs to someone else
                return jsonify({"error": "Transaction not found."}), 404

            security_id, price, _ = lookup_price(cur, row["ticker"], trade_date)
            cur.execute(
                """UPDATE transactions
                   SET shares = %s, transaction_date = %s, price = %s
                   WHERE transaction_id = %s AND user_id = %s""",
                (shares, trade_date, price, tx_id, user_id),
            )
            check_never_negative(cur, user_id, security_id)
        return jsonify({"transaction_id": tx_id, "shares": shares, "price": price})
    except TradeError as e:
        return jsonify({"error": str(e)}), 400
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# DELETE
# ---------------------------------------------------------------------------
@tx_bp.route("/api/transactions/<int:tx_id>", methods=["DELETE"])
def delete_transaction(tx_id):
    user_id = current_user_id()
    if not user_id:
        return need_login()
    conn = get_pg()
    try:
        with conn, conn.cursor() as cur:
            lock_user(cur, user_id)
            cur.execute(
                """DELETE FROM transactions
                   WHERE transaction_id = %s AND user_id = %s
                   RETURNING security_id""",
                (tx_id, user_id),
            )
            row = cur.fetchone()
            if row is None:
                return jsonify({"error": "Transaction not found."}), 404
            # e.g. deleting an old BUY could leave a later SELL with nothing to sell
            check_never_negative(cur, user_id, row["security_id"])
        return jsonify({"deleted": tx_id})
    except TradeError as e:
        return jsonify({"error": str(e)}), 400
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Holdings: net shares and average cost per stock (aggregate query)
# ---------------------------------------------------------------------------
@tx_bp.route("/api/holdings", methods=["GET"])
def holdings():
    user_id = current_user_id()
    if not user_id:
        return need_login()
    conn = get_pg()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT s.ticker, s.security_name,
                          SUM(CASE WHEN t.action = 'BUY' THEN t.shares ELSE -t.shares END)
                              AS net_shares,
                          ROUND(SUM(CASE WHEN t.action = 'BUY' THEN t.shares * t.price END)
                                / NULLIF(SUM(CASE WHEN t.action = 'BUY' THEN t.shares END), 0),
                                2)::float AS avg_cost
                   FROM transactions t
                   JOIN securities s ON s.security_id = t.security_id
                   WHERE t.user_id = %s
                   GROUP BY s.ticker, s.security_name
                   HAVING SUM(CASE WHEN t.action = 'BUY' THEN t.shares ELSE -t.shares END) > 0
                   ORDER BY s.ticker""",
                (user_id,),
            )
            return jsonify(cur.fetchall())
    finally:
        conn.close()