# Swing exit-code-2 recovery, December 9, 2026

## Confirmed failure
The 09:15 and 15:20 Central scheduled cycles returned 2 in the initial daily
market-data preflight, before intraday refresh, assigned strategy scoring,
committee allocation, Primary paper execution or Enterprise publication.
IREN's provider daily candle failed low <= open/close validation; Yahoo CSV
returned HTTP 401 and Stooq returned an invalid CSV response. The last good
IREN cache ended December 8. The status report correctly rejected that data.

The architectural defect was global dependency on StrategyConfig's legacy
SOXL/BEX/TQQQ/IRE/IONL/DRAM list. IREN was a DISCOVERY candidate without an
enabled DIRECT Primary, yet blocked all 11 enabled Primary stacks, including
PLTR -> PLTU. The operational summary discarded the useful provider explanation.

## Repair
- Operational daily requirements now come from enabled DIRECT Primary signal
  symbols, held vehicles and associated signals, plus SPY and QQQ benchmarks.
- Legacy symbols still refresh and appear in diagnostics. Their failures cannot
  block unrelated assigned strategies. No invalid row is clamped or synthesized.
- An active required symbol failure, absent required result, or invalid required
  history still blocks publication. Invalid held-position metadata fails closed.
- With no deployed registry, the former requirements are preserved.
- A provider response ending before the requested completed session is rejected;
  an HTTP success is not sufficient evidence of a current session.
- Completed-session selection now uses the NYSE exchange calendar, including
  weekends, holidays and early closes; a calendar date is not a trading session.
- Exit code 2 now includes same-cycle preflight symbol/provider errors in the
  operational status. Old diagnostic failures are not attributed to a new cycle.

No strategy parameters, FH/entry thresholds, SGOV allocation authority,
execution switches, schedules, or existing trades were changed. All broker
execution and live-trading flags remain disabled.

## Purchase audit
PLTU's assigned Primary is PLTR BigBeluga Range on completed one-hour bars.
Latest refreshed entry evidence still has no green-arrow buy (30/100); FH passes
at 81.12. Buying PLTU in Dividend is not authority to buy it in Swing.
QQQ/TQQQ and SOXL also lack a buy trigger; their separate six-check ETF-health
assessment lacks verified evidence. Those pending checks are visible and remain
blocking rather than being replaced with invented scores.

## Verification
80 targeted tests pass, covering preflight isolation, missing required data,
held-symbol requirements, stale successful provider responses, detailed exit
status, assigned entry scoring, shared SGOV pooling, allocation, paper execution
and authority alignment. An older SGOV test fixture was missing the AVAILABLE
entry-evidence flag required by the deployed gate; the fixture now supplies it.
An operational recovery cycle uses the unchanged paper-only launcher and lock.
Results and timestamps remain in the deployment's runtime reports, not this
source backup. Historical missed entries are not fabricated.
