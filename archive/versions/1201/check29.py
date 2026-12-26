import json,collections
from pathlib import Path
from rolling import agrees
p=Path('paint-fast-1129')
d=json.loads((p/'conversation.json').read_text())
c=collections.Counter()
b={}
for t in d['turns']:
 v=json.loads(t['user']['content'][0]['text'])
 i=v['step'];draft=v['provisional_commands']
 try:cmd=json.loads(t['assistant']['content'])['decision'].get('commands',[])
 except ValueError:continue
 if not cmd:continue
 b[i]=cmd[0]
 if draft:
  c['has_candidate']+=1
  if agrees(draft[0],cmd[0]):c['endorsed']+=1
  if i-1 in b and agrees(b[i-1],cmd[0]):c['adjacent']+=1
  elif i-2 in b and agrees(b[i-2],cmd[0]):c['two_back_only']+=1
print(c)
