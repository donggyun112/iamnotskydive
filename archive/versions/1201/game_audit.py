import sys,json
from pathlib import Path
from history_audit import check
from qwen_audit import report
from stream_audit import audit
from verify_inputs import verify

def summarize(p):
    e=list(map(json.loads,(p/'trace.jsonl').open()))
    def rows(name):return [r for r in e if r['event']==name]
    print(p, (p/'final-text.txt').read_text()[:80])
    print('withheld',len(rows('press_withheld')),'replaced',sum(r['replaced'] for r in rows('approach_end')))
    print('changes',[(r['step'],r['t'],r['cursor'],r['dest'],r['replaced']) for r in rows('approach_end')][:6])
    check(p)
    report(p)
    audit(p)
    verify(p)
    save=[x for x in e if x['event'] in ('condition','move_start','move_ack','press_withheld','approach_end','ready','released','pressed','receipt','end','stream_end','sent')]
    (p/'actions.json').write_text(json.dumps(save,ensure_ascii=False,indent=2))
if __name__=='__main__':
    for path in sys.argv[1:]:summarize(Path(path))
