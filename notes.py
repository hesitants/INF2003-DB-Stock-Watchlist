"""
Stock notes / investment journal for the logged-in user (MongoDB).

Collection: stock_notes - one document per note, e.g.
    {
      "_id": ObjectId(...),
      "user_id": 7,                       # same id as PostgreSQL users.user_id
      "ticker": "MSFT",
      "company_name": "Microsoft Corporation",
      "title": "Cloud growth story",
      "thesis": "Azure keeps growing ...",
      "tags": ["cloud", "long-term"],     # array -> multikey index
      "sentiment": "bullish",             # optional
      "target_price": 500.0,              # optional
      "price_at_note": 436.6,             # latest close when the note was written
      "created_at": ISODate(...),
      "updated_at": ISODate(...),
      "edit_history": [ {title, thesis, edited_at}, ... ]   # last 5 versions
    }

Why MongoDB: notes are free-form and every note can have a different set of
fields (optional sentiment / target price, any number of tags, a growing edit
history). Optional fields are simply left out instead of stored as NULL.
"""
import os
from datetime import datetime, timezone

from bson import ObjectId
from bson.errors import InvalidId
from flask import Blueprint, jsonify, request, session
from pymongo import ASCENDING, DESCENDING, MongoClient, ReturnDocument

notes_bp = Blueprint("notes", __name__)

SENTIMENTS = ("bullish", "neutral", "bearish")
MAX_TAGS = 10
EDIT_HISTORY_KEPT = 5

_mongo_client = None


def get_db():
    global _mongo_client
    if _mongo_client is None:
        _mongo_client = MongoClient(os.getenv("MONGO_URI"))
    return _mongo_client["stock_watchlist_db"]


def notes_collection():
    return get_db()["stock_notes"]


@notes_bp.record_once
def _create_indexes(_state):
    """Indexes for the queries below (safe to run every time the app starts)."""
    try:
        notes = notes_collection()
        notes.create_index([("user_id", ASCENDING), ("updated_at", DESCENDING)], name="user_recent")
        notes.create_index([("user_id", ASCENDING), ("ticker", ASCENDING)], name="user_ticker")
        notes.create_index([("user_id", ASCENDING), ("tags", ASCENDING)], name="user_tags")  # multikey
    except Exception as error:  # app still starts if MongoDB is unreachable
        print(f"⚠️  Could not create stock_notes indexes: {error}")


class NoteError(Exception):
    """A user mistake (bad input, unknown ticker) -> HTTP 400."""


def need_login():
    return jsonify({"error": "Please sign in first."}), 401


def parse_note_id(raw_id):
    try:
        return ObjectId(raw_id)
    except (InvalidId, TypeError):
        return None


def to_json(note):
    """MongoDB document -> JSON-friendly dict."""
    note = dict(note)
    note["note_id"] = str(note.pop("_id"))
    note.pop("user_id", None)
    for field in ("created_at", "updated_at"):
        if field in note:
            note[field] = note[field].isoformat()
    for version in note.get("edit_history", []):
        version["edited_at"] = version["edited_at"].isoformat()
    return note


def clean_fields(data, partial=False):
    """Validate input. Returns ($set fields, $unset fields)."""
    fields_to_set, fields_to_unset = {}, []

    if not partial or "title" in data:
        title = (data.get("title") or "").strip()
        if not title or len(title) > 100:
            raise NoteError("Title is required (max 100 characters).")
        fields_to_set["title"] = title

    if not partial or "thesis" in data:
        thesis = (data.get("thesis") or "").strip()
        if not thesis or len(thesis) > 2000:
            raise NoteError("Note text is required (max 2000 characters).")
        fields_to_set["thesis"] = thesis

    if "tags" in data:
        raw_tags = data.get("tags") or []
        if isinstance(raw_tags, str):
            raw_tags = raw_tags.split(",")
        tags = []
        for tag in raw_tags:
            tag = str(tag).strip().lower().lstrip("#")
            if tag and tag not in tags:
                if len(tag) > 30:
                    raise NoteError("Each tag must be 30 characters or fewer.")
                tags.append(tag)
        if len(tags) > MAX_TAGS:
            raise NoteError(f"Use at most {MAX_TAGS} tags.")
        if tags:
            fields_to_set["tags"] = tags
        else:
            fields_to_unset.append("tags")

    if "sentiment" in data:
        sentiment = (data.get("sentiment") or "").strip().lower()
        if sentiment and sentiment not in SENTIMENTS:
            raise NoteError("Sentiment must be bullish, neutral or bearish.")
        if sentiment:
            fields_to_set["sentiment"] = sentiment
        else:
            fields_to_unset.append("sentiment")

    if "target_price" in data:
        raw_price = data.get("target_price")
        if raw_price is None or str(raw_price).strip() == "":
            fields_to_unset.append("target_price")
        else:
            try:
                target_price = round(float(raw_price), 2)
            except (TypeError, ValueError):
                raise NoteError("Target price must be a number.")
            if target_price <= 0:
                raise NoteError("Target price must be greater than 0.")
            fields_to_set["target_price"] = target_price

    return fields_to_set, fields_to_unset


