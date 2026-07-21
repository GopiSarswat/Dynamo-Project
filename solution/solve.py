import json
import hashlib
from pathlib import Path
import pandas as pd

def solve():
    ledger = pd.read_csv("/app/data/ledger.csv", keep_default_na=False)
    fx = pd.read_csv("/app/data/fx_rates.csv", parse_dates=["date"])
    
    if not ledger.empty:
        ledger["effective_date"] = pd.to_datetime(ledger["effective_date"])
        ledger = ledger[~ledger["effective_date"].dt.dayofweek.isin([5, 6])]
        ledger = ledger.reset_index(names="input_order")
        ledger = ledger.sort_values(["transaction_id", "revision_sequence", "input_order"])
        clean = ledger.drop_duplicates("transaction_id", keep="last").set_index("transaction_id", drop=False)
    else:
        clean = pd.DataFrame()
        
    accepted, orphans, cycles = [], [], []
    signs, root_dates = {}, {}
    
    for tx_id in clean.index:
        seen = set()
        curr = tx_id
        hops = 0
        failure = None
        while pd.notna(clean.at[curr, "reversal_reference_id"]) and str(clean.at[curr, "reversal_reference_id"]).strip() != "":
            if curr in seen:
                failure = "cycle"
                break
            seen.add(curr)
            ref = clean.at[curr, "reversal_reference_id"]
            if ref not in clean.index:
                failure = "orphan"
                break
            curr = ref
            hops += 1
            
        if failure == "cycle": cycles.append(tx_id)
        elif failure == "orphan": orphans.append(tx_id)
        else:
            accepted.append(tx_id)
            signs[tx_id] = -1 if hops % 2 != 0 else 1
            root_dates[tx_id] = clean.at[curr, "effective_date"]
            
    events = clean.loc[accepted].copy() if not clean.empty else pd.DataFrame()
    if not events.empty:
        events["sign"] = events["transaction_id"].map(signs)
        events["root_date"] = events["transaction_id"].map(root_dates)
        start = events["effective_date"].min().replace(day=1)
        end = events["effective_date"].max() + pd.offsets.MonthEnd(0)
    else:
        start, end = pd.Timestamp("2024-01-01"), pd.Timestamp("2024-01-31")
        
    report_calendar = pd.date_range(start, end, freq="D")
    fx_calendar = pd.date_range(start, end + pd.Timedelta(days=5), freq="D")
    
    fx = fx.reset_index(names="input_order")
    fx = fx.sort_values(["currency", "date", "quote_sequence", "input_order"])
    fx = fx.drop_duplicates(["currency", "date"], keep="last")
    
    rate_frames = []
    for curr, grp in fx.groupby("currency"):
        rates = grp.set_index("date")[["rate_to_EUR", "EUR_to_USD"]].reindex(fx_calendar).interpolate(method="time").bfill().ffill()
        rates["currency"] = curr
        rate_frames.append(rates.reset_index(names="fx_date"))
    rates_df = pd.concat(rate_frames, ignore_index=True) if rate_frames else pd.DataFrame(columns=["fx_date", "currency", "rate_to_EUR", "EUR_to_USD"])
    
    if events.empty:
        merged = pd.DataFrame(columns=["effective_date", "usd", "transaction_id"])
        daily = pd.Series(0.0, index=report_calendar)
        checksum_str = "DYNAMONONE"
    else:
        lags = {"USD": 0, "CAD": 1, "EUR": 2, "GBP": 2, "JPY": 2}
        events["lag"] = events["currency"].map(lags).fillna(0)
        events["settlement_date"] = events["root_date"] + pd.to_timedelta(events["lag"], unit="D")
        
        merged = events.merge(rates_df, left_on=["settlement_date", "currency"], right_on=["fx_date", "currency"], how="left")
        merged["usd"] = merged["amount"] * merged["sign"] * merged["rate_to_EUR"] * merged["EUR_to_USD"]
        daily_base = merged.groupby("effective_date")["usd"].sum().reindex(report_calendar, fill_value=0.0)
        
        capped_values = []
        for month, group in daily_base.groupby(daily_base.index.to_period("M")):
            cum = 0.0
            cap_hit = False
            for date, val in group.items():
                if cap_hit:
                    capped_values.append(0.0)
                else:
                    if cum + val > 10000.0:
                        capped_values.append(10000.0 - cum)
                        cum = 10000.0
                        cap_hit = True
                    else:
                        capped_values.append(val)
                        cum += val
        daily = pd.Series(capped_values, index=report_calendar)
        
        merged["abs_usd"] = merged["usd"].abs()
        top_tx = merged.sort_values(["abs_usd", "transaction_id"], ascending=[False, True]).iloc[0]["transaction_id"]
        checksum_str = f"DYNAMO{top_tx}"
        
    x, y, measure = [], [], []
    for d, val in daily.items():
        x.append(d.strftime("%Y-%m-%d")); y.append(float(val)); measure.append("relative")
        if d.is_month_end:
            x.append(d.strftime("EOM %Y-%m")); y.append(0.0); measure.append("total")
            
    spec = {
        "DYNAMO_REPORT": {
            "data": [{"type": "waterfall", "x": x, "y": y, "measure": measure}],
            "layout": {}
        }
    }
    Path("/app/dashboard_spec.json").write_text(json.dumps(spec))
    
    monthly = daily.resample("ME").sum()
    monthly_list = [{"month": k.strftime("%Y-%m"), "net_usd": float(v)} for k, v in monthly.items()]
    md5 = hashlib.md5(checksum_str.encode()).hexdigest()
    
    audit = {
        "accepted_transaction_count": len(accepted),
        "dropped_orphan_transaction_ids": sorted(orphans),
        "dropped_cycle_transaction_ids": sorted(cycles),
        "monthly_net_usd": monthly_list,
        "checksum": md5
    }
    Path("/app/reconciliation_audit.json").write_text(json.dumps(audit))

if __name__ == "__main__":
    solve()
