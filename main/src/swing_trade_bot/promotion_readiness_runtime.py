"""Read-only adapters from authoritative runtime reports to Promotion Readiness.

This module does not calculate Opportunity Quality, Entry Score, Thesis Health,
Financial Health, Theme Momentum, Theme Strength, or source confluence. It only
joins evidence already produced by the owning engines, keyed by the underlying
company symbol. Missing evidence remains None so Promotion Readiness reports
PENDING rather than manufacturing a zero.
"""
from __future__ import annotations
from .allocation_candidates import allocation_candidate_rows

import csv
import json
import os
import tempfile
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Any

from .enterprise_theme_strength import DEFAULT_AI_CIO_BUCKET, load_enterprise_theme_strength
from .promotion_readiness_engine import PromotionReadinessResult, evaluate_promotion_readiness, write_reports


def _load_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"JSON root must be an object: {path}")
    return payload


def _rows(payload: Mapping[str, Any] | None) -> list[Mapping[str, Any]]:
    if not payload:
        return []
    for key in ("rows", "results", "candidates", "reviews"):
        value = payload.get(key)
        if isinstance(value, list):
            return [row for row in value if isinstance(row, Mapping)]
    return []


def _symbol(row: Mapping[str, Any]) -> str:
    return str(row.get("underlying_symbol", row.get("symbol", ""))).strip().upper()


def _index(payload: Mapping[str, Any] | None) -> dict[str, Mapping[str, Any]]:
    return {symbol: row for row in _rows(payload) if (symbol := _symbol(row))}


def _number(row: Mapping[str, Any] | None, *fields: str) -> float | None:
    if not row:
        return None
    for field in fields:
        value = row.get(field)
        if value is None or str(value).strip() == "":
            continue
        return float(value)
    return None


def _boolean(row: Mapping[str, Any] | None, *fields: str) -> bool | None:
    if not row:
        return None
    for field in fields:
        value = row.get(field)
        if isinstance(value, bool):
            return value
        if value is None or str(value).strip() == "":
            continue
        normalized = str(value).strip().lower()
        if normalized in {"true", "yes", "1", "pass", "intact", "strong"}:
            return True
        if normalized in {"false", "no", "0", "fail", "weakening", "broken"}:
            return False
    return None


def _is_current(payload: Mapping[str, Any] | None) -> bool:
    if payload is None:
        return False
    freshness = payload.get("freshness_status")
    return freshness is None or str(freshness).strip().upper() in {"CURRENT", "CURRENT_CYCLE", "FRESH"}


