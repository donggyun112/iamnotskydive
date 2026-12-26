from pathlib import Path
import json,cv2,shutil,zipfile
dest=Path('exports');dest.mkdir(exist_ok=True)
with zipfile.ZipFile(dest/'games1202.zip','w',zipfile.ZIP_DEFLATED) as z:
 for g in ('pulse','sudoku'):
  p=Path('runs',g,g+'-fast-1202')
  xs=[json.loads(l) for l in (p/'grade.jsonl').open()]
  t=next(x['t'] for x in xs if x['event']=='sent')
  if g=='sudoku':
   board={};perm=[6,4,1,7,3,9,8,5,2]
   for x in xs:
    if x.get('kind')=='entry' and x['allowed']:
     board[x['selected']]=x['n']
     wrong=[(i//9+1,i%9+1,n,perm[(i%9+i//9*3+i//27)%9])for i,n in board.items() if n!=perm[(i%9+i//9*3+i//27)%9]]
     last=x['t']-t
   print('wrong',wrong,'count',len(board),'last',last)
  vid=dest/(g+'.mp4')
  v=cv2.VideoCapture(str(vid));print(g,v.get(7),v.get(5),vid.stat().st_size)
  v.set(1,int(v.get(7))-3);ok,img=v.read();assert ok;cv2.imwrite(g+'-last.jpg',cv2.resize(img,(360,360)));v.release()
  for path in [p/'grade.jsonl',p/'fixture.png',p/'end.jpg',Path('apps',g,'index.html'),Path('goals',g)]:z.write(path)
  tr=[json.loads(l)for l in (p/'trace.jsonl').open()]
  z.writestr(g+'-events.jsonl',''.join(json.dumps(x,ensure_ascii=False)+'\n'for x in tr if x['event'] in ('ready','pressed','released','first_delta','format_error','end','replace_inference','move_start')))
  z.write(vid,vid.name)
print((dest/'games1202.zip').stat().st_size)
