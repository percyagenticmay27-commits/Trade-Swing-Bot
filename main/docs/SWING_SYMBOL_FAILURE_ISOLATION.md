# Swing symbol failure isolation

Installed December 22, 2026. Scope: Swing local paper operation only.

The morning cycle was blocked by ANTO: its CSV contained 20 completed daily
bars against the existing 252-bar validation floor. Download acquisition
succeeded, so the old global validation result blocked every symbol while
the failed_symbols list remained empty.

The acquisition and validation loops now isolate exceptions by symbol.
Preflight emits PARTIAL when some required inputs fail and retains BLOCKED
when none are usable. In both cases the scheduled cycle continues reporting
and position management. Each invalid input receives a structured event,
actual/required bar counts, details, and next-cycle revalidation policy.
Global configuration, state, lock and output-integrity failures remain fatal.

Entry scoring and the central frozen Primary paper execution boundary reject
new buys depending on quarantined signal/vehicle data. No history floor,
strategy parameters, allocation or stop rules were changed. Existing SELL
events are not blocked by a daily entry-history shortage; their observed
vehicle-price evidence and existing execution checks still apply.
Provider failures for intraday dependencies also block new entries.

The signal workflow discards pending BUY setups while data is quarantined and
advances processed bars where usable chart evidence exists. It does not queue
missed entries for retrospective execution on recovery. Each symbol is
revalidated next cycle; no manual removal from a deny list is necessary.

Canonical labels include TOO_FEW_BARS, MISSING_HISTORY, MISSING_VALIDATION,
INVALID_HISTORY, STALE_HISTORY, SYMBOL_REFRESH_ERROR, INTRADAY_REFRESH_ERROR,
SYMBOL_EXECUTION_ERROR and SYMBOL_PROCESSING_ERROR. Pending evidence keeps a
null entry score, rather than inventing a numerical score.

Inspect results/market_data_refresh_status.json events and
results/frozen_primary_signal_execution_report.json rows for details.
results/operational_runtime_status.json attaches same-cycle symbol_events and
uses SUCCESS_WITH_SYMBOL_ERRORS for a completed, audit-passing partial cycle.
A global/audit failure remains FAILED. A clean cycle remains SUCCESS.

Rollback: restore the seven pre-change source files from the private
backups/symbol_isolation_20261222T182630Z directory and remove the new
src/swing_trade_bot/symbol_data_isolation.py module. Do not restore or delete
paper ledgers or market data. The regression suite is
tests/test_symbol_failure_isolation.py.
