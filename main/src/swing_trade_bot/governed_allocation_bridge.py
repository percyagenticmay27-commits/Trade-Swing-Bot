"""Bridge forward Primary confidence and committee eligibility into allocation.

The bridge is paper-only and fail-closed. It refreshes confidence from completed
current-Primary paper trades, rebuilds current committee allocation eligibility,
and passes only symbols that are both committee-eligible and backed by explicit
forward-confidence rows to the existing portfolio allocation engine.
"""
from __future__ import annotations
from .allocation_candidates import allocation_candidate_rows

import csv
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Mapping

from .committee_allocation_eligibility import build_and_write_committee_allocation_eligibility
from .confidence_engine import build_confidence_report
from .frozen_primary_confidence_adapter import build_and_write_forward_primary_confidence_metrics
from .frozen_strategy_assignment_registry import ensure_default_frozen_stack
from .portfolio_allocation_engine import build_portfolio_allocation_report

PAPER_TRADE_MODE = True
FORWARD_POLICY_VERSION = "FORWARD_PRIMARY_V1"


def refresh_forward_confidence_and_governed_allocation(
    *,
    results_dir: Path = Path("results"),
    ledger_dir: Path = Path("results/paper_ledger"),
    data_dir: Path = Path("data"),
    config_path: Path = Path("configs/frozen_strategy_assignments.json"),
    strategy_recommendations_path: Path = Path("results/strategy_recommendations.csv"),
    paper_trade_mode: bool = True,
) -> dict[str, Any]:
    if not paper_trade_mode:
        raise ValueError("Governed allocation bridge requires paper_trade_mode=True")
    results_dir = Path(results_dir)
    ledger_dir = Path(ledger_dir)
    config_path = Path(config_path)
    watchlist_path = results_dir / "watchlist_report.json"
    closed_positions_path = ledger_dir / "closed_positions.json"
    if not closed_positions_path.is_file():
        raise FileNotFoundError(closed_positions_path)
    if not watchlist_path.is_file():
        raise FileNotFoundError(watchlist_path)
    if not strategy_recommendations_path.is_file():
        raise FileNotFoundError(strategy_recommendations_path)
    if not config_path.is_file():
        raise FileNotFoundError(config_path)

    eligibility_path = results_dir / "committee_allocation_eligibility.json"
    eligibility = build_and_write_committee_allocation_eligibility(
        results_dir,
        eligibility_path,
        paper_trade_mode=True,
    )
    eligible = {str(value).strip().upper() for value in eligibility.get("eligible_symbols", [])}

    vehicle_by_underlying = _watchlist_vehicle_by_underlying(
        watchlist_path,
        additional_candidate_path=results_dir / "sgov_candidate_report.json",
    )
    existing_primaries = _frozen_primary_by_signal(config_path)
    default_created: list[str] = []
    for symbol in sorted(eligible - set(existing_primaries)):
        vehicle = vehicle_by_underlying.get(symbol)
        if not vehicle:
            continue
        if ensure_default_frozen_stack(signal_symbol=symbol, vehicle_symbol=vehicle, path=config_path):
            default_created.append(symbol)

    metrics_csv = results_dir / "frozen_primary_confidence_metrics.csv"
    metrics_json = results_dir / "frozen_primary_confidence_metrics.json"
    metrics = build_and_write_forward_primary_confidence_metrics(
        closed_positions_path=closed_positions_path,
        config_path=config_path,
        watchlist_path=watchlist_path,
        metrics_csv_path=metrics_csv,
        provenance_json_path=metrics_json,
    )

    confidence_path = results_dir / "confidence_report.json"
    starting = _prior_forward_confidence(confidence_path)
    candidate_symbols = [row.symbol for row in metrics]
    confidence_rows = build_confidence_report(
        metrics_csv,
        Path(data_dir),
        output_dir=results_dir,
        starting_confidence=starting,
        candidate_symbols=candidate_symbols,
        paper_trade_mode=True,
    )
    confidence_symbols = {row.symbol for row in confidence_rows}
    frozen_primaries = _frozen_primary_by_signal(config_path)
    active_default_stacks = _active_default_strategy_stacks(config_path)
    primary_symbols = set(frozen_primaries)
    missing_primary = sorted(eligible - primary_symbols)
    governed_symbols = sorted(eligible & confidence_symbols & primary_symbols)
    missing_confidence = sorted((eligible & primary_symbols) - confidence_symbols)

    with _filtered_inputs(
        results_dir=results_dir,
        watchlist_path=watchlist_path,
        confidence_csv=results_dir / "confidence_report.csv",
        strategy_path=Path(strategy_recommendations_path),
        symbols=set(governed_symbols),
        frozen_primaries=frozen_primaries,
    ) as filtered:
        report = build_portfolio_allocation_report(
            confidence_path=filtered["confidence"],
            watchlist_path=filtered["watchlist"],
            strategy_recommendations_path=filtered["strategy"],
            output_dir=results_dir,
            paper_trade_mode=True,
        )

    return {
        "schema_version": "1.0",
        "strategy_id": "SWING-001",
        "paper_trade_mode": True,
        "confidence_policy_version": FORWARD_POLICY_VERSION,
        "eligible_symbols": sorted(eligible),
        "default_strategy_stacks_created": default_created,
        "active_default_strategy_stacks": active_default_stacks,
        "forward_confidence_symbols": sorted(confidence_symbols),
        "governed_allocation_symbols": governed_symbols,
        "eligible_symbols_missing_forward_confidence": missing_confidence,
        "eligible_symbols_missing_frozen_primary": missing_primary,
        "allocation_row_count": len(report.rows),
        "sgov_allocation": report.sgov_allocation,
        "allocation_bypass_allowed": False,
        "allocation_strategy_authority": "CURRENT_FROZEN_PRIMARY",
    }