def build_promotion_readiness_from_runtime(
    results_dir: str | Path,
    *,
    watchlist_path: str | Path | None = None,
    opportunity_quality_path: str | Path | None = None,
    entry_score_path: str | Path | None = None,
    thesis_path: str | Path | None = None,
    theme_strength_path: str | Path = DEFAULT_AI_CIO_BUCKET,
    as_of: date | None = None,
) -> list[PromotionReadinessResult]:
    """Join current authoritative reports without recalculating their evidence."""
    root = Path(results_dir)
    paths = {
        "watchlist": Path(watchlist_path) if watchlist_path else root / "watchlist_report.json",
        "opportunity_quality": Path(opportunity_quality_path) if opportunity_quality_path else root / "opportunity_quality_report.json",
        "entry": Path(entry_score_path) if entry_score_path else root / "entry_score_report.json",
        "thesis": Path(thesis_path) if thesis_path else root / "thesis_monitor_v2_report.json",
        "theme_strength": Path(theme_strength_path),
    }
    payloads = {name: _load_json(path) for name, path in paths.items() if name != "theme_strength"}
    watchlist = payloads["watchlist"]
    if watchlist is None:
        raise FileNotFoundError(f"Promotion Readiness requires Watchlist evidence: {paths['watchlist']}")
    oq = _index(payloads["opportunity_quality"])
    entry = _index(payloads["entry"])
    thesis = _index(payloads["thesis"])
    fundamental_path = root / "mapped_underlying_fundamental_evidence.json"
    fundamental_payload = _load_json(fundamental_path)
    fundamental = _index(fundamental_payload)
    from .etf_vehicle_health import ETF_SYMBOLS
    from dataclasses import replace
    from .promotion_readiness_engine import GateResult
    vehicle_path = root / "etf_vehicle_health_report.json"
    vehicle_payload = _load_json(vehicle_path) or {}
    vehicle = _index(vehicle_payload)
    theme_strength, _theme_audit, _theme_warnings = load_enterprise_theme_strength(
        paths["theme_strength"],
        as_of=as_of,
    )

    results: list[PromotionReadinessResult] = []
    for row in allocation_candidate_rows(root, paths["watchlist"]):
        symbol = _symbol(row)
        if not symbol:
            continue
        oq_row, entry_row, thesis_row = oq.get(symbol), entry.get(symbol), thesis.get(symbol)

        # Discovery Engine historically serialized absent Financial Health as 0.0.
        # Treat that legacy sentinel as unavailable unless a later authoritative
        # adapter supplies explicit evidence provenance. This prevents missing
        # company fundamentals from being misrepresented as a measured zero.
        health = _number(row, "financial_health_score")
        health_source = paths["watchlist"]
        health_missing = health is None or health == 0.0
        if health_missing:
            fundamental_row = fundamental.get(symbol)
            mapped_health = _number(fundamental_row, "fundamental_analysis_score", "financial_health_score")
            evidence_status = str((fundamental_row or {}).get("evidence_status", "")).strip().upper()
            if mapped_health is not None and evidence_status in {"AVAILABLE", "CURRENT", "FRESH"}:
                health = mapped_health
                health_missing = False
                health_source = fundamental_path

        # Theme Momentum remains a valid Swing discovery metric, but it is not the
        # Promotion Readiness Theme Strength gate. Theme Strength is accepted only
        # from the validated shared AI CIO contract above. There is no fallback to
        # watchlist theme_momentum_score when the shared block is missing/rejected.
        theme_evidence = theme_strength.get(symbol)
        theme_score = theme_evidence.score if theme_evidence is not None else None

        # Thesis Monitor v2 evidence availability takes precedence over the
        # thesis_intact boolean. Preserve legacy rows that do not expose
        # evidence_status, but never promote a non-evaluable v2 review.
        thesis_intact = _boolean(thesis_row, "thesis_intact", "intact")
        if thesis_row is not None and "evidence_status" in thesis_row:
            evidence_status = str(thesis_row.get("evidence_status", "")).strip().upper()
            if evidence_status != "AVAILABLE":
                thesis_intact = None

        results.append(evaluate_promotion_readiness(
            underlying_symbol=symbol,
            leveraged_symbol=str(row.get("leveraged_symbol", "")),
            lifecycle_status=str(row.get("watchlist_status", "")),
            source_confluence_score=_number(row, "source_confluence_score"),
            financial_health_score=None if health_missing else health,
            theme_momentum_score=theme_score,
            opportunity_quality_score=_number(oq_row, "opportunity_quality_score"),
            thesis_intact=thesis_intact,
            entry_score=_number(entry_row, "entry_score", "score"),
            stale={
                "trusted_sources": not _is_current(watchlist),
                "financial_health": not _is_current(watchlist),
                "theme_strength": False,
                "opportunity_quality": not _is_current(payloads["opportunity_quality"]),
                "entry": not _is_current(payloads["entry"]),
                "thesis_integrity": not _is_current(payloads["thesis"]),
            },
            evidence_sources={
                "trusted_sources": str(paths["watchlist"]),
                "financial_health": str(health_source),
                "theme_strength": str(paths["theme_strength"]),
                "opportunity_quality": str(paths["opportunity_quality"]),
                "entry": str(paths["entry"]),
                "thesis_integrity": str(paths["thesis"]),
            },
        ))
        if entry_row and "entry_score_gate_passed" in entry_row:
            prior = results[-1]
            status = ("PENDING" if entry_row.get("evidence_status") != "AVAILABLE" else
                      "PASS" if entry_row.get("entry_score_gate_passed") is True else "FAIL")
            strategy = entry_row.get("strategy_id") or "assigned strategy"
            reason = (str(entry_row.get("error") or "Assigned strategy evidence unavailable") if status == "PENDING" else
                f"{strategy}: confirmed buy={entry_row.get('confirmed_buy_signal')}; configured strategy/filter gate {status}")
            gate = replace(prior.entry, status=status, value=None if status == "PENDING" else prior.entry.value, reason=reason)
            blockers = tuple(r for r in prior.blocking_reasons if not r.startswith("entry:"))
            if status != "PASS": blockers += ("entry: " + reason,)
            results[-1] = replace(prior, entry=gate, blocking_reasons=blockers,
                promotion_ready=prior.lifecycle_status == "WATCHLIST" and prior.financial_health.status == "PASS" and status == "PASS")
        # ETF health is a separately sourced six-check assessment, never a
        # company-ratio placeholder or a technical-score substitution.
        if symbol in ETF_SYMBOLS:
            review = vehicle.get(symbol, {})
            from datetime import datetime, timedelta
            from zoneinfo import ZoneInfo
            assessment_day = as_of or datetime.now(ZoneInfo("America/New_York")).date()
            while assessment_day.weekday() > 4: assessment_day -= timedelta(days=1)
            if vehicle_payload.get("assessment_date") != assessment_day.isoformat():
                review = {"status": "PENDING", "reason": "ETF vehicle-health assessment is stale or unavailable"}
            status = str(review.get("status") or "PENDING")
            if status not in {"PASS", "FAIL", "PENDING"}: status = "PENDING"
            gate = GateResult(status, review.get("financial_health_score"), 70.0,
                str(review.get("reason") or "ETF vehicle-health assessment is unavailable"), str(vehicle_path))
            prior = results[-1]
            blockers = tuple(reason for reason in prior.blocking_reasons if not reason.startswith("financial_health:"))
            if status != "PASS": blockers += ("financial_health: " + gate.reason,)
            results[-1] = replace(prior, financial_health=gate,
                promotion_ready=(prior.lifecycle_status == "WATCHLIST" and status == "PASS" and prior.entry.status == "PASS"),
                blocking_reasons=blockers)
    from .inverse_entry_policy import apply_readiness
    return [apply_readiness(row, root.parent) for row in results]


