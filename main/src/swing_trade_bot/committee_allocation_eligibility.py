"""Fail-closed allocation eligibility from frozen Swing committee evidence.

This module does not score opportunities, invent Entry Score, rank securities, or
allocate capital. It mirrors the frozen Opportunity/Entry committee boundaries so
portfolio allocation can consume an explicit current-cycle eligibility artifact
for every active ranked watchlist candidate rather than inferring eligibility from
confidence or watchlist status.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
import os
import tempfile
from pathlib import Path
from typing import Any, Mapping, Sequence

PAPER_TRADE_MODE = True
OPPORTUNITY_MINIMUM = 70.0
ENTRY_MINIMUM = 70.0
DEFAULT_OUTPUT_PATH = Path("results/committee_allocation_eligibility.json")


def build_committee_allocation_eligibility(
    results_dir: str | Path,
    *,
    paper_trade_mode: bool = True,
) -> dict[str, Any]:
    if not paper_trade_mode:
        raise ValueError("Committee allocation eligibility requires paper_trade_mode=True")
    root = Path(results_dir)
    from .inverse_entry_policy import load_policy, entry_passed, POLICY
    special = load_policy(root.parent)
    entry_path = root / "entry_score_report.json"
    entry_rows = {str(r.get("symbol")): r for r in _rows(_load(entry_path))} if entry_path.is_file() else {}
    watchlist_path = root / "watchlist_report.json"
    quality_path = root / "opportunity_quality_report.json"
    inputs_path = root / "opportunity_quality_inputs.json"
    promotion_path = root / "promotion_readiness_report.json"
    sgov_path = root / "sgov_candidate_report.json"
    if not watchlist_path.is_file():
        raise FileNotFoundError(watchlist_path)
    if not quality_path.is_file():
        raise FileNotFoundError(quality_path)

    watchlist = _rows(_load(watchlist_path))
    quality = _rows(_load(quality_path))
    inputs = _rows(_load(inputs_path)) if inputs_path.is_file() else []
    promotion_payload = _load(promotion_path) if promotion_path.is_file() else {}
    promotion_raw = promotion_payload.get("results", [])
    promotion = [row for row in promotion_raw if isinstance(row, Mapping)] if isinstance(promotion_raw, list) else []
    sgov_payload = _load(sgov_path) if sgov_path.is_file() else {}
    if sgov_payload and sgov_payload.get("paper_trade_mode") is not True:
        raise ValueError("SGOV candidate evidence must be paper_trade_mode=true")
    sgov_rows = _rows(sgov_payload)
    parked_underlyings = {
        _text(row, "underlying_symbol").upper() for row in sgov_rows
        if row.get("has_prior_governed_funding") is True
    }
    candidates = [
        (row, "WATCHLIST") for row in watchlist
        if _text(row, "underlying_symbol").upper() not in parked_underlyings
    ]
    candidates.extend(
        (row, "SGOV") for row in sgov_rows
        if row.get("has_prior_governed_funding") is True
    )
    previous_path = root / "committee_allocation_eligibility.json"
    previous = {str(r.get("symbol")): r for r in _rows(_load(previous_path))} if previous_path.is_file() else {}
    now = datetime.now(timezone.utc).isoformat()
    rows: list[dict[str, Any]] = []

    for candidate, candidate_source in candidates:
        if candidate_source == "WATCHLIST" and not _active(candidate):
            continue
        underlying = _text(candidate, "underlying_symbol", "symbol", "ticker").upper()
        leveraged = _text(candidate, "leveraged_symbol").upper()
        if not underlying and not leveraged:
            continue
        key = underlying or leveraged
        quality_row = _find(quality, underlying, leveraged)
        input_row = _find(inputs, underlying, leveraged)
        opportunity = _number(quality_row, "opportunity_quality_score", "opportunity_quality", "final_score")
        entry = _number(quality_row, "entry_score")
        if entry is None:
            entry = _number(input_row, "entry_score")
        thesis = _bool(quality_row, "thesis_intact")
        if thesis is None:
            thesis = _bool(input_row, "thesis_intact")

        readiness_row = _find(promotion, underlying, leveraged)
        lifecycle_status = _text(candidate, "watchlist_status", default="WATCHLIST").upper()
        admitted_lifecycle = lifecycle_status in {"WATCHLIST", "LOW", "MEDIUM", "HIGH"}
        financial_health_status = _nested_status(readiness_row, "financial_health")
        opportunity_status = _nested_status(readiness_row, "opportunity_quality")
        entry_status = _nested_status(readiness_row, "entry")
        if readiness_row:
            entry = _number(readiness_row.get("entry", {}), "value")
        thesis_integrity_status = _nested_status(readiness_row, "thesis_integrity")

        if readiness_row:
            required_statuses = (financial_health_status, entry_status)
            eligible = admitted_lifecycle and all(value == "PASS" for value in required_statuses)
            if not admitted_lifecycle:
                status, reason = "WAIT", "WATCHLIST_LIFECYCLE_REQUIRED"
            elif financial_health_status != "PASS":
                status, reason = _gate_outcome(financial_health_status, "FINANCIAL_HEALTH")
            elif entry_status != "PASS":
                status, reason = _gate_outcome(entry_status, "ENTRY")
            else:
                status, reason = "ELIGIBLE_FOR_ALLOCATION", "RANKED_ALLOCATION_ELIGIBLE"
        else:
            eligible = False
            if not admitted_lifecycle:
                status, reason = "WAIT", "WATCHLIST_LIFECYCLE_REQUIRED"
            else:
                status, reason = "WAIT", "FINANCIAL_HEALTH_EVIDENCE_PENDING"

        if key in special:
            actual_entry = entry_rows.get(key, {})
            eligible = (admitted_lifecycle and entry_passed(actual_entry)
                and actual_entry.get("strategy_id") == special[key]["strategy_id"]
                and actual_entry.get("signal_symbol") == key
                and actual_entry.get("vehicle_symbol") == key)
            entry = actual_entry.get("entry_score")
            entry_status = "PASS" if eligible else ("PENDING" if actual_entry.get("evidence_status") != "AVAILABLE" else "FAIL")
            financial_health_status = "IGNORED"
            status = "ELIGIBLE_FOR_ALLOCATION" if eligible else "WAIT"
            reason = "USER_INVERSE_ENTRY_ONLY_PASSED" if eligible else "INVERSE_ASSIGNED_ENTRY_NOT_PASSED"

        rows.append({
            "qualification_policy": POLICY if key in special else "STANDARD_FH_AND_ENTRY",
            "allocation_rank_score": entry if key in special else opportunity,
            "symbol": key,
            "underlying_symbol": underlying,
            "leveraged_symbol": leveraged,
            "opportunity_quality_score": opportunity,
            "opportunity_minimum": OPPORTUNITY_MINIMUM,
            "entry_score": entry,
            "entry_minimum": ENTRY_MINIMUM,
            "financial_health_status": financial_health_status,
            "opportunity_quality_status": opportunity_status,
            "entry_status": entry_status,
            "thesis_integrity_status": thesis_integrity_status,
            "thesis_intact": thesis,
            "eligible_for_allocation": eligible,
            "final_status": status,
            "reason_code": reason,
            "candidate_source": candidate_source,
            "has_prior_governed_funding": candidate_source == "SGOV",
            "current_sgov_allocation": 0.0,
            "ownership_status": (
                candidate.get("ownership_status") if candidate_source == "SGOV" else None
            ),
            "opportunity_quality_role": "RANKING_ONLY",
            "eligible_since_utc": ((previous.get(key, {}).get("eligible_since_utc") if previous.get(key, {}).get("eligible_for_allocation") is True else None) or now) if eligible else None,
        })

    rows.sort(key=lambda r: (not r["eligible_for_allocation"], -(r["allocation_rank_score"] if r["allocation_rank_score"] is not None else -1), r["eligible_since_utc"] or "9999", r["symbol"]))
    return {
        "generated_at_utc": now,
        "allocation_policy": "SHARED_POOL_RANK_THEN_ELIGIBILITY_TIME",
        "schema_version": "1.0",
        "strategy_id": "SWING-001",
        "paper_trade_mode": True,
        "advisory_only": True,
        "broker_execution_enabled": False,
        "capital_movement_enabled": False,
        "eligibility_rule": "FINANCIAL_HEALTH_AND_ENTRY_PASS_WITH_OPPORTUNITY_QUALITY_RANKING_ONLY",
        "rows": rows,
        "eligible_symbols": sorted(row["symbol"] for row in rows if row["eligible_for_allocation"]),
    }


def build_and_write_committee_allocation_eligibility(
    results_dir: str | Path,
    output_path: str | Path = DEFAULT_OUTPUT_PATH,
    *,
    paper_trade_mode: bool = True,
) -> dict[str, Any]:
    payload = build_committee_allocation_eligibility(results_dir, paper_trade_mode=paper_trade_mode)
    _atomic_json(Path(output_path), payload)
    return payload


def load_eligible_symbols(path: str | Path) -> set[str]:
    payload = _load(Path(path))
    if payload.get("paper_trade_mode") is not True:
        raise ValueError("eligibility artifact must be paper_trade_mode=true")
    values = payload.get("eligible_symbols")
    if not isinstance(values, list):
        raise ValueError("eligibility artifact must contain eligible_symbols list")
    return {str(value).strip().upper() for value in values if str(value).strip()}


def _nested_status(row: Mapping[str, Any], name: str) -> str:
    block = row.get(name)
    if not isinstance(block, Mapping):
        return "PENDING"
    return str(block.get("status") or "PENDING").strip().upper()


def _gate_outcome(gate_status: str, gate_name: str) -> tuple[str, str]:
    if gate_status == "PENDING":
        return "WAIT", f"{gate_name}_EVIDENCE_PENDING"
    return "REJECTED", f"{gate_name}_GATE_NOT_PASSED"


def _active(row: Mapping[str, Any]) -> bool:
    return _text(row, "capacity_status", default="ACTIVE").upper() == "ACTIVE" and _text(row, "watchlist_status", default="WATCHLIST").upper() != "REMOVED"


def _find(rows: Sequence[Mapping[str, Any]], *symbols: str) -> Mapping[str, Any]:
    wanted = {symbol.upper() for symbol in symbols if symbol}
    for row in rows:
        values = {_text(row, "symbol").upper(), _text(row, "ticker").upper(), _text(row, "underlying_symbol").upper(), _text(row, "leveraged_symbol").upper()} - {""}
        if values & wanted:
            return row
    return {}


def _rows(payload: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    raw = payload.get("rows")
    if not isinstance(raw, list):
        return []
    return [row for row in raw if isinstance(row, Mapping)]


def _load(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"expected JSON object: {path}")
    return payload


def _value(row: Mapping[str, Any], *names: str) -> Any:
    lowered = {str(key).strip().lower(): value for key, value in row.items()}
    for name in names:
        if name.lower() in lowered:
            return lowered[name.lower()]
    return None


def _text(row: Mapping[str, Any], *names: str, default: str = "") -> str:
    value = _value(row, *names)
    return default if value is None else str(value).strip()


def _number(row: Mapping[str, Any], *names: str) -> float | None:
    value = _value(row, *names)
    if value is None or str(value).strip() == "":
        return None
    try:
        return float(str(value).replace("%", "").replace(",", ""))
    except ValueError:
        return None


def _bool(row: Mapping[str, Any], *names: str) -> bool | None:
    value = _value(row, *names)
    if isinstance(value, bool):
        return value
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip().lower()
    if text in {"true", "1", "yes", "intact"}:
        return True
    if text in {"false", "0", "no", "broken"}:
        return False
    return None


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(dict(payload), handle, indent=2, allow_nan=False, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise
