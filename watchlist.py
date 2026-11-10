"""
Watchlists for the logged-in user (PostgreSQL).

Tables (from our ERD):
    watchlists      (watchlist_id PK, user_id FK, name, created_at)
    watchlist_items (watchlist_id PK/FK, security_id PK/FK)   <- many-to-many

A user can have several named watchlists (e.g. "Tech", "Dividends").
Every query checks user_id, so users only ever see and change their own lists.
"""
import os

import psycopg2
from psycopg2.extras import RealDictCursor
from flask import Blueprint, jsonify, request, session

wl_bp = Blueprint("watchlist", __name__)

DEFAULT_NAME = "My Watchlist"


class WatchlistError(Exception):
    """A user mistake (bad name, unknown ticker) -> HTTP 400."""


def get_pg():
    return psycopg2.connect(os.getenv("DATABASE_URL"), cursor_factory=RealDictCursor)


def need_login():
    return jsonify({"error": "Please sign in first."}), 401


def clean_name(raw):
    name = (raw or "").strip()
    if not name:
        raise WatchlistError("Watchlist name cannot be empty.")
    if len(name) > 50:
        raise WatchlistError("Watchlist name must be 50 characters or fewer.")
    return name


def owned_watchlist(cur, wl_id, user_id):
    """Return the watchlist row only if it belongs to this user."""
    cur.execute(
        "SELECT watchlist_id, name FROM watchlists WHERE watchlist_id = %s AND user_id = %s",
        (wl_id, user_id),
    )
    return cur.fetchone()


def name_taken(cur, user_id, name, exclude_id=None):
    cur.execute(
        """SELECT 1 FROM watchlists
           WHERE user_id = %s AND LOWER(name) = LOWER(%s)
             AND (%s IS NULL OR watchlist_id <> %s)""",
        (user_id, name, exclude_id, exclude_id),
    )
    return cur.fetchone() is not None