def _reconcile_watchlist_promotion_flags(
    results_dir: str | Path,
    results: list[PromotionReadinessResult],
) -> None:
    """Mirror authoritative two-gate readiness into the legacy UI field."""
    root = Path(results_dir)
    readiness = {item.underlying_symbol: item.promotion_ready for item in results}
    json_path = root / "watchlist_report.json"
    payload = _load_json(json_path)
    if payload is not None:
        for row in _rows(payload):
            symbol = _symbol(row)
            if symbol in readiness:
                row["promotion_eligible"] = readiness[symbol]
        _atomic_text(json_path, json.dumps(payload, indent=2) + "\n")

    csv_path = root / "watchlist_report.csv"
    if csv_path.is_file():
        with csv_path.open(newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            fieldnames = list(reader.fieldnames or ())
            rows = list(reader)
        for row in rows:
            symbol = str(row.get("underlying_symbol", "")).strip().upper()
            if symbol in readiness:
                row["promotion_eligible"] = "True" if readiness[symbol] else "False"
        fd, temporary = tempfile.mkstemp(prefix=f".{csv_path.name}.", suffix=".tmp", dir=csv_path.parent)
        try:
            with os.fdopen(fd, "w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(rows)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, csv_path)
        except Exception:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            raise


def _atomic_text(path: Path, content: str) -> None:
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def build_and_write_promotion_readiness(results_dir: str | Path) -> tuple[Path, Path]:
    results = build_promotion_readiness_from_runtime(results_dir)
    paths = write_reports(results_dir, results)
    _reconcile_watchlist_promotion_flags(results_dir, results)
    return paths
