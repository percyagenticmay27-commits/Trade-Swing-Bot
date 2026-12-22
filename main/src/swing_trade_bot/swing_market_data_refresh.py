"""Swing-owned market data refresh for the paper-only daily cycle."""
from __future__ import annotations

from dataclasses import asdict
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .config import StrategyConfig
from .data_download import DownloadRun, build_historical_data
from .data_tools import SymbolValidation, format_validation_summary, validate_data_directory
from .symbol_data_isolation import POLICY
from .market_symbol_mapping import get_market_symbol_mapping, required_signal_symbols
from .swing_local_filesystem_integration import atomic_write_json

STRATEGY_ID = "SWING-001"
MODULE_VERSION = "1.1.0"


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def build_market_data_refresh_status(
    run: DownloadRun,
    *,
    generated_at_utc: str | None = None,
    trade_symbols: tuple[str, ...] | None = None,
    required_symbols: tuple[str, ...] | None = None,
    validations: list[SymbolValidation] | None = None,
) -> dict[str, Any]:
    """Build canonical Swing-owned market-data status evidence."""
    summaries = [asdict(summary) for summary in run.summaries]
    for row in summaries:
        for field in ("start_date", "end_date"):
            value = row.get(field)
            row[field] = value.isoformat() if value is not None else None

    required = set(required_symbols) if required_symbols is not None else {r.symbol for r in run.summaries}
    failures = {r.symbol for r in run.summaries if r.error is not None or r.is_stale}
    validation_by_symbol = {v.symbol: v for v in (validations or [])}
    for row in summaries:
        v = validation_by_symbol.get(row["symbol"])
        codes = []
        detail = []
        if row.get("error"):
            codes.append("SYMBOL_REFRESH_ERROR")
            detail.append(row["error"])
        if row.get("is_stale"):
            codes.append("STALE_HISTORY")
        if v is not None:
            detail.extend(v.invalid_rows)
            if not v.exists:
                codes.append("MISSING_HISTORY")
            elif not v.is_valid:
                if v.row_count < v.required_bars and not any(x.startswith("VALIDATION_ERROR") for x in v.invalid_rows):
                    codes.append("TOO_FEW_BARS")
                if any(not x.startswith("file: expected at least") for x in v.invalid_rows):
                    codes.append("INVALID_HISTORY")
            row.update(required_bars=v.required_bars, actual_bars=v.row_count)
        if validations is not None and v is None and row["symbol"] in required:
            codes.append("MISSING_VALIDATION")
            detail.append("No per-symbol validation result was returned")
        row.update(reason_codes=codes, reason_code=codes[0] if codes else None,
                   validation_errors=detail, entry_eligible=not codes)
        if codes:
            failures.add(row["symbol"])
    # Missing validation or acquisition evidence cannot authorize a required input.
    if validations is not None:
        failures.update(required - set(validation_by_symbol))
    failed_symbols = sorted(failures & required)
    failed_symbols += sorted(required - {r.symbol for r in run.summaries})
    stale_symbols = [r.symbol for r in run.summaries if r.is_stale and r.symbol in required]
    diagnostic_failures = sorted(failures - required)
    eligible = sorted(required - set(failed_symbols))
    isolated = validations is not None
    status = ("PARTIAL" if isolated and eligible and failed_symbols else
              "AVAILABLE" if not failed_symbols and (run.validation_ok or isolated) else "BLOCKED")
    events = []
    for symbol in failed_symbols:
        row = next((s for s in summaries if s["symbol"] == symbol), {})
        codes = row.get("reason_codes") or ["MISSING_HISTORY"]
        events.append({"symbol": symbol, "reason_code": codes[0], "reason_codes": codes,
            "actual_bars": row.get("actual_bars", row.get("rows")),
            "required_bars": row.get("required_bars"),
            "detail": row.get("validation_errors", []),
            "action": "SKIP_NEW_ENTRIES_CONTINUE_OTHER_SYMBOLS",
            "retry_policy": "REVALIDATE_NEXT_CYCLE"})
    configured_trade_symbols = trade_symbols or StrategyConfig().symbols
    mappings = []
    for symbol in configured_trade_symbols:
        mapping = get_market_symbol_mapping(symbol)
        mappings.append(
            {
                "trade_symbol": mapping.trade_symbol,
                "valuation_symbol": mapping.valuation_symbol,
                "signal_symbol": mapping.signal_symbol,
                "earnings_symbol": mapping.earnings_symbol,
                "signal_mapping_status": "CONFIGURED" if mapping.signal_symbol else "ETF_NATIVE_REQUIRED",
            }
        )

    warnings = []
    if stale_symbols:
        warnings.append("Stale history is quarantined for affected symbols; other symbols continue.")
    if failed_symbols:
        warnings.append("Affected symbols are entry-ineligible; inspect structured reason codes. Other symbols continue.")

    return {
        "schema_version": "1.1",
        "module_version": MODULE_VERSION,
        "strategy_id": STRATEGY_ID,
        "generated_at_utc": generated_at_utc or _utc_now(),
        "status": status,
        "market_data_dependent_publication_allowed": status in {"AVAILABLE", "PARTIAL"},
        "cycle_continuation_allowed": isolated or status == "AVAILABLE",
        "symbol_isolation_policy": POLICY if isolated else None,
        "eligible_symbols": eligible,
        "events": events,
        "data_owner": "SWING-001",
        "data_root": "data",
        "validation_ok": run.validation_ok,
        "required_symbols": sorted(required),
        "requirement_policy": "ENABLED_DIRECT_PRIMARIES_HELD_POSITIONS_AND_BENCHMARKS" if required_symbols is not None else "ALL_REQUESTED_SYMBOLS",
        "nonblocking_failed_symbols": diagnostic_failures,
        "nonblocking_failure_policy": "DIAGNOSTIC_ONLY_NO_ENTRY_AUTHORITY",
        "failed_symbols": failed_symbols,
        "stale_symbols": stale_symbols,
        "symbols": summaries,
        "symbol_mappings": mappings,
        "validation_summary": run.validation_summary,
        "warnings": warnings,
        "paper_trade_mode": True,
        "advisory_only": True,
        "live_trading_enabled": False,
        "broker_execution_enabled": False,
        "order_placement_enabled": False,
        "capital_movement_enabled": False,
        "direct_ai_cio_database_writes": False,
        "robinhood_market_data_enabled": False,
    }


