-- ============================================================================
-- Oversell trigger: a user can never hold negative shares of a stock.
--
-- Fires AFTER every INSERT, UPDATE or DELETE on transactions.
-- It replays that user's trades for that stock in date order (window function)
-- and, if the running share count ever drops below 0, raises an error.
-- The error cancels the whole statement, so the bad change is never saved.
--
-- Why replay the whole history instead of just checking today's total?
--   Trades can be back-dated or edited. Example: BUY 10 (Jan), SELL 8 (Mar).
--   Deleting the January BUY leaves a March SELL of shares you never had,
--   even though "today's total" looks like a simple -8.
--
-- Safe to re-run: CREATE OR REPLACE / DROP TRIGGER IF EXISTS.
-- ============================================================================

-- 1. Check one user's holding of one stock across their whole trade history
CREATE OR REPLACE FUNCTION check_holding_never_negative(
    target_user_id     INT,
    target_security_id INT
) RETURNS VOID
LANGUAGE plpgsql AS $$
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
$$;

-- 2. Trigger function: work out which holding(s) the change touched, then check them
CREATE OR REPLACE FUNCTION prevent_negative_holdings()
RETURNS TRIGGER
LANGUAGE plpgsql AS $$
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
$$;

-- 3. Attach it to the transactions table
DROP TRIGGER IF EXISTS trg_prevent_negative_holdings ON transactions;

CREATE TRIGGER trg_prevent_negative_holdings
AFTER INSERT OR UPDATE OR DELETE ON transactions
FOR EACH ROW
EXECUTE FUNCTION prevent_negative_holdings();
