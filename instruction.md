# Financial Waterfall Reconciliation

The financial reporting team needs a point-in-time revenue waterfall chart and a reconciliation audit.
Create `/app/solve.py`. It must read `/app/data/ledger.csv` and `/app/data/fx_rates.csv`, then write `/app/dashboard_spec.json` and `/app/reconciliation_audit.json`.

The ledger has `transaction_id`, `effective_date` (YYYY-MM-DD), `currency`, `amount`, `revision_sequence`, and `reversal_reference_id`. The FX file has `date` (YYYY-MM-DD), `currency`, `rate_to_EUR`, `EUR_to_USD`, and `quote_sequence`. Treat an empty `reversal_reference_id` as no reference.

## Data Processing Rules
1. **Weekend Drop**: Remove any ledger row where `effective_date` falls on a Saturday or Sunday before any other processing.
2. **Revision**: If multiple revisions exist for a `transaction_id`, retain only the one with the highest `revision_sequence`. If tied, retain the one appearing later in the CSV.
3. **Reversals**: A retained row with no reference is an original event. A retained row referencing another retained transaction is a reversal. Its sign is negative for one hop, positive for two hops, negative for three hops, etc.
4. **Orphans/Cycles**: Drop a retained row if following its reference chain reaches a missing `transaction_id` or a cycle. Classify as `"orphan"` for missing ID and `"cycle"` for cycle.
5. **FX**: Before interpolation, for each `(date, currency)` retain the FX row with the greatest `quote_sequence`. If tied, retain the later row. Reindex FX to a daily calendar running from the first day of the month of the earliest accepted transaction to the last day of the month of the latest accepted transaction. Extend this FX calendar by exactly 5 days to accommodate settlement lags. Interpolate using the time method, then backward-fill and forward-fill gaps.
6. **Historical FX & Settlement Lag**: FX conversion occurs on the settlement date. The lag is 0 days for USD, 1 day for CAD, and 2 days for EUR, GBP, and JPY. Any reversal must use the settlement date calculated from the *root original transaction's* effective date to fetch the FX rate. Original events use their own effective date.
7. **Convert**: For each accepted row, compute base USD: `amount * sign * rate_to_EUR * EUR_to_USD`. Aggregate these daily USD values by the transaction's *own* `effective_date` over the standard reporting calendar (without the 5-day extension). Calendar days with no transactions have 0.0 change.
8. **Monthly Budget Ceiling**: For each calendar month, the cumulative net USD cannot exceed `10000.0`. Traverse the daily net USD chronologically within each month. If adding a day's net USD causes the month's running total to exceed `10000.0`, reduce that day's value so the running total equals exactly `10000.0`. Force all subsequent daily net USD values for the rest of that month to `0.0`. (Negative daily values before the cap is reached decrease the running total normally).

## Visualization Rules
Write `/app/dashboard_spec.json`.
- Nest the entire spec under a single root key `"DYNAMO_REPORT"`. Inside it, provide `"data"` and `"layout"`.
- Trace `type: "waterfall"`.
- `x`: continuous calendar dates + `"EOM YYYY-MM"` markers immediately after the last day of each month.
- `y`: capped daily net USD changes (EOM markers are 0.0).
- `measure`: `"relative"` for days, `"total"` for EOM.

## Reconciliation Audit
Write `/app/reconciliation_audit.json` with exactly these keys:
- `accepted_transaction_count`: integer count of retained, non-dropped rows.
- `dropped_orphan_transaction_ids`: list of strings, sorted alphabetically.
- `dropped_cycle_transaction_ids`: list of strings, sorted alphabetically.
- `monthly_net_usd`: list of `{"month": "YYYY-MM", "net_usd": float}` (using the final capped USD values).
- `checksum`: An MD5 hash of the string `"DYNAMO"` concatenated with the `transaction_id` of the single accepted transaction with the highest absolute base USD value (calculated *before* the monthly cap is applied). If tied, sort IDs alphabetically. If no transactions, hash `"DYNAMONONE"`.
