"""Entry scores from current assigned primary engines; no execution side effects."""
from datetime import datetime, timezone
from pathlib import Path
from .frozen_strategy_assignment_registry import load_frozen_symbol_stacks
from .frozen_ai_signal_engines import evaluate_frozen_signal
from .intraday_chart_bars import load_intraday_csv, regular_session_rows, build_chart_bars
from .frozen_primary_signal_execution_workflow import _completed_chart_bars

def score_decision(symbol, primary, decision, bar):
    d=dict(decision.diagnostics);params=dict(primary.parameters)
    if d.get('ready') is not True:
        raise ValueError('Assigned strategy indicators are not ready')
    checks={}
    # Preserve the assigned engine and its configuration exactly.
    specs=[('chop_max','chop','<'),('adx_min','adx','>'),
           ('atr_pct_min','atr_pct','>'),('rsi_min','rsi','>'),
           ('hma_entry','entry_hma','price>'),('hma_length','hma','price>')]
    for key,metric,op in specs:
        limit=float(params.get(key,0) or 0)
        if limit<=0:continue
        value=d.get(metric)
        if value is None:raise ValueError('Missing configured filter evidence: '+key)
        passed=(value<limit if op=='<' else value>limit if op=='>' else bar.close>value)
        checks[key]={'passed':passed,'value':value,'configured_value':limit,'comparison':op}
    return checks

def build_assigned_report(results_root, data_root, symbols):
    root=Path(results_root).resolve().parent
    stacks=load_frozen_symbol_stacks(root/'configs/frozen_strategy_assignments.json')
    assigned={s.primary.signal_symbol:s.primary for s in stacks}
    rows=[]
    for symbol in symbols:
        row={'symbol':symbol,'entry_score':None,'entry_minimum':70.0,
             'entry_score_gate_passed':False,'entry_status':'EVIDENCE_PENDING',
             'evidence_status':'PENDING','components':{},'completed_bar_date':None,
             'bar_status':'UNKNOWN','error':None}
        try:
            p=assigned.get(symbol)
            if p is None or not p.enabled:raise ValueError('Missing enabled assigned primary strategy')
            from .symbol_data_isolation import entry_data_block
            block = entry_data_block(root, p.signal_symbol, p.vehicle_symbol)
            if block:
                row.update(reason_code=block["reason_code"], data_event=block)
                raise ValueError("ENTRY_DATA_QUARANTINED: " + block["reason_code"])
            row.update(strategy_id=p.strategy_id,engine_id=p.engine_id,timeframe=p.timeframe,
                       signal_symbol=p.signal_symbol,vehicle_symbol=p.vehicle_symbol,
                       configured_parameters=dict(p.parameters))
            raw=regular_session_rows(load_intraday_csv(Path(data_root)/'intraday'/f'{symbol}.csv',source_timezone='America/New_York'))
            from zoneinfo import ZoneInfo
            now=datetime.now(ZoneInfo('America/New_York'))
            expected=now.date()
            if now.hour<9 or (now.hour==9 and now.minute<30):
                from datetime import timedelta
                expected-=timedelta(days=1)
            while expected.weekday()>4:
                from datetime import timedelta
                expected-=timedelta(days=1)
            if not raw or raw[-1].timestamp.date()!=expected:
                raise ValueError('Assigned strategy intraday evidence is stale or missing')
            if now.weekday()<5 and now.date()==expected and now.hour>=9:
                from datetime import timedelta, time
                session_end=datetime.combine(expected,time(16,0),tzinfo=now.tzinfo)
                latest_required=min(now,session_end)-timedelta(minutes=10)
                if raw[-1].timestamp<latest_required:
                    raise ValueError('Assigned strategy intraday archive is stale within the session')
            bars=_completed_chart_bars(build_chart_bars(raw,p.timeframe),raw,p.timeframe)
            if not bars:raise ValueError('No completed assigned-strategy chart bars')
            decision=evaluate_frozen_signal(p.engine_id,p.parameters,bars)
            from .pltu_keltner_alternative import enabled,daily_snapshot,choose,BRANCH
            if enabled(p,now):
                vehicle=regular_session_rows(load_intraday_csv(Path(data_root)/'intraday'/f'{p.vehicle_symbol}.csv',source_timezone='America/New_York'))
                try: alternative_daily=daily_snapshot(vehicle,now)
                except ValueError as exc:
                    alternative_daily=None
                    row['fallback_error']=str(exc)
                decision=choose(p,decision,alternative_daily)
            branch=decision.diagnostics.get('entry_branch','BIGBELUGA')
            checks={} if branch==BRANCH else score_decision(symbol,p,decision,bars[-1])
            trigger=bool(decision.entry_signal)
            components={'strategy_buy_trigger':{'passed':trigger,'maximum_points':70.0,'points':70.0 if trigger else 0.0}}
            weight=30.0/len(checks) if checks else 0.0
            for key,c in checks.items():
                components[key]={**c,'maximum_points':weight,'points':weight if c['passed'] else 0.0}
            if not checks:components['strategy_buy_trigger'].update(maximum_points=100.0,points=100.0 if trigger else 0.0)
            passed=bool(decision.entry_signal) and trigger and all(c['passed'] for c in checks.values())
            row.update(entry_score=round(sum(c['points'] for c in components.values()),6),
                entry_score_gate_passed=passed,entry_status='PASS' if passed else 'WAIT',
                evidence_status='AVAILABLE',evidence_freshness='FRESH',components=components,
                confirmed_buy_signal=bool(decision.entry_signal),
                completed_bar_date=bars[-1].timestamp.date().isoformat(),
                signal_bar_timestamp=bars[-1].timestamp.isoformat(),
                bar_status='COMPLETED_ASSIGNED_STRATEGY_BAR',strategy_diagnostics=dict(decision.diagnostics))
            if enabled(p,now):
                row['entry_branch']=branch
                row['entry_policy']='BIGBELUGA_OR_PLTU_DAILY_KELTNER'
                row['primary_strategy_diagnostics']=dict(evaluate_frozen_signal(p.engine_id,p.parameters,bars).diagnostics)
                if branch==BRANCH:
                    daily=decision.diagnostics['fallback_daily']
                    row.update(signal_symbol='PLTU',timeframe='DAILY',engine_id='KELTNER_LONG',
                        configured_parameters=daily['parameters'],
                        signal_bar_timestamp=daily['signal_bar_timestamp'],
                        completed_bar_date=daily['completed_session'])
        except Exception as exc:
            row['error']=f"{type(exc).__name__}: {exc}"
            row.setdefault('reason_code', 'SYMBOL_EVALUATION_ERROR')
        rows.append(row)
    return {'schema_version':'2.0','policy_version':'ASSIGNED_PRIMARY_ENTRY_V2',
        'generated_at_utc':datetime.now(timezone.utc).isoformat(),'strategy_id':'SWING-001',
        'paper_trade_mode':True,'advisory_only':True,'live_trading_enabled':False,
        'broker_execution_enabled':False,'order_placement_enabled':False,'capital_movement_enabled':False,
        'entry_minimum':70.0,'frozen_strategy_signal_not_part_of_entry_score':False,
        'entry_score_independent_from_opportunity_quality':True,
        'score_policy':'70_TRIGGER_30_ENABLED_FILTERS_OR_100_TRIGGER_WITH_NO_FILTERS',
        'pass_requires_confirmed_strategy_buy_signal':True,'rows':rows}