# ---------------------------------------------------------------------------
# READ: all of the user's watchlists, each with its tickers (one query)
# ---------------------------------------------------------------------------
@wl_bp.route("/api/watchlists", methods=["GET"])
def list_watchlists():
    user_id = session.get("user_id")
    if not user_id:
        return need_login()
    conn = get_pg()
    try:
        with conn.cursor() as cur:
            # LEFT JOIN keeps empty watchlists; json_agg nests the tickers
            cur.execute(
                """SELECT w.watchlist_id, w.name,
                          COALESCE(
                              json_agg(s.ticker ORDER BY s.ticker)
                                  FILTER (WHERE s.ticker IS NOT NULL),
                              '[]'
                          ) AS tickers
                   FROM watchlists w
                   LEFT JOIN watchlist_items wi ON wi.watchlist_id = w.watchlist_id
                   LEFT JOIN securities s ON s.security_id = wi.security_id
                   WHERE w.user_id = %s
                   GROUP BY w.watchlist_id, w.name
                   ORDER BY w.watchlist_id""",
                (user_id,),
            )
            return jsonify(cur.fetchall())
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# CREATE a watchlist
# ---------------------------------------------------------------------------
@wl_bp.route("/api/watchlists", methods=["POST"])
def create_watchlist():
    user_id = session.get("user_id")
    if not user_id:
        return need_login()
    data = request.get_json(silent=True) or {}
    conn = get_pg()
    try:
        with conn, conn.cursor() as cur:
            name = clean_name(data.get("name") or DEFAULT_NAME)
            if name_taken(cur, user_id, name):
                raise WatchlistError(f'You already have a watchlist called "{name}".')
            cur.execute(
                """INSERT INTO watchlists (user_id, name, created_at)
                   VALUES (%s, %s, NOW())
                   RETURNING watchlist_id, name""",
                (user_id, name),
            )
            row = cur.fetchone()
        return jsonify({**row, "tickers": []}), 201
    except WatchlistError as e:
        return jsonify({"error": str(e)}), 400
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# UPDATE: rename a watchlist
# ---------------------------------------------------------------------------
@wl_bp.route("/api/watchlists/<int:wl_id>", methods=["PUT"])
def rename_watchlist(wl_id):
    user_id = session.get("user_id")
    if not user_id:
        return need_login()
    data = request.get_json(silent=True) or {}
    conn = get_pg()
    try:
        with conn, conn.cursor() as cur:
            if not owned_watchlist(cur, wl_id, user_id):
                return jsonify({"error": "Watchlist not found."}), 404
            name = clean_name(data.get("name"))
            if name_taken(cur, user_id, name, exclude_id=wl_id):
                raise WatchlistError(f'You already have a watchlist called "{name}".')
            cur.execute(
                "UPDATE watchlists SET name = %s WHERE watchlist_id = %s AND user_id = %s",
                (name, wl_id, user_id),
            )
        return jsonify({"watchlist_id": wl_id, "name": name})
    except WatchlistError as e:
        return jsonify({"error": str(e)}), 400
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# DELETE a watchlist (its items go too)
# ---------------------------------------------------------------------------
@wl_bp.route("/api/watchlists/<int:wl_id>", methods=["DELETE"])
def delete_watchlist(wl_id):
    user_id = session.get("user_id")
    if not user_id:
        return need_login()
    conn = get_pg()
    try:
        with conn, conn.cursor() as cur:
            if not owned_watchlist(cur, wl_id, user_id):
                return jsonify({"error": "Watchlist not found."}), 404
            # delete items first, so this works even without ON DELETE CASCADE
            cur.execute("DELETE FROM watchlist_items WHERE watchlist_id = %s", (wl_id,))
            cur.execute("DELETE FROM watchlists WHERE watchlist_id = %s AND user_id = %s",
                        (wl_id, user_id))
        return jsonify({"deleted": wl_id})
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Add / remove a stock in a watchlist
# ---------------------------------------------------------------------------
@wl_bp.route("/api/watchlists/<int:wl_id>/items", methods=["POST"])
def add_item(wl_id):
    user_id = session.get("user_id")
    if not user_id:
        return need_login()
    data = request.get_json(silent=True) or {}
    ticker = (data.get("ticker") or "").strip().upper()
    conn = get_pg()
    try:
        with conn, conn.cursor() as cur:
            if not owned_watchlist(cur, wl_id, user_id):
                return jsonify({"error": "Watchlist not found."}), 404
            cur.execute("SELECT security_id FROM securities WHERE ticker = %s", (ticker,))
            sec = cur.fetchone()
            if sec is None:
                raise WatchlistError(f"Unknown ticker {ticker}.")
            # NOT EXISTS: adding the same stock twice does nothing
            cur.execute(
                """INSERT INTO watchlist_items (watchlist_id, security_id)
                   SELECT %s, %s
                   WHERE NOT EXISTS (
                       SELECT 1 FROM watchlist_items
                       WHERE watchlist_id = %s AND security_id = %s
                   )""",
                (wl_id, sec["security_id"], wl_id, sec["security_id"]),
            )
        return jsonify({"watchlist_id": wl_id, "ticker": ticker}), 201
    except WatchlistError as e:
        return jsonify({"error": str(e)}), 400
    finally:
        conn.close()


@wl_bp.route("/api/watchlists/<int:wl_id>/items/<ticker>", methods=["DELETE"])
def remove_item(wl_id, ticker):
    user_id = session.get("user_id")
    if not user_id:
        return need_login()
    conn = get_pg()
    try:
        with conn, conn.cursor() as cur:
            if not owned_watchlist(cur, wl_id, user_id):
                return jsonify({"error": "Watchlist not found."}), 404
            cur.execute(
                """DELETE FROM watchlist_items
                   WHERE watchlist_id = %s
                     AND security_id = (SELECT security_id FROM securities WHERE ticker = %s)""",
                (wl_id, ticker.strip().upper()),
            )
        return jsonify({"watchlist_id": wl_id, "removed": ticker.upper()})
    finally:
        conn.close()