from pathlib import Path
import collections,json,statistics
p=Path('paint-fast-1132')
a=[json.loads(l) for l in (p/'trace.jsonl').open() if l.endswith('}\n')]
def rows(e):return [x for x in a if x['event']==e]
open_now=set();peak=overlap=0
for x in a:
 if x['event']=='sent':
  overlap+=bool(open_now)
  open_now.add(x['step']);peak=max(peak,len(open_now))
 if x['event'] in ('stream_end','context','close_inflight','whitespace_recovery'):open_now.discard(x['step'])
print(a[-1]['t'],{k:len(rows(k)) for k in ['sent','context','draft','agreement','obsolete','receipt','format_error','end']},'overlap',overlap,'peak',peak,'cost',round(sum(r.get('cost') or 0 for r in rows('context')),5))
print('draft replacement',sum(r['replace'] for r in rows('draft')),'switch',len([r for r in rows('fixture_tool') if r['kind']=='switch']),'strokes',collections.Counter(r['selected'] for r in rows('fixture_tool') if r['kind']=='stroke_start'))
for x in [x for x in a if x['event'] in ('end','dispatch','draft','generation_failed','observation','obsolete','format_error','stream_draining')][-5:]:
 print(x['t'],x['event'],str(x.get('goal',{}).get('visible',x))[:154])
