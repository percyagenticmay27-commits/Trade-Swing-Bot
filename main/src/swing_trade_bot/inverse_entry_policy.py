"""Explicit five-symbol user-authorized Entry-only paper qualification."""
from __future__ import annotations
import json,math
from pathlib import Path
from dataclasses import replace
from .promotion_readiness_engine import GateResult

ALLOWED_SYMBOLS=frozenset({"NVD","PLTZ","DAMD","AMZO","MSTZ"})
POLICY="INVERSE_ENTRY_ONLY_V1_20261209"
def load_policy(root):
 path=Path(root)/"configs/inverse_entry_only.json"
 if not path.exists():return {}
 d=json.loads(path.read_text())
 if d.get("strategy_id")!="SWING-001" or d.get("paper_trade_mode") is not True or d.get("policy_version")!=POLICY:
  raise ValueError("INVALID_INVERSE_ENTRY_POLICY")
 if d.get("signal_policy")!="INVERSE_ETF_NATIVE_CHART" or d.get("qualification_policy")!="ENTRY_ONLY":
  raise ValueError("INVALID_INVERSE_SIGNAL_POLICY")
 rows=d.get("symbols")
 if not isinstance(rows,dict) or not rows or not set(rows)<=ALLOWED_SYMBOLS:
  raise ValueError("INVERSE_POLICY_SCOPE_INVALID")
 for symbol,row in rows.items():
  if not isinstance(row,dict) or not row.get("strategy_id") or not row.get("underlying"):
   raise ValueError("INVERSE_POLICY_ASSIGNMENT_REQUIRED")
 return rows

def append_watchlist(payload,root):
 policies=load_policy(root)
 if not policies:return payload
 rows=[dict(r) for r in payload["rows"] if r.get("underlying_symbol") not in policies]
 for symbol,policy in sorted(policies.items()):
  rows.append(dict(underlying_symbol=symbol,leveraged_symbol=symbol,
   reference_underlying_symbol=policy["underlying"],long_counterpart_symbol=policy["long_vehicle"],
   watchlist_status="WATCHLIST",capacity_status="ACTIVE",candidate_source="USER_INVERSE_ENTRY_ONLY",
   qualification_policy=POLICY,financial_health_policy="IGNORED_BY_USER",
   assigned_strategy_id=policy["strategy_id"],signal_symbol=symbol,
   financial_health_score=None,source_confluence_score=0,source_count=0,
   institutional_source_count=0,youtube_source_count=0,theme_momentum_score=None,
   composite_score=0,watchlist_rank=None,high_priority_rank=None,themes="Inverse Single Stock"))
 return {**payload,"rows":rows,"inverse_entry_only_symbols":sorted(policies)}

def entry_passed(row):
 score=row.get("entry_score")
 return (row.get("evidence_status")=="AVAILABLE" and row.get("evidence_freshness")=="FRESH"
  and row.get("entry_score_gate_passed") is True and row.get("confirmed_buy_signal") is True
  and isinstance(score,(int,float)) and math.isfinite(score) and score>=70)

def apply_readiness(prior,root):
 if prior.underlying_symbol not in load_policy(root):return prior
 def ignored(name):
  old=getattr(prior,name)
  return replace(old,status="IGNORED",reason="User-authorized Entry-only inverse policy; not a qualification gate",
                 evidence_source="configs/inverse_entry_only.json")
 ready=prior.lifecycle_status=="WATCHLIST" and prior.entry.status=="PASS"
 return replace(prior,financial_health=ignored("financial_health"),trusted_sources=ignored("trusted_sources"),
  theme_strength=ignored("theme_strength"),opportunity_quality=ignored("opportunity_quality"),
  thesis_integrity=ignored("thesis_integrity"),promotion_ready=ready,
  blocking_reasons=() if ready else ("entry: "+prior.entry.reason,))
