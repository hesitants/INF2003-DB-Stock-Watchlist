-- ============================================================================
-- holdings_view: what each user currently owns, calculated from their trades.
--
-- One row per (user, stock) the user has ever traded:
--   net_shares      = shares bought - shares sold
--   avg_cost        = average price paid per share (weighted by shares bought)
--   cost_basis      = net_shares x avg_cost (money tied up in the position)
--   total_bought / total_sold = share counts, for reference
--   realized_pl     = profit already locked in by selling:
--                     sale proceeds - (shares sold x avg_cost)
--                     e.g. BUY 10 @ $380, SELL 5 @ $410 -> 5 x ($410 - $380) = +$150
--
-- Cost method: weighted average cost of all purchases. With this method
-- realized_pl + unrealized P/L always equals the true total profit:
--   (sale proceeds + current market value) - (money spent on all buys)
--
-- Positions that are fully sold (net_shares = 0) stay in the view, so it can
-- also answer "what have I ever held?". The app filters them out with
--   WHERE net_shares > 0
--
-- Why a view: the holdings calculation lives in ONE place in the database.
-- The app, the sector summary and any manual SQL all read the same numbers
-- with a simple SELECT instead of repeating this GROUP BY.
--
-- Safe to re-run.
-- ============================================================================

DROP VIEW IF EXISTS holdings_view;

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
