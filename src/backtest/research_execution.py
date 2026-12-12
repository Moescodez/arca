"""Reusable local futures replay, extracted from trade_first/v1/engine.py.

Original frozen evidence is untouched. This adapter retains its conservative
next-minute IOC execution and EOD loss-floor simulation, adds fixed 3R,
15:45 liquidation and entry-timeframe reentry lock for the local HTF workbench.
Version 2 rejects planned quantity above the signal-volume cap, matching the
registered gate instead of silently reducing size. Original v1 reports remain.
It is NOT a reproduction of TradingView's resting limit-order broker emulator.
"""
import math
import numpy as np
import pandas as pd

PRODUCTS = {'MNQ': {'tick': .25, 'point': 2., 'fee': 1.22, 'max_qty': 10}}

def tickround(x, tick, d):
    return round((math.ceil(x/tick-1e-9) if d>0 else math.floor(x/tick+1e-9))*tick, 10)

class EODLossLimit:
 """Current standard50KCombine MLL scenario, not legacy intraday trailing model."""
 def __init__(self):self.high=0.;self.floor=-2000.;self.status='SURVIVED';self.breach=None
 def end_day(self,pnl):self.high=max(self.high,pnl);self.floor=min(0.,self.high-2000.)
 def observe(self,pnl,when):
  if not math.isfinite(pnl):raise ValueError('Nonfinite account equity')
  if self.status=='SURVIVED' and pnl<=self.floor+1e-9:self.status='BREACHED';self.breach=when

