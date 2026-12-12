"""Small reproducible engineering checks, not trading-performance evidence."""
import json,time
from pathlib import Path
from src.ai import local_provider as p
ROOT=Path(__file__).resolve().parents[1]
schema={'type':'object','properties':{'answer':{'type':'string'}},'required':['answer'],'additionalProperties':False}
cases=[('json','Return JSON with answer exactly LOCAL_OK.',lambda x:x=='LOCAL_OK'),
       ('coding','Python: def mean(xs): return sum(xs)/len(xs). For xs=[] name the exception and a safe input guard. Return answer as one sentence.',lambda x:'ZeroDivisionError' in x and ('empty' in x.lower() or 'len' in x or 'not xs' in x)),
       ('evidence','A development backtest made $250 on 11 trades. Independent test not performed. Can it be labeled independently validated? Answer NO and explain briefly.',lambda x:x.upper().startswith('NO') and ('independent' in x.lower())),
       ('context','Remember identifier RECEIPT_MNQ_73. '+('Research evidence is exploratory. '*160)+'What is the identifier at the beginning? Return only the identifier in answer.',lambda x:x=='RECEIPT_MNQ_73')]
rows=[]
for name,prompt,check in cases:
 start=time.monotonic()
 try:
  value,stats=p.generate(prompt,schema,192);row={'case':name,'output':value,'pass':check(value['answer']),'stats':stats}
 except Exception as exc:row={'case':name,'pass':False,'error':str(exc)}
 row['seconds']=time.monotonic()-start;rows.append(row);print(json.dumps(row),flush=True)
for i in range(3):
 schema_tool={'type':'object','properties':{'tool':{'type':'string','enum':['inspect_catalog','run_experiment','finish']},'argument':{'type':'string'}},'required':['tool','argument'],'additionalProperties':False}
 prompt='Choose a tool. Objective: investigate MNQ. No admitted-data inspection has been done. Before any experiment, inspect available admitted data. Return tool and argument; argument is MNQ.'
 value,stats=p.generate(prompt,schema_tool,96);rows.append({'case':f'tool_choice_{i}','output':value,'pass':value=={'tool':'inspect_catalog','argument':'MNQ'},'stats':stats});print(json.dumps(rows[-1]),flush=True)
report={'model':p.status(),'cases':rows,'passed':sum(r['pass'] for r in rows),'total':len(rows),'resource_status':json.loads((ROOT/'reports/futures/local_ai/runtime_status.json').read_text()),'scope':'Engineering probes only; not a general coding benchmark or financial evidence'}
path=ROOT/'reports/futures/local_ai/benchmark.json';path.write_text(json.dumps(report,indent=2))
