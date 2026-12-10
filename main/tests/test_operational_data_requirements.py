import json
from pathlib import Path
from datetime import date,datetime,timezone
from types import SimpleNamespace as S
from unittest.mock import patch
from swing_trade_bot.swing_market_data_refresh import required_operational_symbols,build_market_data_refresh_status
from swing_trade_bot.data_download import DownloadRun,DownloadSummary,_update_symbol,OHLCVBar
from swing_trade_bot.swing_operational_runtime import run_operational_cycle

def summary(symbol,error=None):
 return DownloadSummary(symbol,300,date(2025,1,1),date(2026,12,9),True,error=error,is_stale=bool(error))
def test_unrelated_discovery_failure_does_not_block_active_primary():
 r=DownloadRun((summary("IREN","bad candle"),summary("PLTR")), "valid",True)
 d=build_market_data_refresh_status(r,required_symbols=("PLTR",))
 assert d["status"]=="AVAILABLE"
 assert d["failed_symbols"]==[]
 assert d["nonblocking_failed_symbols"]==["IREN"]
 assert next(x for x in d["symbols"] if x["symbol"]=="IREN")["error"]=="bad candle"
def test_active_failure_and_missing_required_symbol_still_block():
 for rows in [(summary("PLTR","bad candle"),),(summary("IREN"),)]:
  d=build_market_data_refresh_status(DownloadRun(rows,"valid",True),required_symbols=("PLTR",))
  assert d["status"]=="BLOCKED" and d["failed_symbols"]==["PLTR"]
def test_registry_and_held_positions_define_required_universe(tmp_path):
 (tmp_path/"configs").mkdir()
 (tmp_path/"configs/frozen_strategy_assignments.json").write_text("{}")
 ledger=tmp_path/"results/paper_ledger";ledger.mkdir(parents=True)
 (ledger/"open_positions.json").write_text(json.dumps({"paper_trade_mode":True,"positions":[{"symbol":"IRE"}]}))
 stacks=[S(symbol="PLTU",primary=S(enabled=True,signal_symbol="PLTR")),
         S(symbol="IRE",primary=S(enabled=False,signal_symbol="IREN"))]
 with patch("swing_trade_bot.frozen_strategy_assignment_registry.load_frozen_symbol_stacks",return_value=stacks):
  assert required_operational_symbols(tmp_path,("IREN",))==("IRE","IREN","PLTR","QQQ","SPY")
 (ledger/"open_positions.json").write_text(json.dumps({"paper_trade_mode":True,"positions":[]}))
 with patch("swing_trade_bot.frozen_strategy_assignment_registry.load_frozen_symbol_stacks",return_value=stacks):
  assert required_operational_symbols(tmp_path,("IREN",))==("PLTR","QQQ","SPY")
def test_older_provider_history_is_not_marked_fresh(tmp_path):
 old=[OHLCVBar(date(2026,12,8),10,11,9,10,100.)]
 with patch("swing_trade_bot.data_download._download_yahoo",return_value=old),patch("swing_trade_bot.data_download._download_yahoo_chart",return_value=old),patch("swing_trade_bot.data_download._download_stooq",return_value=old):
  r=_update_symbol("IREN",tmp_path,start=date(2025,1,1),end=date(2026,12,9),refresh=False,import_dir=None,max_cache_age_days=1,completed_through=date(2026,12,9))
 assert not r.updated and r.error and "before required completed session" in r.error
 assert not (tmp_path/"IREN.csv").exists()
def test_exit_two_names_same_cycle_failure(tmp_path):
 out=tmp_path/"results";out.mkdir()
 def fail():
  stamp=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
  (out/"market_data_refresh_status.json").write_text(json.dumps({"status":"BLOCKED","generated_at_utc":stamp,"failed_symbols":["IREN"],"symbols":[{"symbol":"IREN","error":"invalid OHLCV"}]}))
  return 2
 assert run_operational_cycle(root=tmp_path,run_cycle=fail)==2
 report=json.loads((out/"operational_runtime_status.json").read_text())
 assert "IREN: invalid OHLCV" in report["error"]

def test_completed_session_uses_exchange_calendar():
 from swing_trade_bot.swing_market_data_refresh import latest_completed_session
 from zoneinfo import ZoneInfo
 ny=ZoneInfo("America/New_York")
 # Sunday, Monday before open, holiday, and an early-close afternoon.
 cases=[(datetime(2026,12,6,12,tzinfo=ny),date(2026,12,4)),
        (datetime(2026,12,7,10,tzinfo=ny),date(2026,12,4)),
        (datetime(2026,11,26,17,tzinfo=ny),date(2026,11,25)),
        (datetime(2026,11,27,14,tzinfo=ny),date(2026,11,27)),
        (datetime(2026,12,9,16,1,tzinfo=ny),date(2026,12,9))]
 for now,expected in cases:assert latest_completed_session(now)==expected