def _watchlist_vehicle_by_underlying(
    path: Path,
    *,
    additional_candidate_path: Path | None = None,
) -> dict[str, str]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = payload.get("rows") if isinstance(payload, Mapping) else None
    if not isinstance(rows, list):
        raise ValueError("watchlist_report.json must contain rows list")
    candidate_rows = allocation_candidate_rows(path.parent, path)
    parked: dict[str, str] = {}
    if additional_candidate_path is not None and additional_candidate_path.is_file():
        additional = json.loads(additional_candidate_path.read_text(encoding="utf-8"))
        if not isinstance(additional, Mapping) or additional.get("paper_trade_mode") is not True:
            raise ValueError("SGOV candidate report must be a paper-only object")
        raw_additional = additional.get("rows")
        if not isinstance(raw_additional, list):
            raise ValueError("sgov_candidate_report.json must contain rows list")
        for row in raw_additional:
            if not isinstance(row, Mapping) or row.get("has_prior_governed_funding") is not True:
                continue
            underlying = str(row.get("underlying_symbol", "")).strip().upper()
            vehicle = str(row.get("leveraged_symbol", "")).strip().upper()
            if not underlying or not vehicle:
                continue
            prior = parked.get(underlying)
            if prior and prior != vehicle:
                raise ValueError(f"multiple funded SGOV vehicles for {underlying}: {prior}, {vehicle}")
            parked[underlying] = vehicle
    output: dict[str, str] = {}
    for row in candidate_rows:
        if not isinstance(row, Mapping):
            continue
        underlying = str(row.get("underlying_symbol", "")).strip().upper()
        vehicle = str(row.get("leveraged_symbol", "")).strip().upper()
        if not underlying or not vehicle:
            continue
        if underlying in parked:
            continue
        prior = output.get(underlying)
        if prior and prior != vehicle:
            raise ValueError(f"ambiguous watchlist vehicle mapping for {underlying}: {prior}, {vehicle}")
        output[underlying] = vehicle
    output.update(parked)
    return output


