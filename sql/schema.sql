-- ============================================================================
-- INF2003 Group 64 - US Stock Watchlist: PostgreSQL schema
-- Exported from the live Neon database on 2026-11-15 by export_schema.py
-- Order: tables -> foreign keys -> indexes -> functions -> triggers -> views
-- ============================================================================

-- ---------- Tables ----------
CREATE TABLE securities (
    security_id SERIAL,
    ticker character varying(10) NOT NULL,
    security_name character varying(255) NOT NULL,
    sector character varying(100),
    industry character varying(100),
    listing_exchange character varying(50),
    CONSTRAINT securities_pkey PRIMARY KEY (security_id),
    CONSTRAINT securities_ticker_key UNIQUE (ticker)
);

CREATE TABLE prices (
    security_id integer NOT NULL,
    price_date date NOT NULL,
    open numeric(12,4),
    high numeric(12,4),
    low numeric(12,4),
    close numeric(12,4),
    adj_close numeric(12,4),
    volume bigint,
    CONSTRAINT prices_pkey PRIMARY KEY (security_id, price_date)
);

CREATE TABLE users (
    user_id SERIAL,
    username character varying(100) NOT NULL,
    email character varying(255) NOT NULL,
    password_hash character varying(255) NOT NULL,
    created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT users_pkey PRIMARY KEY (user_id),
    CONSTRAINT users_email_key UNIQUE (email),
    CONSTRAINT users_username_key UNIQUE (username)
);

CREATE TABLE transactions (
    transaction_id SERIAL,
    user_id integer,
    security_id integer,
    action character varying(10) NOT NULL,
    shares integer NOT NULL,
    price numeric(12,2) NOT NULL,
    transaction_date date NOT NULL,
    CONSTRAINT transactions_pkey PRIMARY KEY (transaction_id)
);

CREATE TABLE watchlists (
    watchlist_id SERIAL,
    user_id integer,
    name character varying(100) NOT NULL,
    created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT watchlists_pkey PRIMARY KEY (watchlist_id)
);

CREATE TABLE watchlist_items (
    watchlist_id integer NOT NULL,
    security_id integer NOT NULL,
    CONSTRAINT watchlist_items_pkey PRIMARY KEY (watchlist_id, security_id)
);

-- ---------- Foreign keys (relationships) ----------
ALTER TABLE prices ADD CONSTRAINT prices_security_id_fkey FOREIGN KEY (security_id) REFERENCES securities(security_id) ON DELETE CASCADE;
ALTER TABLE transactions ADD CONSTRAINT transactions_security_id_fkey FOREIGN KEY (security_id) REFERENCES securities(security_id) ON DELETE CASCADE;
ALTER TABLE transactions ADD CONSTRAINT transactions_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
ALTER TABLE watchlists ADD CONSTRAINT watchlists_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE;
ALTER TABLE watchlist_items ADD CONSTRAINT watchlist_items_security_id_fkey FOREIGN KEY (security_id) REFERENCES securities(security_id) ON DELETE CASCADE;
ALTER TABLE watchlist_items ADD CONSTRAINT watchlist_items_watchlist_id_fkey FOREIGN KEY (watchlist_id) REFERENCES watchlists(watchlist_id) ON DELETE CASCADE;

-- ---------- Indexes ----------
CREATE INDEX idx_prices_sec_date ON prices USING btree (security_id, price_date);
CREATE INDEX idx_securities_ticker ON securities USING btree (ticker);

-- ---------- Functions ----------
CREATE OR REPLACE FUNCTION check_holding_never_negative(target_user_id integer, target_security_id integer)
 RETURNS void
 LANGUAGE plpgsql
AS $function$
DECLARE
    first_negative RECORD;
