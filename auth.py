import os
import re
from functools import wraps

import psycopg2
from psycopg2 import errors
from dotenv import load_dotenv
from flask import (Blueprint, flash, g, redirect, render_template, request,
                   session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

load_dotenv()

auth_bp = Blueprint("auth", __name__)
@auth_bp.record_once
def _set_secret_key(state):
    key = os.getenv("SECRET_KEY")
    if not key:
         raise RuntimeError("SECRET_KEY is missing from .env")
    state.app.secret_key = key

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# pbkdf2:sha256 gives a ~100-character hash, so it fits in VARCHAR(255)
HASH_METHOD = "pbkdf2:sha256"


def get_pg():
    """Open a new PostgreSQL connection using DATABASE_URL from .env."""
    return psycopg2.connect(os.getenv("DATABASE_URL"))


# ---------------------------------------------------------------------------
# Helpers used by other parts of the app
# ---------------------------------------------------------------------------
def login_required(view):
    """Put @login_required above any route that needs a logged-in user.
    Inside the route, use session["user_id"] to know who it is."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            flash("Please log in first.", "error")
            return redirect(url_for("auth.login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


@auth_bp.app_context_processor
def inject_user():
    """Makes `current_user` available in every HTML template
    (e.g. {% if current_user %}Hi {{ current_user.username }}{% endif %})."""
    if "user_id" in session:
        return {"current_user": {"user_id": session["user_id"],
                                 "username": session.get("username")}}
    return {"current_user": None}


# ---------------------------------------------------------------------------
# CREATE: register
# ---------------------------------------------------------------------------
@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")

        error = None
        if not username or len(username) > 50:
            error = "Username is required (max 50 characters)."
        elif not EMAIL_RE.match(email):
            error = "Please enter a valid email."
        elif len(password) < 8:
            error = "Password must be at least 8 characters."
        elif password != confirm:
            error = "Passwords do not match."

        if error is None:
            conn = get_pg()
            try:
                with conn, conn.cursor() as cur:
                    cur.execute(
                        """INSERT INTO users (username, email, password_hash, created_at)
                           VALUES (%s, %s, %s, NOW())
                           RETURNING user_id""",
                        (username, email,
                         generate_password_hash(password, method=HASH_METHOD)),
                    )
                    user_id = cur.fetchone()[0]
                session.clear()
                session["user_id"] = user_id
                session["username"] = username
                flash("Account created. Welcome!", "success")
                return redirect(url_for("index"))
            except errors.UniqueViolation:
                error = "That username or email is already registered."
            finally:
                conn.close()

        flash(error, "error")
    return render_template("auth/register.html")


# ---------------------------------------------------------------------------
# READ: log in / log out / view account
# ---------------------------------------------------------------------------
@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        login_id = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        conn = get_pg()
        try:
            with conn.cursor() as cur:
                # Allow logging in with either username or email
                cur.execute(
                    """SELECT user_id, username, password_hash
                       FROM users
                       WHERE username = %s OR email = %s""",
                    (login_id, login_id.lower()),
                )
                row = cur.fetchone()
        finally:
            conn.close()

        if row and check_password_hash(row[2], password):
            session.clear()
            session["user_id"] = row[0]
            session["username"] = row[1]
            flash(f"Welcome back, {row[1]}!", "success")
            nxt = request.args.get("next")
            # only allow redirects within our own site
            if nxt and nxt.startswith("/") and not nxt.startswith("//"):
                return redirect(nxt)
            return redirect(url_for("index"))

        # Same message for wrong username and wrong password,
        # so attackers can't tell which usernames exist
        flash("Incorrect username or password.", "error")
    return render_template("auth/login.html")


@auth_bp.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("auth.login"))


@auth_bp.route("/account")
@login_required
def account():
    conn = get_pg()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT username, email, created_at
                   FROM users WHERE user_id = %s""",
                (session["user_id"],),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    if row is None:  # account was deleted elsewhere
        session.clear()
        return redirect(url_for("auth.login"))
    user = {"username": row[0], "email": row[1], "created_at": row[2]}
    return render_template("auth/account.html", user=user)


# ---------------------------------------------------------------------------
# UPDATE: change email or password
# ---------------------------------------------------------------------------
@auth_bp.route("/account/update", methods=["POST"])
@login_required
def update_account():
    current = request.form.get("current_password", "")
    new_email = request.form.get("email", "").strip().lower()
    new_password = request.form.get("new_password", "")

    conn = get_pg()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT password_hash FROM users WHERE user_id = %s",
                        (session["user_id"],))
            row = cur.fetchone()
            if not row or not check_password_hash(row[0], current):
                flash("Current password is incorrect.", "error")
                return redirect(url_for("auth.account"))

            if new_email:
                if not EMAIL_RE.match(new_email):
                    flash("Please enter a valid email.", "error")
                    return redirect(url_for("auth.account"))
                cur.execute("UPDATE users SET email = %s WHERE user_id = %s",
                            (new_email, session["user_id"]))
            if new_password:
                if len(new_password) < 8:
                    flash("New password must be at least 8 characters.", "error")
                    return redirect(url_for("auth.account"))
                cur.execute(
                    "UPDATE users SET password_hash = %s WHERE user_id = %s",
                    (generate_password_hash(new_password, method=HASH_METHOD),
                     session["user_id"]),
                )
        flash("Account updated.", "success")
    except errors.UniqueViolation:
        flash("That email is already used by another account.", "error")
    finally:
        conn.close()
    return redirect(url_for("auth.account"))


