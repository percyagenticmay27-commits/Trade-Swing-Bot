import json
from dataclasses import replace
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace
import pytest

from swing_trade_bot import data_download as download, data_tools, swing_market_data_refresh as refresh
from swing_trade_bot.symbol_data_isolation import entry_data_block, POLICY

def summary(symbol, rows=300):
    return download.DownloadSummary(symbol, rows, date(2025,1,1), date(2026,12,21), True)

def validation(tmp, symbol, rows=300, issues=(), exists=True):
    return data_tools.SymbolValidation(symbol, tmp / f"{symbol}.csv", exists,
        row_count=rows, required_bars=252, invalid_rows=issues)

def write_preflight(root, failed=("ANTO",), eligible=("SPY",), required=None):
    p=root/"results/market_data_refresh_status.json";p.parent.mkdir(parents=True,exist_ok=True)
    payload={"symbol_isolation_policy":POLICY,
        "generated_at_utc":datetime.now(timezone.utc).isoformat(),
        "required_symbols":list(required or (*failed,*eligible)), "eligible_symbols":list(eligible),
        "events":[{"symbol":s,"reason_code":"TOO_FEW_BARS"} for s in failed]}
    p.write_text(json.dumps(payload));return p

def test_anto_20_bars_is_quarantined_not_global_failure(tmp_path):
    vals=[validation(tmp_path,"ANTO",20,("file: expected at least 252 rows, found 20",)),
          validation(tmp_path,"SPY")]
    run=download.DownloadRun((summary("ANTO",20),summary("SPY")),"ANTO too short",False)
    report=refresh.build_market_data_refresh_status(run,required_symbols=("ANTO","SPY"),validations=vals)
    assert report["status"]=="PARTIAL"
    assert report["cycle_continuation_allowed"] is True
    assert report["eligible_symbols"]==["SPY"]
    assert report["failed_symbols"]==["ANTO"]
    assert report["events"][0]["reason_code"]=="TOO_FEW_BARS"
    assert report["events"][0]["actual_bars"]==20
    assert report["events"][0]["required_bars"]==252

def test_all_invalid_continues_bookkeeping_without_entry_authority(tmp_path):
    v=validation(tmp_path,"ANTO",20,("file: expected at least 252 rows, found 20",))
    run=download.DownloadRun((summary("ANTO",20),),"short",False)
    report=refresh.build_market_data_refresh_status(run,required_symbols=("ANTO",),validations=[v])
    assert report["status"]=="BLOCKED"
    assert report["eligible_symbols"]==[]
    assert report["cycle_continuation_allowed"] is True
    assert report["market_data_dependent_publication_allowed"] is False

@pytest.mark.parametrize("bad",["provider", "stale", "missing", "invalid"])
def test_symbol_failure_reasons_never_hide_healthy_input(tmp_path,bad):
    s=summary("ANTO");v=validation(tmp_path,"ANTO")
    if bad=="provider":s=replace(s,error="provider offline")
    elif bad=="stale":s=replace(s,is_stale=True)
    elif bad=="missing":v=replace(v,exists=False)
    else:v=replace(v,invalid_rows=("row 2: high must be >= open and close",))
    run=download.DownloadRun((s,summary("SPY")),"details",False)
    report=refresh.build_market_data_refresh_status(run,required_symbols=("ANTO","SPY"),
        validations=[v,validation(tmp_path,"SPY")])
    assert report["failed_symbols"]==["ANTO"]
    assert report["eligible_symbols"]==["SPY"]
    assert report["events"][0]["reason_code"]=={
        "provider":"SYMBOL_REFRESH_ERROR","stale":"STALE_HISTORY",
        "missing":"MISSING_HISTORY","invalid":"INVALID_HISTORY"}[bad]