def _active_default_strategy_stacks(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    symbol_rows = payload.get("symbols") if isinstance(payload, Mapping) else None
    strategy_rows = payload.get("strategies") if isinstance(payload, Mapping) else None
    if not isinstance(symbol_rows, list) or not isinstance(strategy_rows, list):
        raise ValueError("frozen strategy assignment config must contain symbols and strategies lists")
    strategies = {
        str(row.get("strategy_id", "")).strip().upper(): row
        for row in strategy_rows
        if isinstance(row, Mapping) and str(row.get("strategy_id", "")).strip()
    }
    active: list[dict[str, Any]] = []
    for row in symbol_rows:
        if not isinstance(row, Mapping):
            continue
        if str(row.get("research_status", "")).strip().upper() != "SYSTEM_DEFAULT_FALLBACK":
            continue
        vehicle = str(row.get("symbol", "")).strip().upper()
        primary_id = str(row.get("primary_strategy_id", "")).strip().upper()
        shadow_ids_raw = row.get("shadow_strategy_ids", [])
        if not vehicle or not primary_id or not isinstance(shadow_ids_raw, list):
            raise ValueError("default strategy stack is incomplete")
        primary = strategies.get(primary_id)
        if not isinstance(primary, Mapping):
            raise ValueError(f"default Primary strategy row missing: {primary_id}")
        shadow_ids = [str(value).strip().upper() for value in shadow_ids_raw]
        if any(strategy_id not in strategies for strategy_id in shadow_ids):
            raise ValueError(f"default Shadow strategy row missing for {vehicle}")
        active.append({
            "signal_symbol": str(primary.get("signal_symbol", "")).strip().upper(),
            "vehicle_symbol": vehicle,
            "primary_strategy_id": primary_id,
            "shadow_strategy_ids": shadow_ids,
        })
    return sorted(active, key=lambda row: (row["signal_symbol"], row["vehicle_symbol"]))


def _prior_forward_confidence(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, Mapping) or payload.get("confidence_policy_version") != FORWARD_POLICY_VERSION:
        return {}
    raw = payload.get("rows")
    if not isinstance(raw, list):
        return {}
    output: dict[str, str] = {}
    for row in raw:
        if not isinstance(row, Mapping):
            continue
        symbol = str(row.get("symbol", "")).strip().upper()
        confidence = str(row.get("confidence", "")).strip().upper()
        if symbol and confidence in {"LOW", "MEDIUM", "HIGH", "WATCHLIST"}:
            output[symbol] = confidence
    return output


def _frozen_primary_by_signal(config_path: Path) -> dict[str, str]:
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    strategies = payload.get("strategies") if isinstance(payload, Mapping) else None
    if not isinstance(strategies, list):
        raise ValueError("frozen strategy assignment config must contain strategies list")
    output: dict[str, str] = {}
    for row in strategies:
        if not isinstance(row, Mapping):
            continue
        if str(row.get("assignment_mode", "")).strip().upper() != "DIRECT":
            continue
        if row.get("enabled") is False:
            continue
        signal = str(row.get("signal_symbol", "")).strip().upper()
        strategy_id = str(row.get("strategy_id", "")).strip()
        if signal and strategy_id:
            if signal in output:
                raise ValueError(f"multiple frozen Primaries assigned to {signal}")
            output[signal] = strategy_id
    return output


class _filtered_inputs:
    def __init__(
        self,
        *,
        results_dir: Path,
        watchlist_path: Path,
        confidence_csv: Path,
        strategy_path: Path,
        symbols: set[str],
        frozen_primaries: Mapping[str, str],
    ) -> None:
        self.results_dir = results_dir
        self.watchlist_path = watchlist_path
        self.confidence_csv = confidence_csv
        self.strategy_path = strategy_path
        self.symbols = symbols
        self.frozen_primaries = {str(key).strip().upper(): str(value).strip() for key, value in frozen_primaries.items()}
        self.paths: dict[str, Path] = {}

    def __enter__(self) -> dict[str, Path]:
        temp_dir = self.results_dir / ".governed_allocation_inputs"
        temp_dir.mkdir(parents=True, exist_ok=True)
        confidence = temp_dir / "confidence.csv"
        strategy = temp_dir / "strategy.csv"
        watchlist = temp_dir / "watchlist.json"
        _filter_csv(self.confidence_csv, confidence, "symbol", self.symbols)
        from .inverse_entry_policy import load_policy
        special = set(load_policy(self.results_dir.parent)) & self.symbols
        if special:
            with confidence.open(newline="", encoding="utf-8") as handle:
                reader = csv.DictReader(handle); fields = list(reader.fieldnames or []); rows = list(reader)
            indexed = {row["symbol"]: row for row in rows}
            for symbol in special:
                # Existing LOW position cap (7%); no fabricated WR/PF or trade history.
                row = indexed.setdefault(symbol, {field: "" for field in fields})
                row.update(symbol=symbol, confidence="LOW")
            _write_csv_atomic(confidence, fields, list(indexed.values()))

        _filter_strategy_csv(
            self.strategy_path,
            strategy,
            symbols=self.symbols,
            frozen_primaries=self.frozen_primaries,
        )
        payload = json.loads(self.watchlist_path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or not isinstance(payload.get("rows"), list):
            raise ValueError("watchlist_report.json must contain rows list")
        filtered_rows = []
        for row in allocation_candidate_rows(self.results_dir, self.watchlist_path):
            if not isinstance(row, Mapping):
                continue
            underlying = str(row.get("underlying_symbol", "")).strip().upper()
            leveraged = str(row.get("leveraged_symbol", "")).strip().upper()
            if underlying in self.symbols or leveraged in self.symbols:
                filtered_rows.append(dict(row))
        eligibility_path = self.results_dir / "committee_allocation_eligibility.json"
        if eligibility_path.is_file():
            queue = json.loads(eligibility_path.read_text()).get("rows", [])
            allowed = [r for r in queue if r.get("eligible_for_allocation") is True]
            allowed.sort(key=lambda r: (-(r.get("allocation_rank_score", r.get("opportunity_quality_score")) if r.get("allocation_rank_score", r.get("opportunity_quality_score")) is not None else -1), r.get("eligible_since_utc") or "9999", r["symbol"]))
            by_symbol = {r["symbol"]: (i+1,r) for i,r in enumerate(allowed)}
            for row in filtered_rows:
                key=str(row.get("underlying_symbol") or row.get("symbol") or "").upper()
                if key in by_symbol:
                    rank, evidence = by_symbol[key]
                    row.update(watchlist_rank=rank, high_priority_rank=None, eligible_since_utc=evidence.get("eligible_since_utc"))
        filtered_payload = dict(payload)
        filtered_payload["rows"] = filtered_rows
        watchlist.write_text(json.dumps(filtered_payload, indent=2) + "\n", encoding="utf-8")
        self.paths = {"confidence": confidence, "strategy": strategy, "watchlist": watchlist}
        return self.paths

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        for path in self.paths.values():
            try:
                path.unlink()
            except FileNotFoundError:
                pass
        temp_dir = self.results_dir / ".governed_allocation_inputs"
        try:
            temp_dir.rmdir()
        except OSError:
            pass


def _filter_csv(source: Path, destination: Path, symbol_field: str, symbols: set[str]) -> None:
    with source.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or symbol_field not in reader.fieldnames:
            raise ValueError(f"{source} missing required column {symbol_field}")
        rows = [row for row in reader if str(row.get(symbol_field, "")).strip().upper() in symbols]
        fields = list(reader.fieldnames)
    _write_csv_atomic(destination, fields, rows)


def _filter_strategy_csv(
    source: Path,
    destination: Path,
    *,
    symbols: set[str],
    frozen_primaries: Mapping[str, str],
) -> None:
    with source.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or "symbol" not in reader.fieldnames:
            raise ValueError(f"{source} missing required column symbol")
        fields = list(reader.fieldnames)
        if "active_strategy" not in fields:
            fields.append("active_strategy")
        rows_by_symbol = {
            str(row.get("symbol", "")).strip().upper(): dict(row)
            for row in reader
            if str(row.get("symbol", "")).strip().upper() in symbols
        }

    rows: list[dict[str, str]] = []
    for symbol in sorted(symbols):
        row = rows_by_symbol.get(symbol, {field: "" for field in fields})
        row["symbol"] = symbol
        frozen_primary = str(frozen_primaries.get(symbol, "")).strip()
        if not frozen_primary:
            raise ValueError(f"No current frozen Primary strategy is configured for governed symbol {symbol}")
        row["active_strategy"] = frozen_primary
        rows.append({field: str(row.get(field, "")) for field in fields})
    _write_csv_atomic(destination, fields, rows)


def _write_csv_atomic(destination: Path, fields: list[str], rows: list[Mapping[str, object]]) -> None:
    fd, temp_name = tempfile.mkstemp(prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent)
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as output:
            writer = csv.DictWriter(output, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temp_name, destination)
    except Exception:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise
