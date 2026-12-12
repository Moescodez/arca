"""Constrained code-generation probe; no imports, attributes, filesystem or shell."""
import ast,json
from pathlib import Path
from src.ai import local_provider as p
schema={'type':'object','properties':{'code':{'type':'string'}},'required':['code'],'additionalProperties':False}
value,stats=p.generate('Return Python code only in the code field. Implement def mean(xs) returning sum(xs)/len(xs). Raise ValueError for an empty input list. Use only this function, if not xs, raise ValueError, sum and len. No imports, attributes, comments, decorators or other code.',schema,192)
row={'case':'generated_mean_function','output':value,'stats':stats,'pass':False}
try:
 tree=ast.parse(value['code'])
 permitted=(ast.Module,ast.FunctionDef,ast.arguments,ast.arg,ast.If,ast.UnaryOp,ast.Not,ast.Name,ast.Load,ast.Raise,ast.Call,ast.Constant,ast.Return,ast.BinOp,ast.Div,ast.Compare,ast.Eq)
 if any(not isinstance(n,permitted) for n in ast.walk(tree)):raise ValueError('AST outside safe probe subset')
 if len(tree.body)!=1 or not isinstance(tree.body[0],ast.FunctionDef) or tree.body[0].name!='mean':raise ValueError('Unexpected function')
 if any(n.id not in ('xs','sum','len','ValueError') for n in ast.walk(tree) if isinstance(n,ast.Name)):raise ValueError('Unknown name')
 scope={'__builtins__':{'sum':sum,'len':len,'ValueError':ValueError}}
 exec(compile(tree,'local-model-probe','exec'),scope)
 assert scope['mean']([1,2,3])==2 and scope['mean']([-3,3])==0 and scope['mean']([2.5])==2.5
 try:scope['mean']([])
 except ValueError:row['pass']=True
except Exception as exc:row['error']=str(exc)
path=Path(__file__).resolve().parents[1]/'reports/futures/local_ai/coding-benchmark.json';path.write_text(json.dumps(row,indent=2));print(json.dumps(row))