def test_one_download_exception_does_not_stop_later_symbol(tmp_path,monkeypatch):
    calls=[]
    def update(symbol,*a,**kw):
        calls.append(symbol)
        if symbol=="ANTO":raise RuntimeError("bad provider response")
        return summary(symbol)
    monkeypatch.setattr(download,"_update_symbol",update)
    monkeypatch.setattr(download,"validate_data_directory",lambda *a,**kw:[])
    run=download.build_historical_data(tmp_path,symbols=("ANTO","SPY"))
    assert calls==["ANTO","SPY"]
    assert "SYMBOL_REFRESH_ERROR" in run.summaries[0].error
    assert run.summaries[1].error is None

def test_unreadable_validation_does_not_stop_other_symbols(tmp_path,monkeypatch):
    calls=[]
    def validate(symbol,path,**kw):
        calls.append(symbol)
        if symbol=="ANTO":raise PermissionError("not readable")
        return validation(tmp_path,symbol)
    monkeypatch.setattr(data_tools,"_validate_symbol_csv",validate)
    rows=data_tools.validate_data_directory(tmp_path,symbols=("ANTO","SPY"))
    assert calls==["ANTO","SPY"]
    assert not rows[0].is_valid and rows[1].is_valid
    assert "VALIDATION_ERROR" in rows[0].invalid_rows[0]

def test_only_failed_dependency_blocks_and_recovery_is_automatic(tmp_path):
    write_preflight(tmp_path)
    assert entry_data_block(tmp_path,"ANTO","ANTO")["reason_code"]=="TOO_FEW_BARS"
    assert entry_data_block(tmp_path,"SPY","SOXL") is None
    write_preflight(tmp_path,failed=(),eligible=("ANTO","SPY"))
    assert entry_data_block(tmp_path,"ANTO") is None

def test_stale_or_corrupt_preflight_cannot_authorize_entry(tmp_path):
    p=write_preflight(tmp_path)
    d=json.loads(p.read_text());d["generated_at_utc"]=(datetime.now(timezone.utc)-timedelta(days=2)).isoformat()
    p.write_text(json.dumps(d))
    assert entry_data_block(tmp_path,"SPY")["reason_code"]=="STALE_PREFLIGHT"
    p.write_text("{")
    assert entry_data_block(tmp_path,"SPY")["reason_code"]=="INVALID_PREFLIGHT"

def test_entry_boundary_blocks_buy_but_allows_exit(tmp_path):
    from test_frozen_primary_paper_execution import _config, _ledger
    from swing_trade_bot.frozen_primary_paper_execution import FrozenPrimaryExecutionEvent, execute_frozen_primary_event
    cfg=tmp_path/"configs/frozen.json";_config(cfg)
    ledger=_ledger(tmp_path,with_position=False)
    write_preflight(tmp_path,failed=("SOXL",),eligible=("SPY",))
    buy=FrozenPrimaryExecutionEvent("SOXL","SOXL_PRIMARY","BUY",
        "2026-12-22T11:00:00-05:00",100,"TEST",1000)
    before=(ledger/"open_positions.json").read_bytes()
    with pytest.raises(ValueError,match="TOO_FEW_BARS"):
        execute_frozen_primary_event(buy,config_path=cfg,ledger_dir=ledger)
    assert (ledger/"open_positions.json").read_bytes()==before
    _ledger(tmp_path,with_position=True)
    sell=replace(buy,side="SELL",target_notional=None)
    result=execute_frozen_primary_event(sell,config_path=cfg,ledger_dir=ledger)
    assert result["status"]=="PAPER_POSITION_CLOSED"

