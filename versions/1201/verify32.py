import os,json,sys,types
from pathlib import Path
os.environ.update(ROLLING_TRIAL='1',INPUT_CAUSALITY='1',FREEFALL_INPUT='1',QWEN_REASONING='0',PREDICTIONS='1')
from conversation import Conversation,encode,fingerprint
import integrated_stream
base=Path('../incr1130')
p=base/'paint-fast-1130'
for path in [*base.glob('*.py'),base/'start.sh',base/'operator_policy/AGENTS.md']:
 if path.name!='integrated_stream.py':assert path.read_bytes()==path.relative_to(base).read_bytes()
c=Conversation.__new__(Conversation)
c.path=p/'conversation.json';c.data=json.load(open(c.path));c.data['turns']=[];c.current_only=False;c.integrated=True
fn=integrated_stream.prepare
orig=types.ModuleType('orig')
exec((base/'integrated_stream.py').read_text(),orig.__dict__)
sent={x['step']:x['message_digest'] for x in map(json.loads,open(p/'trace.jsonl')) if x['event']=='sent'}
counts=[0,0];prior=['',''];prev=[]
for i in sorted(sent):
 def make(func):
  integrated_stream.prepare=func
  c.issued=i-1
  return c.prepare(i,json.load(open(p/f'plan-{i}.json')))
 a,b=make(orig.prepare),make(fn)
 assert fingerprint(a['messages'])==sent[i],i
 x,y=[v['messages'][1]['content'][0]['text'] for v in (a,b)]
 assert json.loads(x)==json.loads(y)
 assert list(json.loads(y))[:2]==['goal','journal']
 now=json.loads(y)['journal'];assert now[:len(prev)]==prev;prev=now
 for k,t in enumerate((x,y)):
  counts[k]+=len(os.path.commonprefix([prior[k],t]).encode());prior[k]=t
 b['messages'][1]['content'][0]['text']=x
 assert encode(a)==encode(b)
print('all',len(sent),'original request digests and reordered request equivalence passed, shared text bytes',counts)