BEGIN
    SELECT trade_history.transaction_date, trade_history.running_shares
      INTO first_negative
      FROM (
          SELECT transaction_date,
                 SUM(CASE WHEN action = 'BUY' THEN shares ELSE -shares END)
                     OVER (ORDER BY transaction_date, transaction_id) AS running_shares
            FROM transactions
           WHERE user_id = target_user_id
             AND security_id = target_security_id
      ) AS trade_history
     WHERE trade_history.running_shares < 0
     ORDER BY trade_history.transaction_date
     LIMIT 1;

    IF FOUND THEN
        RAISE EXCEPTION
            'Not enough shares: this would leave you with % shares on %. You can''t sell more than you hold.',
            first_negative.running_shares, first_negative.transaction_date
            USING ERRCODE = 'check_violation';   -- psycopg2.errors.CheckViolation in Python
    END IF;
END;
$function$;

CREATE OR REPLACE FUNCTION prevent_negative_holdings()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
BEGIN
    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        PERFORM check_holding_never_negative(NEW.user_id, NEW.security_id);
    END IF;

    -- A DELETE removes a trade; an UPDATE may move a trade to another stock or user.
    -- Either way the OLD holding may now be short, so check it too.
    IF TG_OP = 'DELETE'
       OR (TG_OP = 'UPDATE' AND (OLD.user_id, OLD.security_id) IS DISTINCT FROM (NEW.user_id, NEW.security_id)) THEN
        PERFORM check_holding_never_negative(OLD.user_id, OLD.security_id);
    END IF;

    RETURN NULL;   -- AFTER trigger: return value is ignored
END;
$function$;

-- ---------- Triggers ----------
CREATE TRIGGER trg_prevent_negative_holdings AFTER INSERT OR DELETE OR UPDATE ON transactions FOR EACH ROW EXECUTE FUNCTION prevent_negative_holdings();

-- ---------- Views ----------
CREATE VIEW holdings_view AS
SELECT
    t.user_id,
    t.security_id,
    s.ticker,
    s.security_name,
    s.sector,
    SUM(CASE WHEN t.action = 'BUY'  THEN t.shares ELSE 0 END)          AS total_bought,
    SUM(CASE WHEN t.action = 'SELL' THEN t.shares ELSE 0 END)          AS total_sold,
    SUM(CASE WHEN t.action = 'BUY'  THEN t.shares ELSE -t.shares END)  AS net_shares,
    ROUND(
        SUM(CASE WHEN t.action = 'BUY' THEN t.shares * t.price END)
        / NULLIF(SUM(CASE WHEN t.action = 'BUY' THEN t.shares END), 0),
        2)                                                             AS avg_cost,
    ROUND(
        SUM(CASE WHEN t.action = 'BUY' THEN t.shares ELSE -t.shares END)
        * SUM(CASE WHEN t.action = 'BUY' THEN t.shares * t.price END)
        / NULLIF(SUM(CASE WHEN t.action = 'BUY' THEN t.shares END), 0),
        2)                                                             AS cost_basis,
    ROUND(
        SUM(CASE WHEN t.action = 'SELL' THEN t.shares * t.price ELSE 0 END)
        - SUM(CASE WHEN t.action = 'SELL' THEN t.shares ELSE 0 END)
          * SUM(CASE WHEN t.action = 'BUY' THEN t.shares * t.price END)
          / NULLIF(SUM(CASE WHEN t.action = 'BUY' THEN t.shares END), 0),
        2)                                                             AS realized_pl
FROM transactions t
JOIN securities s ON s.security_id = t.security_id
GROUP BY t.user_id, t.security_id, s.ticker, s.security_name, s.sector;

CREATE VIEW user_portfolio_holdings AS
SELECT user_id,
    security_id,
    sum(
        CASE
            WHEN action::text = 'BUY'::text THEN shares
            ELSE - shares
        END) AS net_shares,
    sum(
        CASE
            WHEN action::text = 'BUY'::text THEN shares::numeric * price
            ELSE 0::numeric
        END) / NULLIF(sum(
        CASE
            WHEN action::text = 'BUY'::text THEN shares
            ELSE 0
        END), 0)::numeric AS avg_cost
   FROM transactions
  GROUP BY user_id, security_id
 HAVING sum(
        CASE
            WHEN action::text = 'BUY'::text THEN shares
            ELSE - shares
        END) > 0;