def test_pending_buy_discarded_and_cursor_advanced_during_quarantine(tmp_path,monkeypatch):
    import swing_trade_bot.frozen_primary_signal_execution_workflow as workflow
    from test_frozen_primary_signal_execution_workflow import _config, _ledger, _intraday, _write_json, PRIMARY
    cfg=tmp_path/"configs/frozen.json";_config(cfg)
    intraday=tmp_path/"intraday";_intraday(intraday/"SOXL.csv",hours=3)
    ledger=tmp_path/"ledger";_ledger(ledger,open_position=False)
    state=tmp_path/"state.json"
    _write_json(state,{"paper_trade_mode":True,"symbols":{"SOXL":{
        "strategy_id":PRIMARY,"last_processed_chart_bar":"2026-09-01T09:30:00-04:00",
        "pending_signal":{"side":"BUY","reason":"OLD_SETUP"},"allocation_notional":1000}}})
    write_preflight(tmp_path,failed=("SOXL",),eligible=("SPY",))
    monkeypatch.setattr(workflow,"evaluate_frozen_signal",lambda *a,**kw:SimpleNamespace(entry_signal=True,exit_signal=False,diagnostics={}))
    args=dict(config_path=cfg,intraday_dir=intraday,ledger_dir=ledger,
        state_path=state,report_path=tmp_path/"report.json")
    result=workflow.run_frozen_primary_signal_execution(**args)
    row=result["rows"][0]
    assert row["reason_code"]=="TOO_FEW_BARS"
    assert row["executed_events"]==[]
    assert row["pending_signal"] is None
    assert row["last_processed_chart_bar"]=="2026-09-01T10:30:00-04:00"
    write_preflight(tmp_path,failed=(),eligible=("SOXL","SPY"))
    result=workflow.run_frozen_primary_signal_execution(**args)
    assert result["rows"][0]["executed_events"]==[]

def test_engine_exception_on_first_symbol_still_processes_second(tmp_path,monkeypatch):
    import swing_trade_bot.frozen_primary_signal_execution_workflow as workflow
    from test_frozen_primary_signal_execution_workflow import _config, _ledger, _intraday, _write_json, PRIMARY
    cfg=tmp_path/"configs/frozen.json";_config(cfg)
    data=json.loads(cfg.read_text())
    symbol=dict(data["symbols"][0]);symbol["symbol"]="SPY";symbol["primary_strategy_id"]="SPY_PRIMARY";symbol["shadow_strategy_ids"]=[]
    data["symbols"].append(symbol)
    spec=dict(data["strategies"][0]);spec.update(strategy_id="SPY_PRIMARY",signal_symbol="SPY",vehicle_symbol="SPY")
    data["strategies"].append(spec);cfg.write_text(json.dumps(data))
    intraday=tmp_path/"intraday";_intraday(intraday/"SOXL.csv",hours=3);_intraday(intraday/"SPY.csv",hours=3)
    ledger=tmp_path/"ledger";_ledger(ledger,open_position=False)
    state=tmp_path/"state.json"
    _write_json(state,{"paper_trade_mode":True,"symbols":{
        "SOXL":{"strategy_id":PRIMARY,"last_processed_chart_bar":"2026-09-01T09:30:00-04:00",
            "pending_signal":None,"allocation_notional":1000}}})
    monkeypatch.setattr(workflow,"_process_symbol",lambda **kw: (_ for _ in ()).throw(IndexError("engine malformed data")))
    result=workflow.run_frozen_primary_signal_execution(config_path=cfg,intraday_dir=intraday,
        ledger_dir=ledger,state_path=state,report_path=tmp_path/"report.json")
    assert result["rows"][0]["reason_code"]=="SYMBOL_EXECUTION_ERROR"
    assert result["rows"][1]["symbol"]=="SPY"
    assert result["rows"][1]["status"]=="BASELINE_INITIALIZED"

def test_partial_cycle_status_is_visible_and_old_events_are_not_reused(tmp_path,monkeypatch):
    import swing_trade_bot.swing_operational_runtime as runtime
    from test_swing_operational_runtime import _write_inputs
    _write_inputs(tmp_path)
    monkeypatch.setattr(runtime,"build_runtime_evidence_authority_audit",lambda *a:{"overall_status":"PASS"})
    def cycle():
        p=write_preflight(tmp_path);d=json.loads(p.read_text());d["status"]="PARTIAL";p.write_text(json.dumps(d));return 0
    assert runtime.run_operational_cycle(root=tmp_path,run_cycle=cycle)==0
    status=json.loads((tmp_path/"results/operational_runtime_status.json").read_text())
    assert status["status"]=="SUCCESS_WITH_SYMBOL_ERRORS"
    assert status["symbol_events"][0]["reason_code"]=="TOO_FEW_BARS"
    p=tmp_path/"results/market_data_refresh_status.json";d=json.loads(p.read_text());d["generated_at_utc"]="2000-01-01T00:00:00Z";p.write_text(json.dumps(d))
    assert runtime.run_operational_cycle(root=tmp_path,run_cycle=lambda:0)==0
    status=json.loads((tmp_path/"results/operational_runtime_status.json").read_text())
    assert status["status"]=="SUCCESS"


