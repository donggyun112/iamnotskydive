from pathlib import Path
import cv2 as cv
p=Path('paint-fast-1132')
f=p/'end.jpg'
if not f.exists():f=max(p.glob('frame-*.jpg'),key=lambda a:a.stat().st_mtime)
print(f)
for src,name in [(f,'latest'),(p/'fixture.png','start')]:
 a=cv.imread(str(src))
 cv.imwrite(str(p/(name+'.png')),cv.resize(a[:570,:860],(602,399),interpolation=cv.INTER_AREA))
