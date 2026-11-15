# US Stock Watchlist & Portfolio Tracker
 
INF2003 Database Systems — Group 64
 
A web app for casual investors to search S&P 500 companies, keep watchlists, record buy/sell trades and track portfolio profit and loss. It uses **two databases**, each for the data it suits best:
 
| Database | What it stores | Why |
|---|---|---|
| **PostgreSQL** (Neon) | Users, watchlists, transactions, securities, and a copy of daily prices | Structured data with relationships and rules that must always hold (no duplicate emails, no selling shares you don't own) |
| **MongoDB** (Atlas) | Daily price history (one document per ticker, prices nested inside), company profiles and users' journal notes | Large time series read as a whole, flexible company data, full-text search and aggregation pipelines |
 
---
 
## 1. Requirements
 
- Python 3.10 or newer
- Access to the group's Neon (PostgreSQL) and MongoDB Atlas databases
- In **Atlas → Security → Network Access**, your IP address must be allowed (or `0.0.0.0/0` for the project period), otherwise MongoDB connections time out
## 2. Setup
 
```bash
git clone https://github.com/hesitants/INF2003-DB-Stock-Watchlist.git
cd INF2003-DB-Stock-Watchlist
python3 -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
```
 
Create a file called **`.env`** in the project folder (it is git-ignored — get the values from the group chat, never commit them):
 
```
DATABASE_URL=postgresql://<user>:<password>@<host>/<database>?sslmode=require
MONGO_URI=mongodb+srv://<user>:<password>@<cluster>/
SECRET_KEY=<any long random string>
```
 
| Key | Used for |
|---|---|
| `DATABASE_URL` | PostgreSQL connection (Neon) |
| `MONGO_URI` | MongoDB connection (Atlas) |
| `SECRET_KEY` | Signs the login session cookie so it can't be tampered with. Generate one with `python -c "import secrets; print(secrets.token_hex(32))"` |
 
Check both connections:
 
```bash
python test_connections.py
```
 
## 3. Database setup (only for a brand-new, empty database)
 
> **The group's shared databases are already set up and loaded. Do not re-run these** — `etl.py`, `load_profiles.py` and `load_pg_prices.py` delete and reload shared data.
 
Run in this order:
 
| Step | Command | What it does |
|---|---|---|
| 1 | `python run_sql.py sql/schema.sql` | Creates all PostgreSQL tables, keys, constraints, indexes, the oversell trigger and `holdings_view` |
| 2 | `python etl.py` | Loads 502 S&P 500 companies into PostgreSQL `securities`, and daily prices into MongoDB `price_history_collection` (rows with no price are skipped) |
| 3 | `python load_profiles.py` | Loads 502 company profiles into MongoDB `company_profiles` and creates the MongoDB indexes (unique ticker, text search, sector) |
| 4 | `python load_pg_prices.py` | Copies the same 617,831 price rows into PostgreSQL `prices` (used for trade prices, sector values and benchmarking) |
 
Readable versions of the trigger and view, with comments, are in `sql/oversell_trigger.sql` and `sql/holdings_view.sql`. After any schema change, run `python export_schema.py` to refresh `sql/schema.sql`.
 
## 4. Running the app
 
```bash
python app.py
```
 
Open **http://127.0.0.1:5000**.
 
> **Mac users:** if you get "Access denied / 403", turn off **System Settings → General → AirDrop & Handoff → AirPlay Receiver**. It also uses port 5000.
 
---
 
## 5. User manual
 
### Sign in / Register (Account button, top right)
- **Register** with a username, email and a password of at least 8 characters. Passwords are stored hashed, never as plain text.
- **Sign in** with your username or email.
- **My account** lets you change your email or password (current password required) or delete your account. Deleting an account also deletes your watchlists and trades.
- The **Portfolio & Trades** and **Journal** tabs appear once you are signed in.
### Stock Search
- Search by ticker or company name, and filter by sector. The filter stays applied after you trade or change your watchlist.
- Each card shows the latest closing price. 330 of the 502 companies have no price history in the dataset and show **"No price data"**.
- **★** adds or removes the stock from your active watchlist.
- **Chart icon** opens the price chart with 1M / 6M / 1Y / ALL ranges, the **20-day and 50-day moving averages**, and **52-week high, low, average volume and latest close** (computed by a MongoDB aggregation pipeline).
- **Buy / Sell** opens the trade form for that stock. "Owned: N shares" shows your current holding.
### Watchlist
- Keep several named watchlists (e.g. "Tech", "Dividends"). Use **New**, **Rename** and **Delete list**, and the dropdown to switch between them.
- Stocks added with ★ appear here, and can be removed or searched.
### Portfolio & Trades (signed in)
- **New Transaction**: choose a stock, BUY or SELL, number of shares and date.
  - **BUY** uses the market closing price on that date (or the last trading day before it — the dataset ends on 2024-12-20, so later dates use that day's close).
  - **SELL** price can be edited.
  - Selling more shares than you hold is refused by the database, and the reason is shown in red inside the form (e.g. *"Not enough shares: this would leave you with -5 shares…"*).
- **Active Holdings**: net shares, average cost, current price, total value and unrealised P/L per stock, with quick Buy / Sell buttons.
- **Portfolio by Sector**: market value, cost basis, unrealised P/L and weight of each sector in your portfolio.
- **Transaction History Log**: every trade, newest first.
- **Total Portfolio Value** and **Total Profit / Loss** are shown at the top, with the P/L split into **unrealised** (shares you still hold, at the latest price) and **realised** (profit already locked in by selling, using weighted average cost).
### Journal (signed in)
- **New Note**: pick a stock, give the note a title and your thesis, and optionally add tags (comma separated), a sentiment (bullish / neutral / bearish) and a target price.
- Each note remembers the **price when it was written** and shows the latest price and the % change since, plus the % move needed to reach your target.
- Filter notes by **tag** (chips with counts) or by **ticker**.
- **Edit** a note (the stock stays fixed; the previous text is kept in its edit history) or **Delete** it (click Delete, then Confirm).
- Notes are stored in MongoDB. Deleting your account also deletes your notes.
### Discover
- Search what companies **do**, e.g. "electric vehicles" or "cloud computing". Results are ranked by relevance (MongoDB full-text search on business descriptions); exact phrases are matched first. Companies with price data have a **View chart** button.
- **S&P 500 Sector Overview**: total market cap, number of companies, index weight, average revenue growth and largest company per sector.
---
 
## 6. Database features
 
**PostgreSQL**
| Feature | Where |
|---|---|
| Trigger `trg_prevent_negative_holdings` (AFTER INSERT/UPDATE/DELETE) — blocks any change that would leave negative shares, including back-dated, edited or deleted trades | `sql/oversell_trigger.sql`, demo: `python demo_trigger.py` |
| View `holdings_view` — net shares, weighted average cost and cost basis per user and stock | `sql/holdings_view.sql`, demo: `python demo_holdings_view.py` |
| Nested query — portfolio by sector (correlated subquery for latest price → derived table → GROUP BY + window function) | `/api/portfolio/sectors` in `transaction.py` |
| Window functions — trade replay in the trigger; sector weights | trigger, sector query |
| Composite index `idx_prices_sec_date (security_id, price_date)` | `sql/schema.sql` |
| Constraints — primary/foreign keys with `ON DELETE CASCADE`, `UNIQUE` username/email, `CHECK` on action and shares | `sql/schema.sql` |
| Many-to-many relationship — `watchlists` ↔ `securities` via `watchlist_items` | `watchlist.py` |
| Transactions + advisory lock — each trade saves completely or not at all; two requests from one user can't interleave | `transaction.py` |
 
**MongoDB**
| Feature | Where |
|---|---|
| Nested document model — one document per ticker with its full price history | `etl.py` |
| Aggregation pipeline: moving averages + 52-week stats (`$unwind`, `$setWindowFields`, `$facet`) | `/api/stock/<ticker>/indicators` |
| Latest price for every ticker in one query (`$last`) | `/api/prices/latest` |
| Full-text search with weighted text index, relevance score and `$lookup` | `/api/companies/search` |
| Sector aggregation (`$group`, `$sum`, `$avg`) | `/api/sectors/stats` |
| Flexible schema — company profiles omit fields that are missing instead of storing nulls | `load_profiles.py` |
| Indexes — unique ticker, text, sector; proven with `explain()` | `load_profiles.py`, demo: `python explain_demo.py` |
| Full CRUD on user documents — journal notes (`stock_notes`) with optional fields, tag arrays (multikey index), `$push` + `$slice` edit history, `$unset` for cleared fields, and a tag-count aggregation | `notes.py` |
| Cross-database clean-up — deleting a PostgreSQL user also deletes their MongoDB notes | `auth.py` |
 
## 7. Benchmarking (PostgreSQL vs MongoDB)
 
Run from the project folder:
 
```bash
python benchmarking/benchmark.py          # end-to-end time, including network (~5–10 min)
python benchmarking/benchmark_server.py   # time inside each database only (~2–3 min)
python benchmarking/plot_benchmark.py     # charts from the newest results
```
 
Results and charts are saved in `benchmarking/` with the date and time in the file name.
 
## 8. API routes
 
| Method | Route | Database | Purpose |
|---|---|---|---|
| GET | `/api/companies` | PostgreSQL | All companies |
| GET | `/api/stock/<ticker>` | MongoDB | Full price history |
| GET | `/api/stock/<ticker>/indicators` | MongoDB | Moving averages + 52-week stats |
| GET | `/api/prices/latest` | MongoDB | Latest close for every ticker |
| GET | `/api/companies/search?q=` | MongoDB | Full-text company search |
| GET | `/api/sectors/stats` | MongoDB | S&P 500 sector overview |
| POST | `/api/auth/register`, `/api/auth/login`, `/api/auth/logout` | PostgreSQL | Accounts |
| GET | `/api/auth/me` | — | Who is signed in |
| GET / POST / PUT / DELETE | `/api/watchlists`, `/api/watchlists/<id>`, `/api/watchlists/<id>/items` | PostgreSQL | Watchlists |
| GET | `/api/price?ticker=&date=` | PostgreSQL | Closing price on a date (trade form) |
| GET / POST / PUT / DELETE | `/api/transactions`, `/api/transactions/<id>` | PostgreSQL | Trades |
| GET | `/api/holdings` | PostgreSQL | Current holdings (from `holdings_view`) |
| GET | `/api/portfolio` | PostgreSQL + MongoDB | Holdings, latest prices, unrealised + realised P/L |
| GET | `/api/portfolio/sectors` | PostgreSQL | Portfolio by sector (nested query) |
| GET / POST / PUT / DELETE | `/api/notes`, `/api/notes/<id>` | MongoDB | Journal notes (filters: `?ticker=`, `?tag=`) |
| GET | `/api/notes/tags` | MongoDB | Tag counts (aggregation) |
 
## 9. Project structure
 
```
app.py                  Flask app: page + MongoDB routes, registers the blueprints below
auth.py                 Register, login, account update/delete
watchlist.py            Watchlist CRUD
transaction.py          Trades, holdings, portfolio engine (P/L), portfolio by sector
notes.py                Journal notes (MongoDB CRUD)
templates/              index.html (main app) and auth/ pages
sql/                    schema.sql, oversell_trigger.sql, holdings_view.sql
etl.py                  Loads companies (PostgreSQL) and prices (MongoDB)
load_profiles.py        Loads company profiles + MongoDB indexes
load_pg_prices.py       Loads prices into PostgreSQL
run_sql.py              Runs any .sql file against PostgreSQL
export_schema.py        Writes the live PostgreSQL schema to sql/schema.sql
demo_trigger.py, demo_holdings_view.py, explain_demo.py   Evidence scripts (leave no data behind)
benchmarking/           Benchmark scripts, results and charts
test_connections.py     Checks both database connections
sp500_companies.csv, sp500_stocks.csv   Kaggle S&P 500 dataset
```
 
## 10. Data notes
 
- Source: Kaggle S&P 500 stocks dataset (502 companies, daily prices 2010-01-04 to 2024-12-20).
- Only **172 of the 502** companies have price history in the dataset; 1.27 million empty price rows were removed during loading.
- Trades dated after 2024-12-20 use the last available close.
## 11. Troubleshooting
 
| Problem | Fix |
|---|---|
| `SECRET_KEY is missing from .env` | Add a `SECRET_KEY=` line to `.env` (see Setup) |
| `connection to server on socket "/tmp/.s.PGSQL.5432" failed` | `.env` is missing or has no `DATABASE_URL` |
| MongoDB `ServerSelectionTimeoutError` | Add your IP in Atlas → Network Access |
| 403 / Access denied at 127.0.0.1:5000 (Mac) | Turn off AirPlay Receiver |
| `relation "holdings_view" does not exist` | `python run_sql.py sql/holdings_view.sql` |
| `ModuleNotFoundError` | Activate the venv and run `pip install -r requirements.txt` |
 