def test_missing_validation_is_never_treated_as_healthy(tmp_path):
    run=download.DownloadRun((summary("ANTO"),summary("SPY")),"empty",True)
    report=refresh.build_market_data_refresh_status(run,required_symbols=("ANTO","SPY"),
        validations=[validation(tmp_path,"SPY")])
    assert report["failed_symbols"]==["ANTO"]
    assert report["events"][0]["reason_code"]=="MISSING_VALIDATION"
    assert report["symbols"][0]["entry_eligible"] is False

def test_intraday_provider_failure_blocks_only_its_dependencies(tmp_path):
    write_preflight(tmp_path,failed=(),eligible=("ANTO","SPY"))
    p=tmp_path/"results/intraday_market_data_refresh_status.json"
    p.write_text(json.dumps({"symbols":[{"symbol":"ANTO","status":"BLOCKED","error":"provider unavailable"},
        {"symbol":"SPY","status":"AVAILABLE"}]}))
    assert entry_data_block(tmp_path,"ANTO")["reason_code"]=="INTRADAY_REFRESH_ERROR"
    assert entry_data_block(tmp_path,"SPY") is None

@pytest.mark.parametrize("bad_value",["NaN","inf","-inf"])
def test_nonfinite_prices_are_rejected(bad_value):
    _,issues=data_tools._validate_row({"date":"2026-12-21","open":"1","high":bad_value,
        "low":"1","close":"1","volume":"10"},2)
    assert any("high must be positive" in v for v in issues)


def test_missing_intraday_clears_pending_buy_before_recovery(tmp_path,monkeypatch):
    import swing_trade_bot.frozen_primary_signal_execution_workflow as workflow
    from test_frozen_primary_signal_execution_workflow import _config, _ledger, _intraday, _write_json, PRIMARY
    cfg=tmp_path/"configs/frozen.json";_config(cfg)
    ledger=tmp_path/"ledger";_ledger(ledger,open_position=False)
    state=tmp_path/"state.json";intraday=tmp_path/"intraday"
    _write_json(state,{"paper_trade_mode":True,"symbols":{"SOXL":{
        "strategy_id":PRIMARY,"last_processed_chart_bar":"2026-09-01T09:30:00-04:00",
        "pending_signal":{"side":"BUY","reason":"OLD_SETUP"},"allocation_notional":1000}}})
    write_preflight(tmp_path,failed=("SOXL",),eligible=("SPY",))
    args=dict(config_path=cfg,intraday_dir=intraday,ledger_dir=ledger,
        state_path=state,report_path=tmp_path/"report.json")
    result=workflow.run_frozen_primary_signal_execution(**args)
    assert result["rows"][0]["reason_code"]=="TOO_FEW_BARS"
    assert json.loads(state.read_text())["symbols"]["SOXL"]["pending_signal"] is None
    _intraday(intraday/"SOXL.csv",hours=3)
    write_preflight(tmp_path,failed=(),eligible=("SOXL","SPY"))
    monkeypatch.setattr(workflow,"evaluate_frozen_signal",lambda *a,**kw:SimpleNamespace(entry_signal=True,exit_signal=False,diagnostics={}))
    result=workflow.run_frozen_primary_signal_execution(**args)
    assert result["rows"][0]["reason_code"]=="DATA_RECOVERY_REBASELINE"
    assert result["rows"][0]["executed_events"]==[]
    assert result["rows"][0]["pending_signal"] is None
