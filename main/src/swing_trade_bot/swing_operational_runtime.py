"""Operational coordinator for scheduled paper-only Swing cycles.

This module wraps the existing authoritative Swing cycle without duplicating
market-data, strategy, allocation, ledger, or KPI engines. It adds only
operational concerns needed by a scheduler: overlap protection, status evidence,
and post-cycle authority validation.

It never connects to a broker, places orders, moves capital, or writes to the
Trade-Dividend-Bot repository.
"""
from __future__ import annotations

import json
import fcntl
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

from .runtime_evidence_authority_audit import build_runtime_evidence_authority_audit

STRATEGY_ID = "SWING-001"
MODULE_NAME = "swing_operational_runtime"
MODULE_VERSION = "1.0.0"

PAPER_TRADE_MODE = True
LIVE_TRADING_ENABLED = False
BROKER_EXECUTION_ENABLED = False
ORDER_PLACEMENT_ENABLED = False
CAPITAL_MOVEMENT_ENABLED = False


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _atomic_write_json(payload: dict[str, Any], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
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
    return path


@contextmanager
def _exclusive_lock(lock_path: Path) -> Iterator[None]:
    """Hold a kernel lock; an abandoned file never prevents a new cycle.

    Keep the inode in place on release: unlinking it allows two processes to
    acquire locks on different inodes at the same pathname.
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(fd, "r+", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError(f"Swing operational cycle is already running: {lock_path}") from exc
        try:
            handle.seek(0)
            handle.truncate()
            handle.write(f"pid={os.getpid()}\nstarted_at_utc={_utc_now()}\n")
            handle.flush()
            os.fsync(handle.fileno())
            yield
        finally:
            handle.seek(0)
            handle.truncate()
            handle.flush()
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def build_operational_status(
    *,
    started_at_utc: str,
    finished_at_utc: str,
    cycle_exit_code: int,
    audit: dict[str, Any] | None,
    error: str | None = None,
) -> dict[str, Any]:
    audit_status = audit.get("overall_status") if isinstance(audit, dict) else None
    success = cycle_exit_code == 0 and audit_status == "PASS" and error is None
    return {
        "schema_version": "1.0",
        "module_name": MODULE_NAME,
        "module_version": MODULE_VERSION,
        "strategy_id": STRATEGY_ID,
        "started_at_utc": started_at_utc,
        "finished_at_utc": finished_at_utc,
        "status": "SUCCESS" if success else "FAILED",
        "cycle_exit_code": int(cycle_exit_code),
        "authority_audit_status": audit_status,
        "authority_audit_errors": list(audit.get("errors", [])) if isinstance(audit, dict) else [],
        "authority_audit_warnings": list(audit.get("warnings", [])) if isinstance(audit, dict) else [],
        "error": error,
        "paper_trade_mode": PAPER_TRADE_MODE,
        "live_trading_enabled": LIVE_TRADING_ENABLED,
        "broker_execution_enabled": BROKER_EXECUTION_ENABLED,
        "order_placement_enabled": ORDER_PLACEMENT_ENABLED,
        "capital_movement_enabled": CAPITAL_MOVEMENT_ENABLED,
    }


def run_operational_cycle(
    *,
    root: str | Path = ".",
    run_cycle: Callable[[], int],
) -> int:
    """Run the existing Swing cycle once, then verify authoritative evidence.

    ``run_cycle`` must be the existing authoritative launcher callable. Keeping it
    injected makes this coordinator testable without duplicating or importing host
    execution behavior.
    """
    repo_root = Path(root).resolve()
    results_dir = repo_root / "results"
    lock_path = results_dir / "operational_runtime.lock"
    status_path = results_dir / "operational_runtime_status.json"
    started = _utc_now()

    try:
        with _exclusive_lock(lock_path):
            cycle_exit = int(run_cycle())
            audit: dict[str, Any] | None = None
            error: str | None = None
            if cycle_exit == 0:
                audit = build_runtime_evidence_authority_audit(results_dir)
                if audit.get("overall_status") != "PASS":
                    error = "Post-cycle runtime evidence authority audit failed"
            else:
                error = f"Authoritative Swing cycle failed with exit code {cycle_exit}"
                # Attach only same-cycle data failures; never blame an old report.
                market_path = results_dir / "market_data_refresh_status.json"
                try:
                    market = json.loads(market_path.read_text())
                    if cycle_exit == 2 and market.get("status") == "BLOCKED" and datetime.fromisoformat(market["generated_at_utc"].replace("Z", "+00:00")) >= datetime.fromisoformat(started.replace("Z", "+00:00")):
                        failed = set(market.get("failed_symbols", []))
                        details = [
                            f"{row.get('symbol')}: {row.get('error') or 'stale or invalid history'}"
                            for row in market.get("symbols", []) if row.get("symbol") in failed
                        ]
                        error += "; market-data preflight: " + "; ".join(details or sorted(failed))
                except (OSError, ValueError, TypeError, KeyError):
                    pass

            status = build_operational_status(
                started_at_utc=started,
                finished_at_utc=_utc_now(),
                cycle_exit_code=cycle_exit,
                audit=audit,
                error=error,
            )
            # Only attach current-cycle evidence; an old failure must not taint recovery.
            try:
                market = json.loads((results_dir / "market_data_refresh_status.json").read_text())
                if datetime.fromisoformat(market["generated_at_utc"].replace("Z", "+00:00")) >= datetime.fromisoformat(started.replace("Z", "+00:00")):
                    status["symbol_events"] = market.get("events", [])
                    status["market_data_status"] = market.get("status")
                    status["eligible_symbols"] = market.get("eligible_symbols", [])
            except (OSError, ValueError, TypeError, KeyError):
                pass
            for filename, stage in [
                ("intraday_market_data_refresh_status.json", "INTRADAY"),
                ("frozen_primary_signal_execution_report.json", "EXECUTION"),
            ]:
                try:
                    report = json.loads((results_dir / filename).read_text())
                    stamp = report.get("generated_at_utc") or report.get("generated_at")
                    if not stamp or datetime.fromisoformat(stamp.replace("Z", "+00:00")) < datetime.fromisoformat(started.replace("Z", "+00:00")):
                        continue
                    for row in report.get("rows", report.get("symbols", [])):
                        if row.get("error") or row.get("reason_code"):
                            status.setdefault("symbol_events", []).append({
                                "symbol": row.get("symbol"), "stage": stage,
                                "reason_code": row.get("reason_code") or "INTRADAY_REFRESH_ERROR",
                                "detail": row.get("error"), "status": row.get("status")})
                except (OSError, ValueError, TypeError, KeyError):
                    pass
            if status["status"] == "SUCCESS" and status.get("symbol_events"):
                status["status"] = "SUCCESS_WITH_SYMBOL_ERRORS"
            _atomic_write_json(status, status_path)
            return 0 if status["status"] in {"SUCCESS", "SUCCESS_WITH_SYMBOL_ERRORS"} else (cycle_exit or 1)
    except RuntimeError as exc:
        status = build_operational_status(
            started_at_utc=started,
            finished_at_utc=_utc_now(),
            cycle_exit_code=75,
            audit=None,
            error=str(exc),
        )
        _atomic_write_json(status, status_path)
        return 75
    except Exception as exc:
        status = build_operational_status(
            started_at_utc=started,
            finished_at_utc=_utc_now(),
            cycle_exit_code=1,
            audit=None,
            error=f"Operational runtime exception: {exc}",
        )
        _atomic_write_json(status, status_path)
        return 1
