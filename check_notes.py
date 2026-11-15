import os
from pprint import pprint

from dotenv import load_dotenv
from pymongo import MongoClient

load_dotenv()
notes = MongoClient(os.getenv("MONGO_URI"))["stock_watchlist_db"]["stock_notes"]

print("Number of notes:", notes.count_documents({}))
for note in notes.find({}, {"_id": 0}).sort("updated_at", -1):
    pprint(note)
    print("-" * 40)
print("Indexes:", list(notes.index_information().keys()))