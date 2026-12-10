import copy,json,csv
from pathlib import Path
import pytest
from swing_trade_bot.inverse_entry_policy import load_policy,append_watchlist,POLICY,ALLOWED_SYMBOLS
from swing_trade_bot.committee_allocation_eligibility import build_committee_allocation_eligibility
from swing_trade_bot.promotion_readiness_runtime import build_promotion_readiness_from_runtime
from swing_trade_bot.governed_allocation_bridge import _filtered_inputs
from swing_trade_bot.data_tools import required_bars_for_symbol

def write(path,value):
 path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(value))
def seed(root):
 write(root/"configs/inverse_entry_only.json",dict(strategy_id="SWING-001",paper_trade_mode=True,policy_version=POLICY,signal_policy="INVERSE_ETF_NATIVE_CHART",qualification_policy="ENTRY_ONLY",
  symbols={"NVD":dict(underlying="NVDA",long_vehicle="NVDX",strategy_id="NVD_PRIMARY")}))
 results=root/"results";results.mkdir(exist_ok=True)
 payload=append_watchlist({"rows":[dict(underlying_symbol="NVDA",leveraged_symbol="NVDX",capacity_status="ACTIVE",watchlist_status="WATCHLIST",financial_health_score=10)]},root)
 write(results/"watchlist_report.json",payload)
 write(results/"opportunity_quality_report.json",{"rows":[dict(symbol=s,opportunity_quality_score=0) for s in ["NVD","NVDA"]]})
 write(results/"entry_score_report.json",{"policy_version":"ASSIGNED_PRIMARY_ENTRY_V2","rows":[dict(symbol="NVD",strategy_id="NVD_PRIMARY",signal_symbol="NVD",vehicle_symbol="NVD",
  entry_score=100,entry_score_gate_passed=True,confirmed_buy_signal=True,evidence_status="AVAILABLE",evidence_freshness="FRESH")]})
 return results
def test_watchlist_persists_once_and_does_not_promote_underlying(tmp_path):
 r=seed(tmp_path)
 original=json.loads((r/"watchlist_report.json").read_text())
 second=append_watchlist(original,tmp_path)
 assert len(second["rows"])==2
 n=next(x for x in second["rows"] if x["underlying_symbol"]=="NVD")
 assert n["signal_symbol"]=="NVD" and n["financial_health_score"] is None
 assert next(x for x in second["rows"] if x["underlying_symbol"]=="NVDA")["financial_health_score"]==10
def test_entry_only_eligibility_and_normal_fh_gate(tmp_path):
 r=seed(tmp_path)
 write(r/"promotion_readiness_report.json",{"results":[dict(underlying_symbol=s,financial_health={"status":"FAIL"},entry={"status":"PASS"}) for s in ["NVD","NVDA"]]})
 report=build_committee_allocation_eligibility(r)
 n=next(x for x in report["rows"] if x["symbol"]=="NVD")
 normal=next(x for x in report["rows"] if x["symbol"]=="NVDA")
 assert n["eligible_for_allocation"] and n["financial_health_status"]=="IGNORED"
 assert not normal["eligible_for_allocation"]
@pytest.mark.parametrize("field,value",[("entry_score_gate_passed",False),("confirmed_buy_signal",False),("entry_score",30),("evidence_status","PENDING"),("evidence_freshness","STALE"),("strategy_id","LONG_PRIMARY"),("signal_symbol","NVDA")])
def test_no_false_entry_from_score_or_wrong_chart(tmp_path,field,value):
 r=seed(tmp_path);p=r/"entry_score_report.json";d=json.loads(p.read_text());d["rows"][0][field]=value;write(p,d)
 n=next(x for x in build_committee_allocation_eligibility(r)["rows"] if x["symbol"]=="NVD")
 assert not n["eligible_for_allocation"]
def test_readiness_fh_is_ignored_not_a_fabricated_pass(tmp_path):
 r=seed(tmp_path)
 rows=build_promotion_readiness_from_runtime(r,theme_strength_path=tmp_path/"missing")
 n=next(x for x in rows if x.underlying_symbol=="NVD")
 assert n.financial_health.status=="IGNORED" and n.financial_health.value is None
 assert n.promotion_ready and not n.blocking_reasons
 normal=next(x for x in rows if x.underlying_symbol=="NVDA")
 assert normal.financial_health.status=="FAIL" and not normal.promotion_ready
def test_bad_scope_does_not_allow_another_symbol(tmp_path):
 seed(tmp_path);p=tmp_path/"configs/inverse_entry_only.json";d=json.loads(p.read_text());d["symbols"]["NVDA"]=d["symbols"]["NVD"];write(p,d)
 with pytest.raises(ValueError,match="SCOPE"):load_policy(tmp_path)
def test_missing_policy_does_not_enable_exception(tmp_path):
 assert not load_policy(tmp_path)
def test_confidence_is_sizing_only_for_special_symbol(tmp_path):
 r=seed(tmp_path)
 c=r/"confidence.csv";c.write_text("symbol,confidence,win_rate,profit_factor,trade_count\nNVD,WATCHLIST,,,0\n")
 s=r/"strategy.csv";s.write_text("symbol,active_strategy\nNVD,LEGACY\n")
 with _filtered_inputs(results_dir=r,watchlist_path=r/"watchlist_report.json",confidence_csv=c,strategy_path=s,symbols={"NVD"},frozen_primaries={"NVD":"NVD_PRIMARY"}) as paths:
  row=list(csv.DictReader(paths["confidence"].open()))[0]
  assert row["confidence"]=="LOW" and row["trade_count"]=="0" and row["win_rate"]==""
def test_inverse_warmup_does_not_require_a_year_of_listing():
 for symbol in ALLOWED_SYMBOLS:assert required_bars_for_symbol(symbol)==50
 assert required_bars_for_symbol("NVDA")==252
def test_deployment_strategy_clones_match_long_counterparts():
 root=Path(__file__).resolve().parents[1]
 d=json.loads((root/"configs/frozen_strategy_assignments.json").read_text())
 specs={x["strategy_id"]:x for x in d["strategies"]}
 stacks={x["symbol"]:specs[x["primary_strategy_id"]] for x in d["symbols"]}
 for inverse,long in [("NVD","NVDX"),("PLTZ","PLTU"),("DAMD","AMDL"),("AMZO","AMZU")]:
  a,b=stacks[inverse],stacks[long]
  assert (a["engine_id"],a["timeframe"],a["parameters"],a["catastrophic_stop_percent"])==(b["engine_id"],b["timeframe"],b["parameters"],b["catastrophic_stop_percent"])
  assert a["signal_symbol"]==a["vehicle_symbol"]==inverse
 assert stacks["MSTZ"]["parameters"]==stacks["NEBX"]["parameters"]
