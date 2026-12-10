import json
from swing_trade_bot.opportunity_quality_inputs import build_opportunity_quality_inputs
from swing_trade_bot.entry_score_evidence_refresh import active_entry_underlyings
from swing_trade_bot.promotion_readiness_runtime import build_promotion_readiness_from_runtime

def seed(p):
    def w(n,x):(p/n).write_text(json.dumps(x))
    w('watchlist_report.json',{'rows':[dict(underlying_symbol='NEW',leveraged_symbol='NEWX',capacity_status='ACTIVE',watchlist_status='WATCHLIST')]})
    w('sgov_candidate_report.json',{'paper_trade_mode':True,'rows':[dict(underlying_symbol='OLD',leveraged_symbol='OLDX',has_prior_governed_funding=True,ownership_status='SHARED_POOL_CANDIDATE')]})
    w('mapped_underlying_fundamental_evidence.json',{'rows':[dict(symbol='OLD',fundamental_analysis_score=82,evidence_status='AVAILABLE')]})
    w('entry_score_report.json',{'rows':[dict(symbol='OLD',entry_score=90,entry_score_gate_passed=True,evidence_status='AVAILABLE')]})
    w('opportunity_quality_report.json',{'rows':[dict(symbol='OLD',opportunity_quality_score=80)]})

def test_sgov_is_scored_without_reinserting_into_watchlist(tmp_path):
    seed(tmp_path)
    x=build_opportunity_quality_inputs(tmp_path)
    assert {r['symbol'] for r in x['rows']}=={'NEW','OLD'}
    old=next(r for r in x['rows'] if r['symbol']=='OLD')
    assert old['fundamental_analysis_score']==82 and old['entry_score']==90
    assert active_entry_underlyings(tmp_path/'watchlist_report.json')==('NEW','OLD')
    assert len(json.loads((tmp_path/'watchlist_report.json').read_text())['rows'])==1

def test_sgov_gets_real_financial_health_and_entry_readiness(tmp_path):
    seed(tmp_path)
    rows=build_promotion_readiness_from_runtime(tmp_path,theme_strength_path=tmp_path/'absent.json')
    old=next((r for r in rows if r.underlying_symbol=='OLD'),None)
    assert old is not None
    assert old.financial_health.status=='PASS'
    assert old.entry.status=='PASS'

def test_eligibility_time_persists_only_while_both_gates_pass(tmp_path):
    from swing_trade_bot.committee_allocation_eligibility import build_and_write_committee_allocation_eligibility
    seed(tmp_path)
    (tmp_path/'promotion_readiness_report.json').write_text(json.dumps({'results':[dict(underlying_symbol='OLD',financial_health={'status':'PASS'},entry={'status':'PASS'})]}))
    path=tmp_path/'committee_allocation_eligibility.json'
    first=build_and_write_committee_allocation_eligibility(tmp_path,path)
    row=next(r for r in first['rows'] if r['symbol']=='OLD')
    assert row['eligible_since_utc']
    again=build_and_write_committee_allocation_eligibility(tmp_path,path)
    assert next(r for r in again['rows'] if r['symbol']=='OLD')['eligible_since_utc']==row['eligible_since_utc']
    (tmp_path/'promotion_readiness_report.json').write_text(json.dumps({'results':[]}))
    failed=build_and_write_committee_allocation_eligibility(tmp_path,path)
    assert next(r for r in failed['rows'] if r['symbol']=='OLD')['eligible_since_utc'] is None
