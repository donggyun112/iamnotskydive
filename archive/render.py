from pathlib import Path
import cv2, numpy as np, imageio_ffmpeg as ff, json,sys,shutil
dest=Path('exports');dest.mkdir(exist_ok=True)
dest.mkdir(exist_ok=True)
for g in sys.argv[1:]:
 p=Path('runs',g,g+'-fast-1202')
 video=p/'screen.webm'
 log=[json.loads(l) for l in (p/'grade.jsonl').open()]
 first=next(i for i in log if i.get('kind')=='click')
 v=cv2.VideoCapture(str(video));fps=v.get(5)
 for frame in range(int(12*fps)):
  ok,img=v.read()
  if not ok:raise RuntimeError()
  b,gr,r=map(int,img[723,199] if g=='pulse' else img[116,237])
  if (gr>200 and r<160 and b<180 if g=='pulse' else b>220 and 160<r<221 and 204<gr<240):break
 else:raise ValueError('alignment')
 v.release()
 offset=frame/fps-first['ms']/1000
 print(g,frame,offset)
 v=cv2.VideoCapture(str(video))
 pts=[(i['ms']/1000+offset,int(i['x']),int(i['y']),i['kind']) for i in log if i.get('kind') in ('pointermove','pointerdown','click')]
 out=ff.write_frames(str(dest/(g+'.mp4')),(1000,1000),fps=fps,codec='libx264',pix_fmt_in='bgr24',macro_block_size=1,output_params=['-preset','veryfast','-crf','20','-movflags','+faststart'],ffmpeg_log_level='error')
 out.send(None)
 idx=0;x=y=500;t0=-1;frame=0
 while True:
  ok,img=v.read()
  if not ok:break
  t=frame/fps
  while idx<len(pts) and pts[idx][0]<=t+.002:
   stamp,x,y,kind=pts[idx];idx+=1
   if kind=='pointerdown':t0=stamp;cx=x;cy=y
  if t-t0<.32:cv2.circle(img,(cx,cy),int(11+55*(t-t0)),(42,118,255),3,cv2.LINE_AA)
  arrow=np.array([[0,0],[1,26],[8,20],[14,32],[19,29],[13,17],[23,17]])+[x,y]
  cv2.fillPoly(img,[arrow],(255,255,255),cv2.LINE_AA);cv2.polylines(img,[arrow],True,(25,23,20),2,cv2.LINE_AA)
  out.send(img);frame+=1
 out.close();v.release()
 shutil.copyfile(p/'end.jpg',dest/(g+'.jpg'))
 print(g,frame,frame/fps)
