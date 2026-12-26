"""Offline evaluation only. Never imported by the agent or input executor."""
from pathlib import Path
import json,sys,cv2 as cv,numpy as np
p=Path(sys.argv[1])
def dark(name):
    img=cv.imread(str(p/name))
    return img.max(axis=2)<100
ref=dark('preserve.png')
before=dark('fixture.png')
after=dark('end.jpg')
y,x=np.indices(ref.shape)
inside=(x>63)&(x<741)&(y>40)&(y<418)
r=np.hypot(x-400,y-225)
old=(before&~ref)&inside
new=after&~before&inside
report={}
for name,mask in [('rim_ticks',ref&inside&(r>110)),('hour',ref&inside&(r<=110)),('incorrect_minute',old)]:
    report[name]=dict(original=int(mask.sum()),still_dark=int((mask&after).sum()))
angle=(np.degrees(np.arctan2(x-400,225-y))+360)%360
report.update(new_dark_pixels=int(new.sum()),added_within_5deg_of_10min=int((new&(abs(angle-60)<=5)).sum()))
events=list(map(json.loads,(p/'trace.jsonl').open()))
report['keys']=[r['action']['value'] for r in events if r['event']=='ready' and r['action']['action']=='key']
report['clicks']=[r['point'] for r in events if r['event']=='dispatch' and r['op']=='click']
print(report)
(p/'repair-audit.json').write_text(json.dumps(report,indent=2))
