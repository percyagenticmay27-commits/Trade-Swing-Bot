"""Per-symbol daily evidence quarantine shared by scoring and paper execution."""
from __future__ import annotations
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

POLICY = "PER_SYMBOL_CONTINUE_V1"

def entry_data_block(root: Path, *symbols: str) -> dict | None:
    """Reject only affected dependencies; never authorize a score or a fill."""
    path = Path(root) / "results/market_data_refresh_status.json"
    if not path.exists():
        return None  # Standalone research/test callers have no operational preflight.
    try:
        report = json.loads(path.read_text())
        if report.get("symbol_isolation_policy") != POLICY:
            return None  # Compatibility for pre-isolation callers.
        acquired = datetime.fromisoformat(report["generated_at_utc"].replace("Z", "+00:00"))
        age = datetime.now(timezone.utc) - acquired
        if acquired.tzinfo is None or age < timedelta(minutes=-1) or age > timedelta(hours=24):
            return {"reason_code": "STALE_PREFLIGHT", "symbol": None}
        required = set(report["required_symbols"])
        eligible = set(report["eligible_symbols"])
        for symbol in dict.fromkeys(symbols):
            if symbol in required and symbol not in eligible:
                return next((dict(e) for e in report["events"] if e["symbol"] == symbol),
                            {"reason_code": "MISSING_HISTORY", "symbol": symbol})
        intraday_path = Path(root) / "results/intraday_market_data_refresh_status.json"
        if intraday_path.exists():
            intraday = json.loads(intraday_path.read_text())
            rows = {row["symbol"]: row for row in intraday.get("symbols", [])}
            for symbol in dict.fromkeys(symbols):
                row = rows.get(symbol)
                if row and row.get("status") != "AVAILABLE":
                    return {"reason_code": "INTRADAY_REFRESH_ERROR", "symbol": symbol,
                            "detail": row.get("error")}
    except (OSError, ValueError, TypeError, KeyError) as exc:
        return {"reason_code": "INVALID_PREFLIGHT", "symbol": None, "detail": str(exc)}
    return None