def execute(product,config,signal,minutes,qty,slip,account_pnl,floor,daily_floor):
 assert slip in [1,3], 'Unregistered cost scenario'
 meta=PRODUCTS[product];tick=meta['tick'];pv=meta['point'];fee=meta['fee'];d=signal['direction'];when=pd.Timestamp(signal['signal_time'])
 path=minutes[minutes.bar_start_et>=when].reset_index(drop=True)
 if path.empty or path.bar_start_et.iloc[0]!=when:return None,'ENTRY_BAR_MISSING'
 entry=tickround(float(path.open.iloc[0])+d*tick*slip,tick,d);stop=float(signal['stop'])
 if d*(entry-stop)<=0:return None,'GAP_INVALIDATED_STOP'
 if d*(entry-signal['limit'])>1e-9:return None,'IOC_PRICE_LIMIT_NOT_FILLED'
 risk=d*(entry-stop);target=tickround(entry+d*config.get('reward_risk',2)*risk,tick,-d)
 openingrisk=(risk+slip*tick)*pv*qty+fee*qty
 trail=stop;active=False;peak=entry;mfe=0.;mae=0.;equity_rows=[];ambiguous=0;status='SURVIVED'
 exitprice=None;exitreason=None;exitindex=None
 # Fees reserved roundtrip at entry; book once at exit.
 for j,r in path.iterrows():
  stamp=r.bar_start_et;clock=stamp.hour*60+stamp.minute;o=float(r.open);h=float(r.high);l=float(r.low);c=float(r.close)
  currentfloor=max(floor,daily_floor)
  floor_kind='ACCOUNT' if floor>=daily_floor else 'DAILY'
  accountstop=entry+d*(currentfloor-account_pnl+fee*qty)/(pv*qty)
  account_binding=d*(accountstop-trail)>1e-9
  protective=accountstop if account_binding else trail
  gapfloor=account_pnl+d*(o-entry)*pv*qty-fee*qty<=currentfloor
  # Exit at fixed time before looking at that minute's subsequent range.
  if clock>=945:exitprice=o-d*tick*slip;exitreason=floor_kind+'_GAP_LIQUIDATION' if gapfloor else 'FORCED_FLAT_1545';exitindex=j;loweq=higheq=account_pnl+d*(exitprice-entry)*pv*qty-fee*qty
  else:
   stop_hit=l<=protective+1e-9 if d==1 else h>=protective-1e-9
   target_hit=h>=target+tick-1e-9 if d==1 else l<=target-tick+1e-9
   gapstop=d*(o-protective)<=0
   gapfloor=account_pnl+d*(o-entry)*pv*qty-fee*qty<=currentfloor
   if gapfloor or gapstop:
    exitprice=o-d*tick*slip;exitreason=floor_kind+'_GAP_LIQUIDATION' if gapfloor else 'GAP_STOP';exitindex=j
   elif stop_hit:
    exitprice=tickround(protective,tick,-d)-d*tick*slip;exitreason=floor_kind+'_INTRABAR_LIQUIDATION' if account_binding else 'TRAIL_STOP' if active else 'STOP';exitindex=j
    if target_hit and config['exit'] in ('2R','3R'):ambiguous+=1
   elif config['exit'] in ('2R','3R') and target_hit:
    exitprice=target;exitreason='TARGET_'+config['exit'];exitindex=j
   else:
    loweq=account_pnl+d*((l if d==1 else h)-entry)*pv*qty-fee*qty
    higheq=account_pnl+d*((h if d==1 else l)-entry)*pv*qty-fee*qty
    if loweq<=currentfloor:
     exitprice=tickround(accountstop,tick,-d)-d*tick*slip;exitreason=floor_kind+'_INTRABAR_LIQUIDATION';exitindex=j
   if exitprice is not None:
    # Exit-minute extrema beyond exit cannot be attributed to exposure.
    exit_equity=account_pnl+d*(exitprice-entry)*pv*qty-fee*qty
    loweq=min(account_pnl,exit_equity);higheq=max(account_pnl,exit_equity)
   else:
    mfe=max(mfe,max(0,d*((h if d==1 else l)-entry)));mae=max(mae,max(0,-d*((l if d==1 else h)-entry)))
  closed=account_pnl+d*((exitprice if exitprice is not None else c)-entry)*pv*qty-fee*qty
  at_open=exitreason in ['FORCED_FLAT_1545','GAP_STOP','ACCOUNT_GAP_LIQUIDATION','DAILY_GAP_LIQUIDATION']
  possible_low=loweq if at_open else min(loweq,account_pnl+d*((l if d==1 else h)-entry)*pv*qty-fee*qty)
  possible_high=higheq if at_open else max(higheq,account_pnl+d*((h if d==1 else l)-entry)*pv*qty-fee*qty)
  equity_rows.append({'possible_minimum':possible_low,'possible_maximum':possible_high,'time':stamp.isoformat(),'minimum':loweq,'maximum':higheq,'close_equity':closed,'exit_minute':exitprice is not None})
  if exitprice is not None:break
  if config['exit']=='TRAIL':
   # Ratchet only AFTER completed1mbar; never apply new stop in its source bar.
   peak=max(peak,h) if d==1 else min(peak,l)
   active=active or d*(peak-entry)>=risk
   if active:
    candidate=tickround(peak-d*2*signal['atr'],tick,-d)
    trail=max(trail,candidate) if d==1 else min(trail,candidate)
 assert exitprice is not None,'Missing forced-flat exit'
 gross=d*(exitprice-entry)*pv*qty;net=gross-fee*qty
 # MFE bounds exclude unknowable pre/post-exit range; executed favorableexit supplies a known lower bound.
 mfe=max(mfe,max(0,d*(exitprice-entry)));mae=max(mae,max(0,-d*(exitprice-entry)))
 exitrow=path.iloc[exitindex]
 at_open=exitreason in ['FORCED_FLAT_1545','GAP_STOP','ACCOUNT_GAP_LIQUIDATION','DAILY_GAP_LIQUIDATION']
 if at_open:mfe=max(mfe,max(0,d*(float(exitrow.open)-entry)))
 mfe_upper=mfe if at_open else max(mfe,max(0,d*((exitrow.high if d==1 else exitrow.low)-entry)))
 # Post-exit prices are evaluation-only, never predictors or execution decisions.
 future=path[(path.bar_start_et.dt.hour*60+path.bar_start_et.dt.minute)<945]
 flatopen=path.loc[(path.bar_start_et.dt.hour*60+path.bar_start_et.dt.minute)==945,'open']
 available=max(0,float((d*((future.high if d==1 else future.low)-entry)).max()),float(d*(flatopen.iloc[0]-entry)) if len(flatopen) else 0)
 return {'config':config['id'],'product':product,'session':signal['session'],'contract':signal['contract'],'direction':d,
  'signal_time':signal['signal_time'],'entry_time':path.bar_start_et.iloc[0].isoformat(),'exit_time':exitrow.bar_start_et.isoformat(),
  'entry':entry,'initial_stop':stop,'target':target if config['exit'] in ('2R','3R') else None,'exit':exitprice,'exit_reason':exitreason,
  'quantity':qty,'initial_risk_usd':openingrisk,'gross_pnl':gross,'fees':fee*qty,'net_pnl':net,'net_r':net/openingrisk,
  'session_available_mfe_points':available,'mfe_lower_points':mfe,'mae_lower_points':mae,'mfe_upper_points':mfe_upper,
  'ambiguous_stop_target':ambiguous,'volatility_regime':signal['volatility_regime'],'equity_ranges':equity_rows},'FILLED'