def latest_completed_session(now: datetime | None = None):
    """Use the NYSE calendar for holidays, weekends and shortened sessions."""
    import exchange_calendars as xc
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("AWARE_MARKET_TIME_REQUIRED")
    calendar = xc.get_calendar("XNYS")
    local_day = current.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    session = calendar.date_to_session(local_day, direction="previous")
    if calendar.session_close(session).to_pydatetime() > current:
        session = calendar.previous_session(session)
    return session.date()


def required_operational_symbols(root: Path, legacy: tuple[str, ...]) -> tuple[str, ...]:
    """The current registry owns operational requirements, not a legacy universe."""
    registry = root / "configs/frozen_strategy_assignments.json"
    if not registry.exists():
        return legacy
    from .frozen_strategy_assignment_registry import load_frozen_symbol_stacks
    stacks = load_frozen_symbol_stacks(registry)
    active = [stack for stack in stacks if stack.primary.enabled]
    if not active:
        raise ValueError("NO_ENABLED_DIRECT_PRIMARY_STRATEGIES")
    symbols = {"SPY", "QQQ", *(stack.primary.signal_symbol for stack in active)}
    # Held vehicles need current marks even if their strategy was later disabled.
    held_path = root / "results/paper_ledger/open_positions.json"
    if held_path.exists():
        held = json.loads(held_path.read_text())
        if held.get("paper_trade_mode") is not True or not isinstance(held.get("positions"), list):
            raise ValueError("INVALID_PAPER_POSITION_REQUIREMENTS")
        for row in held["positions"]:
            symbol = str(row.get("symbol") or row.get("vehicle_symbol") or "").strip().upper()
            if not symbol:
                raise ValueError("HELD_POSITION_SYMBOL_REQUIRED")
            symbols.add(symbol)
            symbols.update(stack.primary.signal_symbol for stack in stacks if stack.symbol == symbol)
    return tuple(sorted(symbols))


def refresh_swing_market_data(
    repository_root: str | Path = ".",
    *,
    years: int = 5,
) -> int:
    """Refresh required Swing technical evidence and publish canonical status.

    Single-stock leveraged ETFs with verified mappings use their underlying only
    for technical-signal history. The traded ETF remains the valuation/security
    identity elsewhere. No Robinhood account/auth/order access is introduced.
    """
    root = Path(repository_root).resolve()
    trade_symbols = StrategyConfig().symbols
    legacy_symbols = required_signal_symbols(trade_symbols)
    required_symbols = required_operational_symbols(root, legacy_symbols)
    signal_symbols = tuple(dict.fromkeys((*legacy_symbols, *required_symbols)))
    now_et = datetime.now(ZoneInfo("America/New_York"))
    completed_through = latest_completed_session(now_et)
    raw_run = build_historical_data(
        root / "data",
        years=years,
        refresh=False,
        symbols=signal_symbols,
        max_cache_age_days=1,
        completed_through=completed_through,
    )
    validations = validate_data_directory(root / "data", symbols=required_symbols)
    run = DownloadRun(
        summaries=raw_run.summaries,
        validation_summary=format_validation_summary(validations),
        validation_ok=all(result.is_valid for result in validations),
    )
    payload = build_market_data_refresh_status(run, trade_symbols=trade_symbols, required_symbols=required_symbols, validations=validations)
    payload["daily_bar_policy"] = "COMPLETED_RTH_DAILY_ONLY"
    payload["completed_daily_through"] = completed_through.isoformat()
    atomic_write_json(payload, root / "results" / "market_data_refresh_status.json")
    return 0 if payload["cycle_continuation_allowed"] else 2