# ---------------------------------------------------------------------------
# DELETE: delete account
# ---------------------------------------------------------------------------
@auth_bp.route("/account/delete", methods=["POST"])
@login_required
def delete_account():
    password = request.form.get("password", "")
    conn = get_pg()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT password_hash FROM users WHERE user_id = %s",
                        (session["user_id"],))
            row = cur.fetchone()
            if not row or not check_password_hash(row[0], password):
                flash("Password is incorrect. Account not deleted.", "error")
                return redirect(url_for("auth.account"))
            # ON DELETE CASCADE removes this user's watchlists and transactions
            cur.execute("DELETE FROM users WHERE user_id = %s",
                        (session["user_id"],))
    except errors.ForeignKeyViolation:
        flash("Could not delete: related records exist. "
              "Ask the SQL team to add ON DELETE CASCADE.", "error")
        return redirect(url_for("auth.account"))
    finally:
        conn.close()
    # Cross-database clean-up: this user's journal notes live in MongoDB, not PostgreSQL
    try:
        from notes import notes_collection
        notes_collection().delete_many({"user_id": session["user_id"]})
    except Exception as error:
        print(f"Could not delete MongoDB notes for deleted user: {error}")
    session.clear()
    flash("Your account has been deleted.", "success")
    return redirect(url_for("auth.register"))



# ---------------------------------------------------------------------------
# JSON API used by the Sign In / Register tab in index.html
# ---------------------------------------------------------------------------
from flask import jsonify


def _start_session(user_id, username):
    session.clear()
    session["user_id"] = user_id
    session["username"] = username


@auth_bp.route("/api/auth/me", methods=["GET"])
def api_me():
    """Who is logged in? Called when the page loads."""
    if "user_id" in session:
        return jsonify({"logged_in": True, "user_id": session["user_id"],
                        "username": session.get("username")})
    return jsonify({"logged_in": False})


@auth_bp.route("/api/auth/register", methods=["POST"])
def api_register():
    data = request.get_json(silent=True) or {}
    username = (data.get("username") or "").strip()
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""

    if not username or len(username) > 50:
        return jsonify({"error": "Username is required (max 50 characters)."}), 400
    if not EMAIL_RE.match(email):
        return jsonify({"error": "Please enter a valid email."}), 400
    if len(password) < 8:
        return jsonify({"error": "Password must be at least 8 characters."}), 400

    conn = get_pg()
    try:
        with conn, conn.cursor() as cur:
            cur.execute(
                """INSERT INTO users (username, email, password_hash, created_at)
                   VALUES (%s, %s, %s, NOW())
                   RETURNING user_id""",
                (username, email,
                 generate_password_hash(password, method=HASH_METHOD)),
            )
            user_id = cur.fetchone()[0]
    except errors.UniqueViolation:
        return jsonify({"error": "That username or email is already registered."}), 409
    finally:
        conn.close()

    _start_session(user_id, username)
    return jsonify({"user_id": user_id, "username": username}), 201


@auth_bp.route("/api/auth/login", methods=["POST"])
def api_login():
    data = request.get_json(silent=True) or {}
    login_id = (data.get("email") or data.get("username") or "").strip()
    password = data.get("password") or ""

    conn = get_pg()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT user_id, username, password_hash
                   FROM users
                   WHERE email = %s OR username = %s""",
                (login_id.lower(), login_id),
            )
            row = cur.fetchone()
    finally:
        conn.close()

    if row and check_password_hash(row[2], password):
        _start_session(row[0], row[1])
        return jsonify({"user_id": row[0], "username": row[1]})
    return jsonify({"error": "Incorrect email or password."}), 401


@auth_bp.route("/api/auth/logout", methods=["POST"])
def api_logout():
    session.clear()
    return jsonify({"ok": True})