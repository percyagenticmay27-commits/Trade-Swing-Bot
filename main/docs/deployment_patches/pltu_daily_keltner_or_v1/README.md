# PLTU BigBeluga OR Daily Keltner entry
Effective December 19, 2026, paper-only. User selected PLTU's own daily chart.
BigBeluga remains PLTR 1H with its exact existing filters. If it has a confirmed
entry, it wins. Otherwise PLTU's completed daily close above its upper Keltner
channel qualifies independently. No score is added across the two alternatives.

Daily Keltner uses existing OHLC4 Wilder RMA length 14 / factor 1.0.
It is an UPPER_CLOSE setup, so it can qualify while already above the band;
it does not fabricate a fresh crossover. No extra BigBeluga ATR/chop gate is
applied to this alternate branch. Entry scoring is 100/100 when its own condition
passes, otherwise the original BigBeluga component score remains visible.
FH, shared cash allocation, paper execution, veto and existing risk protection remain.

One PLTU position is shared by both routes. The entry reason includes
PLTU_DAILY_KELTNER; management recovers ownership from the actual originating BUY.
Keltner entries use completed daily close below the upper band as their technical
exit. BigBeluga entries retain BigBeluga exits. Raw-price catastrophic stops and
profit protection remain active regardless of entry branch. Exits and entries
use next observed chart-bar opening prices under the existing paper workflow.

Only complete NY sessions count, including early-close calendar handling.
Future rows cannot enter earlier decisions. Daily confirmation arms only once
on its newly completed session; missing/stale daily evidence cannot invent a signal.
Installation does not insert a Friday trade or buy merely from a screenshot.
Once fresh evidence and current governed allocation are present, the currently
qualified completed daily UPPER_CLOSE setup may arm once. It records a not_before
authorization time and can fill only at an observed chart-bucket open at/after
that time. It never backdates to Friday or an earlier session opening price.
Subsequent new completed daily confirmations may also arm, once per daily bar.
The original strategy ID continues to own PLTU's allocation; entry_branch and
trade reason distinguish Keltner from BigBeluga. Historical frozen checkpoint
metrics describe BigBeluga only; do not attribute them to the OR extension.
No inverse symbol or other strategy inherits this PLTU-only alternative.

## Deployment backup
This patch is against the deployed December19 pre-change baseline, whose per-file hashes are in manifest.json. It preserves unrelated local edits. Apply from repository root only after checking those hashes. Captured market data, ledgers and credentials are excluded.
