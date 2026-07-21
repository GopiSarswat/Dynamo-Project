"""Independent verifier for the financial waterfall reconciliation task."""
import os
import json
import hashlib
from pathlib import Path
import pandas as pd
import pytest

TESTS_DIR = Path(__file__).parent
LEDGER_PATH = TESTS_DIR / "ledger.csv"
FX_PATH = TESTS_DIR / "fx_rates.csv"
DASHBOARD = Path("/app/dashboard_spec.json")
AUDIT = Path("/app/reconciliation_audit.json")

def expected_outputs():
    ledger = pd.read_csv(LEDGER_PATH, keep_default_na=False)
    fx = pd.read_csv(FX_PATH, parse_dates=["date"])
    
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
            
    monthly = daily.resample("ME").sum()
    monthly_list = [{"month": k.strftime("%Y-%m"), "net_usd": float(v)} for k, v in monthly.items()]
    md5 = hashlib.md5(checksum_str.encode()).hexdigest()
    
    return (x, y, measure), {
        "accepted_transaction_count": len(accepted),
        "dropped_orphan_transaction_ids": sorted(orphans),
        "dropped_cycle_transaction_ids": sorted(cycles),
        "monthly_net_usd": monthly_list,
        "checksum": md5
    }

def load_json(path):
    assert path.exists(), f"{path.name} not found"
    assert not path.is_symlink(), f"{path.name} must not be a symlink"
    assert os.path.realpath(path).startswith("/app/"), "output must remain under /app"
    return json.loads(path.read_text(encoding="utf-8"))

def test_dashboard_wrapper():
    """Ensures the dashboard spec is correctly nested under DYNAMO_REPORT."""
    spec = load_json(DASHBOARD)
    assert "DYNAMO_REPORT" in spec
    assert "data" in spec["DYNAMO_REPORT"]
    assert "layout" in spec["DYNAMO_REPORT"]

def test_waterfall_trace_type():
    """Ensures the Plotly trace type is defined as 'waterfall'."""
    spec = load_json(DASHBOARD)
    trace = spec["DYNAMO_REPORT"]["data"][0]
    assert trace.get("type") == "waterfall"

def test_waterfall_x_axis():
    """Validates continuous calendar dates and EOM marker injection."""
    spec = load_json(DASHBOARD)
    trace = spec["DYNAMO_REPORT"]["data"][0]
    (ex_x, _, _), _ = expected_outputs()
    assert trace["x"] == ex_x

def test_waterfall_measure():
    """Validates relative and total measure types."""
    spec = load_json(DASHBOARD)
    trace = spec["DYNAMO_REPORT"]["data"][0]
    (_, _, ex_m), _ = expected_outputs()
    assert trace["measure"] == ex_m

def test_waterfall_y_values():
    """Validates the daily net USD changes subject to the monthly budget cap."""
    spec = load_json(DASHBOARD)
    trace = spec["DYNAMO_REPORT"]["data"][0]
    (_, ex_y, _), _ = expected_outputs()
    assert trace["y"] == pytest.approx(ex_y, rel=1e-10, abs=1e-8)

def test_audit_counts():
    """Checks the integer count of accepted transactions."""
    audit = load_json(AUDIT)
    _, ex_audit = expected_outputs()
    assert audit["accepted_transaction_count"] == ex_audit["accepted_transaction_count"]

def test_audit_checksum():
    """Checks the MD5 checksum."""
    audit = load_json(AUDIT)
    _, ex_audit = expected_outputs()
    assert audit["checksum"] == ex_audit["checksum"]

def test_audit_orphans_and_cycles():
    """Verifies the lists of dropped orphan and cycle transaction IDs."""
    audit = load_json(AUDIT)
    _, ex_audit = expected_outputs()
    assert audit["dropped_orphan_transaction_ids"] == ex_audit["dropped_orphan_transaction_ids"]
    assert audit["dropped_cycle_transaction_ids"] == ex_audit["dropped_cycle_transaction_ids"]

def test_audit_monthly_net_usd():
    """Verifies the monthly net USD aggregation with floating point tolerances."""
    audit = load_json(AUDIT)
    _, ex_audit = expected_outputs()
    assert len(audit["monthly_net_usd"]) == len(ex_audit["monthly_net_usd"])
    for a, e in zip(audit["monthly_net_usd"], ex_audit["monthly_net_usd"]):
        assert a["month"] == e["month"]
        assert a["net_usd"] == pytest.approx(e["net_usd"], rel=1e-10, abs=1e-8)