# ---------------------------------------------------------------------------
# READ: the user's notes, newest first (optional ?ticker= and ?tag= filters)
# ---------------------------------------------------------------------------
@notes_bp.route("/api/notes", methods=["GET"])
def list_notes():
    user_id = session.get("user_id")
    if not user_id:
        return need_login()
    query = {"user_id": user_id}
    ticker_filter = (request.args.get("ticker") or "").strip().upper()
    tag_filter = (request.args.get("tag") or "").strip().lower()
    if ticker_filter:
        query["ticker"] = ticker_filter
    if tag_filter:
        query["tags"] = tag_filter          # matches any element of the tags array

    notes = list(notes_collection().find(query).sort("updated_at", DESCENDING).limit(200))

    # Latest close for the tickers in these notes, so the page can show
    # "price then vs now" - one $last aggregation on the price collection.
    tickers = sorted({note["ticker"] for note in notes})
    latest_close_by_ticker = {}
    if tickers:
        for doc in get_db()["price_history_collection"].aggregate([
            {"$match": {"ticker": {"$in": tickers}}},
            {"$project": {"_id": 0, "ticker": 1, "latest_close": {"$last": "$prices.close"}}},
        ]):
            latest_close_by_ticker[doc["ticker"]] = doc.get("latest_close")

    result = []
    for note in notes:
        note_json = to_json(note)
        note_json["latest_close"] = latest_close_by_ticker.get(note["ticker"])
        result.append(note_json)
    return jsonify(result)


# ---------------------------------------------------------------------------
# READ: tag counts for the filter chips (aggregation pipeline)
# ---------------------------------------------------------------------------
@notes_bp.route("/api/notes/tags", methods=["GET"])
def tag_counts():
    user_id = session.get("user_id")
    if not user_id:
        return need_login()
    pipeline = [
        {"$match": {"user_id": user_id}},
        {"$unwind": "$tags"},
        {"$group": {"_id": "$tags", "count": {"$sum": 1}}},
        {"$sort": {"count": -1, "_id": 1}},
        {"$project": {"_id": 0, "tag": "$_id", "count": 1}},
    ]
    return jsonify(list(notes_collection().aggregate(pipeline)))


# ---------------------------------------------------------------------------
# CREATE
# ---------------------------------------------------------------------------
@notes_bp.route("/api/notes", methods=["POST"])
def create_note():
    user_id = session.get("user_id")
    if not user_id:
        return need_login()
    data = request.get_json(silent=True) or {}
    try:
        ticker = (data.get("ticker") or "").strip().upper()
        profile = get_db()["company_profiles"].find_one({"ticker": ticker}, {"name": 1})
        if profile is None:
            raise NoteError(f"Unknown ticker {ticker or '(empty)'}.")
        fields_to_set, _ = clean_fields(data)

        # Snapshot of the latest close, so the note remembers the price it was written at
        price_doc = next(get_db()["price_history_collection"].aggregate([
            {"$match": {"ticker": ticker}},
            {"$project": {"_id": 0, "latest_close": {"$last": "$prices.close"}}},
        ]), None)

        now = datetime.now(timezone.utc)
        note = {"user_id": user_id, "ticker": ticker, "company_name": profile.get("name"),
                **fields_to_set, "created_at": now, "updated_at": now}
        if price_doc and price_doc.get("latest_close") is not None:
            note["price_at_note"] = price_doc["latest_close"]
        note["_id"] = notes_collection().insert_one(note).inserted_id
        return jsonify(to_json(note)), 201
    except NoteError as error:
        return jsonify({"error": str(error)}), 400


# ---------------------------------------------------------------------------
# UPDATE: change any fields; the previous title/text is pushed onto edit_history
# ---------------------------------------------------------------------------
@notes_bp.route("/api/notes/<note_id>", methods=["PUT"])
def update_note(note_id):
    user_id = session.get("user_id")
    if not user_id:
        return need_login()
    object_id = parse_note_id(note_id)
    if object_id is None:
        return jsonify({"error": "Note not found."}), 404
    data = request.get_json(silent=True) or {}
    try:
        fields_to_set, fields_to_unset = clean_fields(data, partial=True)
    except NoteError as error:
        return jsonify({"error": str(error)}), 400

    notes = notes_collection()
    current = notes.find_one({"_id": object_id, "user_id": user_id}, {"title": 1, "thesis": 1})
    if current is None:  # not found, or belongs to someone else
        return jsonify({"error": "Note not found."}), 404

    update = {"$set": {**fields_to_set, "updated_at": datetime.now(timezone.utc)}}
    if fields_to_unset:
        update["$unset"] = {field: "" for field in fields_to_unset}
    if fields_to_set.get("title", current["title"]) != current["title"] or \
       fields_to_set.get("thesis", current["thesis"]) != current["thesis"]:
        # keep the previous version; $slice keeps only the newest few
        update["$push"] = {"edit_history": {
            "$each": [{"title": current["title"], "thesis": current["thesis"],
                       "edited_at": datetime.now(timezone.utc)}],
            "$slice": -EDIT_HISTORY_KEPT,
        }}
    updated = notes.find_one_and_update({"_id": object_id, "user_id": user_id}, update,
                                        return_document=ReturnDocument.AFTER)
    return jsonify(to_json(updated))


# ---------------------------------------------------------------------------
# DELETE
# ---------------------------------------------------------------------------
@notes_bp.route("/api/notes/<note_id>", methods=["DELETE"])
def delete_note(note_id):
    user_id = session.get("user_id")
    if not user_id:
        return need_login()
    object_id = parse_note_id(note_id)
    result = notes_collection().delete_one({"_id": object_id, "user_id": user_id}) if object_id else None
    if result is None or result.deleted_count == 0:
        return jsonify({"error": "Note not found."}), 404
    return jsonify({"deleted": note_id})
