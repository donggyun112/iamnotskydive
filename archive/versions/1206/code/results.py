"""Show the model what each of its latest commands did to the screen (SKYDIVE_SHOW_RESULTS=1).

Only while the screen is still. Nothing is judged here: the model gets pictures, not verdicts.
"""
import base64
import os

LAST=24          # commands shown
SIZE=(250,90)    # part of the screen around the pointer
LABEL=('Results of your latest commands in order. Each part shows the screen around the pointer '
       'right after that command ran.')

def show_results():
    return os.getenv('SKYDIVE_SHOW_RESULTS')=='1'

def caption(row,xy):
    command=str(row.get('command') or row['action']['action'])
    if not command.isascii():command=f"{command.split(' ')[0]} ({len(command.split(' ',1)[-1])} characters)"
    if len(command)>20:command=command[:19]+'~'
    return f"{row['receipt_ms']}ms {command} at {xy[0]},{xy[1]}"

class Results:
    def __init__(self):
        self.done=0      # rows of the history already looked at
        self.pointer=None
        self.items=[]    # dict(row,next,point,xy,frame,tile)

    def update(self,s):
        """Runs for every new screen, because old screens are dropped after a few seconds."""
        for row in s.history[self.done:s.finished]:
            self.done+=1
            if row['status']!='ACK':continue
            act=row['action']
            if 'x' in act and not act.get('at_cursor'):
                self.pointer=(act.get('toX',act['x']),act.get('toY',act['y']),act.get('image_size'))
            if act['action'] in ('move','sleep','wait','wait_until') or self.pointer is None:continue
            self.items.append(dict(row=row,point=self.pointer,frame=None))
        del self.items[:-LAST]
        for item in self.items:
            if item.get('tile') is not None:continue
            step=item['row']['step']
            later=next((r['start_ms'] for r in s.history[step:] if 'start_ms' in r and r['status']!='superseded'),None)
            for frame in s.frames:
                if frame.finished<step:continue                      # captured before the command had ended
                if item['frame'] is None:item['frame']=frame
                elif frame.n>item['frame'].n and (later is None or frame.at<s.started+later/1000):item['frame']=frame
            item['settled']=later is not None and item['frame'] is not None

    def tile(self,item):
        import cv2,numpy as np
        if item.get('tile') is not None:return item['tile']
        image=cv2.imdecode(np.frombuffer(base64.b64decode(item['frame'].pic),np.uint8),cv2.IMREAD_COLOR)
        height,width=image.shape[:2]
        x,y,size=item['point']
        px,py=(x*width/size[0],y*height/size[1]) if size else (x,y)
        w,h=min(SIZE[0],width),min(SIZE[1],height)
        left,top=(int(min(max(p-n//2,0),full-n)) for p,n,full in ((px,w,width),(py,h,height)))
        bar=np.full((22,w,3),255,np.uint8)
        cv2.putText(bar,caption(item['row'],(round(x),round(y))),(3,15),cv2.FONT_HERSHEY_SIMPLEX,.42,(0,0,0),1,cv2.LINE_AA)
        tile=cv2.copyMakeBorder(np.vstack([bar,image[top:top+h,left:left+w]]),1,1,1,1,cv2.BORDER_CONSTANT)
        if item['settled']:item['tile'],item['frame']=tile,None     # a later command ran, this cannot change any more
        return tile

    def jpeg(self):
        import cv2,numpy as np
        tiles=[self.tile(i) for i in self.items if i['frame'] is not None or i.get('tile') is not None]
        if not tiles:return
        columns=min(4,len(tiles))
        while len(tiles)%columns:tiles.append(np.full_like(tiles[0],255))
        sheet=np.vstack([np.hstack(tiles[i:i+columns]) for i in range(0,len(tiles),columns)])
        ok,data=cv2.imencode('.jpg',sheet,[cv2.IMWRITE_JPEG_QUALITY,90])
        if not ok:raise ValueError('could not encode the results')
        return data.tobytes()

def with_results(body,jpeg):
    """Only for the wire: the stored turn and later requests stay without the picture."""
    user=body['messages'][-1]
    url='data:image/jpeg;base64,'+base64.b64encode(jpeg).decode()
    return dict(body,messages=body['messages'][:-1]+[dict(user,content=user['content']+[
        dict(type='text',text=LABEL),dict(type='image_url',image_url=dict(url=url))])])
