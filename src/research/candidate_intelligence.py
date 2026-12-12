"""Deterministic development triage, not a promotion mechanism."""
import math

def evaluate(result,stress_net=None,native_warning=False):
    trades=result['trades'];nets=[float(t.get('net_usd',t.get('net_pnl',0))) for t in trades]
    n=len(nets);net=float(result['net_profit']);wins=sum(v>0 for v in nets);gross_win=sum(v for v in nets if v>0);gross_loss=-sum(v for v in nets if v<0)
    peak=equity=dd=0
    for v in nets:equity+=v;peak=max(peak,equity);dd=max(dd,peak-equity)
    p=wins/n if n else 0;z=1.96;denom=1+z*z/n if n else 1
    center=(p+z*z/(2*n))/denom if n else 0
    half=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/denom if n else 0
    metrics=result.get('metrics',{})
    months=result.get('monthly_net',{});active=[float(v) for v in months.values() if v!=0]
    reasons=[]
    if net<=0:reasons.append('Non-positive net after costs')
    if n<30:reasons.append('Fewer than 30 trades; weak sample, not a significance threshold')
    if stress_net is None:reasons.append('Adverse-cost outcome unavailable')
    elif stress_net<=0:reasons.append('Non-positive adverse-cost result')
    if native_warning:reasons.append('Unresolved native look-ahead warning; potentially contaminated')
    if len(active)<3:reasons.append('Fewer than three active months')
    reasons.extend(['Market-regime concentration not established','Local/native execution parity unresolved','No independent validation or actual funded-account survival'])
    economic_pass=net>0 and n>=30 and stress_net is not None and stress_net>0 and not native_warning and len(active)>=3
    return {'version':1,'disposition':'INCONCLUSIVE' if n==0 else 'INVESTIGATE_ONLY' if economic_pass else 'FAILED_ECONOMICS' if net<=0 or (stress_net is not None and stress_net<=0) else 'INCONCLUSIVE',
        'promotion_allowed':False,'reasons':reasons,'net_profit':net,'trades':n,'profit_factor':gross_win/gross_loss if gross_loss else None,
        'win_rate':p if n else None,'win_rate_wilson_95':[max(0,center-half),min(1,center+half)] if n else None,
        'expectancy_usd':net/n if n else None,'closed_trade_drawdown_usd':dd,'net_to_closed_drawdown':net/dd if dd else None,
        'stress_net':stress_net,'positive_active_months':sum(v>0 for v in active),'active_months':len(active),
        'largest_month_absolute_share':max(map(abs,active))/sum(map(abs,active)) if active else None,
        'regime_status':'UNCLASSIFIED','funded_status':result.get('funded_status','NOT_ESTABLISHED'),
        'minute_close_drawdown_usd':metrics.get('minute_close_max_drawdown'),
        'intrabar_drawdown_upper_bound_usd':metrics.get('intrabar_max_drawdown_upper_bound'),
        'modeled_loss_limit_status':metrics.get('topstep_mll_status','NOT_ESTABLISHED'),
        'intratrade_survival':'NOT_ESTABLISHED','native_warning':'POTENTIALLY_CONTAMINATED' if native_warning else 'NOT_ASSESSED'}


def stress_review(result,folder):
    """One explicitly authorized adverse-cost scenario using the existing engine."""
    from pathlib import Path
    import pandas as pd
    from src.backtest import research_workbench as w
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    target=folder/'cost-stress.json'
    if target.exists():
        if w.sha(target)!=target.with_suffix('.sha256').read_text():raise ValueError('Stress integrity mismatch')
        return w.read(target)
    info=w.binding();config=w.config_for(result['request'])
    w.write(folder/'stress-registration.json',{'base_result':result['id'],'base_result_sha256':w.sha(w.OUTPUT/result['id']/'result.json'),
        'config':config,'scenario':'3 adverse ticks; unchanged $1.22 round-turn commission','data_sha256':info['sha256'],
        'execution_sha256':w.sha(w.execution.__file__),'research_only':True})
    minute=pd.read_pickle(w.ROOT/info['snapshot'])
    if set(minute.session_end_date.astype(str))!=set(info['admitted_sessions']):raise ValueError('Stress data admission mismatch')
    frame=w.features(minute,config['tf']);signals=w.signals(config,minute,frame,info)
    trades,decisions,sessions,equity,account=w.execution.run_config('MNQ',config,minute,signals,info,3)
    metrics=w.execution.metrics(trades,sessions,equity,account)
    review={'scenario':'LOCAL_3_TICK_ADVERSE','net_profit':metrics['net_profit'],'trade_count':len(trades),
        'metrics':metrics,'funded_status':'MODELED_'+account.status,'trades':trades,'sessions':sessions,'equity_ranges':equity,
        'limitations':['Minute OHLC is not tick execution or actual funded survival','No native parity or independent validation']}
    w.write(target,review);target.with_suffix('.sha256').write_text(w.sha(target));return review
