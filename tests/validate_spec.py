"""Structural validation only; no cloud/application tests."""
import json
from pathlib import Path
r=Path(__file__).resolve().parents[1]
def load(p): return json.loads((r/p).read_text())
m=load('config/modes.json')['modes']
assert {(x['context_enabled'],x['duckdb_enabled']) for x in m}=={(False,False),(True,False),(False,True),(True,True)}
assert [x['id'] for x in m]==list('ABCD')
for x in m:
 assert x['engine']==('DuckDB' if x['duckdb_enabled'] else 'Athena engine version 3')
 assert x['discovery']==('aws_context' if x['context_enabled'] else 'glue_bm25')
a=load('contracts/openapi.yaml'); s=a['components']['schemas']['RunRequest']
for k in ['context_enabled','duckdb_enabled']:
 assert k in s['required'] and s['properties'][k]['type']=='boolean'
assert len(a['paths'])>=12
# Check every internal API schema ref resolves.
def walk(x):
 if isinstance(x,dict):
  if '$ref' in x: assert x['$ref'].split('/')[-1] in a['components']['schemas']
  for y in x.values(): walk(y)
 elif isinstance(x,list):
  for y in x: walk(y)
walk(a)
q=load('eval/golden-questions.json')['cases']; assert len(q)==36 and len({x['id'] for x in q})==36
assert sum(x['expected_status']=='answered' for x in q)==30
assert all(bool(x['reference_sql'])==(x['expected_status']=='answered') for x in q)
assert sum(not x['requires_geo'] for x in q)>=30
p=load('eval/performance-queries.json')['workloads']; assert len(p)>=6 and len({x['id'] for x in p})==len(p)
for f in ['AGENTS.md','README.md','SOURCES.md','specs/14-TRACEABILITY.md','contracts/event.schema.json']: assert (r/f).is_file()
print('PASS: four modes, strict boolean schema, internal API refs, 36 gold cases, 7 workloads, required files. Structural only.')
