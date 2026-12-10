# User-authorized inverse ETF Entry-only watchlist

Five symbols only: NVD, PLTZ, DAMD, AMZO, MSTZ.
Paper trading only; all live/broker/order/capital-movement switches remain off.

Each strategy uses the inverse ETF's own real native chart and buys ETF shares.
No bearish stock trigger is substituted, no sign flip is inferred and no long
counterpart's price history is used as the inverse signal.

| Inverse | Reference company | Copied long assignment | Engine | Timeframe |
| --- | --- | --- | --- | --- |
| NVD | NVDA | NVDX | STRATEGY_F | 1H |
| PLTZ | PLTR | PLTU | BIGBELUGA_RANGE | 1H |
| DAMD | AMD | AMDL | C2_RECON | 1H |
| AMZO | AMZN | AMZU | KELTNER_LONG | 4H |
| MSTZ | MSTR | Approved default, no existing MSTR stack | KELTNER_LONG | DAILY |

The first four are exact snapshots of their long counterpart's current engine,
timeframe, parameters and catastrophic stop. MSTZ copies the deployed Daily
Keltner default: OHLC4, Wilder RMA, length 14, multiplier 1.0, UPPER_CLOSE entry
and UPPER exit. Copies are explicit assignments, not ongoing auto-synchronization.

## Qualification and sizing

configs/inverse_entry_only.json is the scoped authority. A symbol outside the
five-name allowlist cannot receive the exception even if a watchlist row claims it.
Every scheduled watchlist rebuild appends/replaces these five once, so Enterprise
discovery refresh cannot remove them. Candidate identity is the inverse ticker;
reference_underlying_symbol carries the company separately.

FH and the other non-entry qualification assessments display IGNORED, never a
manufactured PASS or invented numeric FH score. Allocation requires authentic
AVAILABLE/FRESH assigned Entry evidence, confirmed buy, entry gate true,
score >=70, and exact strategy/vehicle/native signal identity.
Standard symbols still require their normal FH and Entry gates.

Confidence performance remains honestly reported. For these five only, allocation
uses the existing LOW tier cap, 7% per position, as sizing rather than a confidence
eligibility veto. Capital availability, exposure caps, real market-data validity,
stops, profit protection, observed execution timing and paper-only boundaries
remain enforced. OQ does not veto or rank these five; their Entry Score supplies
their allocation ranking value. No additional capital is created.

Native daily context needs 50 completed bars, not a 252-day listing-age veto;
intraday engine readiness still requires every real indicator warmup condition.
New strategy execution is initialized at the latest completed bar, with no
retroactive entries and no historical synthetic performance.

## Validation

Tests cover exact cloned assignments, stable watchlist persistence, ignored FH,
unchanged standard FH failures, stale/missing/wrong-chart/wrong-strategy entry
rejection, strict five-symbol scope, LOW sizing with honest empty WR/PF history,
native warmup and existing allocation/execution pathways. Two old orchestration
fixtures were isolated from real upstream Enterprise I/O; both also failed
against the pre-change module before fixture correction.