def run_config(product,config,minute,signal_rows,info,slip):
 meta=PRODUCTS[product];tick=meta['tick'];pv=meta['point'];fee=meta['fee'];evaldays=info['evaluation_sessions']
 pnl=0.;account=EODLossLimit();trades=[];decisions=[];sessions=[];equity=[]
 for day in evaldays:
  group=minute[minute.session_end_date.eq(day)]
  assert len(group)==390 and group.selected_contract.nunique()==1 and group.bar_start_et.diff().dropna().eq(pd.Timedelta(minutes=1)).all()
  start=pnl;n=0;available=pd.Timestamp(day+' 09:30',tz='America/New_York')
  for number,signal in enumerate([s for s in signal_rows if s['session']==day]):
   decision=dict(signal);decision['trial_id']=f'TF-TRADEFIRST-{product}-{config["id"]}-v1-slip{slip}'
   reason=None
   if day in info.get('roll_sessions',[]):reason='ROLL_SESSION_EXCLUDED'
   elif account.status!='SURVIVED':reason='ACCOUNT_CLOSED'
   elif not signal['signal_eligible']:reason='HTF_MISMATCH'
   elif pd.Timestamp(signal['signal_time'])<available:reason='POSITION_OPEN'
   elif n>=2:reason='DAILY_TRADE_CAP'
   elif pnl-start<=-500:reason='DAILY_RISK_LOCK'
   else:
    cap=min(250.,.005*(50000+pnl),500+(pnl-start),pnl-account.floor-1)
    worst=difference=signal['direction']*(signal['limit']-signal['stop'])
    per=(worst+3*tick)*pv+fee
    qty=min(meta['max_qty'],int(max(0,cap)//per) if per>0 else 0)
    decision['planned_quantity']=qty;decision['risk_cap']=cap;decision['worst_planned_risk']=qty*per
    if worst<=0:reason='NONPOSITIVE_STOP_DISTANCE'
    elif qty<1:reason='RISK_OR_LIQUIDITY_CAP'
    elif qty>int(signal['prior5_volume']*.01):reason='LIQUIDITY_CAP_REJECTED'
    else:
     trade,reason=execute(product,config,signal,group,qty,slip,pnl,account.floor,start-500)
     if trade:
      assert trade['initial_risk_usd']<=decision['worst_planned_risk']+1e-7<=cap+1e-7 and cap<=250+1e-7
      eq=trade.pop('equity_ranges');equity.extend([dict(x,session=day,config=config['id'],trade_index=len(trades)) for x in eq])
      for row in eq:account.observe(row['minimum'],row['time'])
      pnl+=trade['net_pnl'];trade['cumulative_net']=pnl;trades.append(trade);n+=1
      available=pd.Timestamp(trade['exit_time']).floor(str(config['tf'])+'min')+pd.Timedelta(minutes=config['tf'])
      if pnl<=account.floor:account.observe(pnl,trade['exit_time'])
   decision['disposition']=reason;decisions.append(decision)
  sessions.append({'session':day,'net_pnl':pnl-start,'cumulative_net':pnl,'trades':n,'floor_start':account.floor,'status':account.status})
  account.end_day(pnl)
 return trades,decisions,sessions,equity,account

def metrics(trades,sessions,equity,account):
 p=np.array([r['net_pnl'] for r in trades]);daily=np.array([r['net_pnl'] for r in sessions]);curve=np.r_[0,p.cumsum()]
 dd=float(np.max(np.maximum.accumulate(curve)-curve));marked=np.r_[0,[r['close_equity'] for r in equity]]
 markeddd=float(np.max(np.maximum.accumulate(marked)-marked)) if len(marked) else 0.
 upperdd=0.;peak=0.
 for row in equity:
  peak=max(peak,row['possible_maximum']);upperdd=max(upperdd,peak-row['possible_minimum'])
 losses=-p[p<0].sum();win=p[p>0].sum();streak=worst=0
 for value in p:streak=streak+1 if value<0 else 0;worst=max(worst,streak)
 gross=sum(r['gross_pnl'] for r in trades);mfe_lo=sum(r['mfe_lower_points']*PRODUCTS[r['product']]['point']*r['quantity'] for r in trades);mfe_hi=sum(r['mfe_upper_points']*PRODUCTS[r['product']]['point']*r['quantity'] for r in trades)
 available=sum(r['session_available_mfe_points']*PRODUCTS[r['product']]['point']*r['quantity'] for r in trades)
 return {'trades':len(trades),'distinct_sessions':sum(r['trades']>0 for r in sessions),'evaluated_sessions':len(sessions),'net_profit':float(p.sum()),
  'profit_factor':float(win/losses) if losses>0 else None,'profit_factor_status':'NO_LOSSES' if losses==0 and win>0 else 'DEFINED' if losses>0 else 'ZERO_GROSS_PNL' if trades else 'NO_TRADES',
  'average_expectancy':float(p.mean()) if len(p) else None,'average_net_r':float(np.mean([r['net_r'] for r in trades])) if trades else None,
  'closed_trade_max_drawdown':dd,'minute_close_max_drawdown':markeddd,'intrabar_max_drawdown_upper_bound':upperdd,'worst_losing_streak':worst,
  'net_over_marked_drawdown':float(p.sum()/markeddd) if markeddd>0 else None,'net_over_conservative_drawdown':float(p.sum()/upperdd) if upperdd>0 else None,
  'daily_sharpe_annualized':float(np.mean(daily)/np.std(daily,ddof=1)*np.sqrt(252)) if np.std(daily)>0 else None,
  'net_capture_of_entry_to_flat_favorable_move_pct':float(p.sum()/available*100) if available>0 else None,'gross_move_capture_pct_bounds':sorted([100*gross/mfe_hi,100*gross/mfe_lo]) if mfe_hi>0 and mfe_lo>0 else [None,None],
  'topstep_mll_status':account.status,'mll_breach_time':account.breach,'final_eod_floor':account.floor,
  'ambiguous_stop_target_bars':sum(r['ambiguous_stop_target'] for r in trades),'fees':sum(r['fees'] for r in trades)}
