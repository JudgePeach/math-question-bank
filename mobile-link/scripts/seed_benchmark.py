"""Create a synthetic phone benchmark, only in an empty, disposable source copy."""
import json
import math
from pathlib import Path
import sys

from PIL import Image, ImageDraw

root = Path(__file__).resolve().parents[2]
if (not str(root).startswith("/private/tmp/mbl.") or root.parent != Path("/private/tmp")
        or (root / ".env").exists() or (root / ".system_generated").exists()
        or (root / "math_question_bank.db").exists() or (root / ".git").exists()):
    raise SystemExit("Only an empty /tmp/mbl.XXXXXXXX test checkout is supported")
sys.path.insert(0, str(root))
from mathbank.paths import PROJECT_ROOT, DATABASE_FILE, UPLOADS_DIR
from mathbank import database as db

if PROJECT_ROOT != root or DATABASE_FILE.parent != root or DATABASE_FILE.exists():
    raise SystemExit("Unexpected database location")
db.init_db()
if UPLOADS_DIR.resolve() != root / "static/uploads" or (UPLOADS_DIR / "speed_wave.png").exists():
    raise SystemExit("Expected a fresh uploads directory")
UPLOADS_DIR.mkdir(exist_ok=True)
im=Image.new('RGB',(960,510),'white')
a=ImageDraw.Draw(im)
a.line([(20,402),(939,402)],fill='#2f425f',width=3)
a.line([(102,23),(102,482)],fill='#2f425f',width=3)
a.line([(x,int(267-115*math.sin((x-102)/105))) for x in range(21,935)],fill='#2056a2',width=6)
path='/static/uploads/speed_wave.png'
im.save(UPLOADS_DIR / 'speed_wave.png')
n=134967
def questions():
 for i in range(1,n+1):
  k=2+i%229
  mark=(n-i)%12
  topic= i%7
  paths=[]
  if mark in (0,4):
   stem=r'已知 $f(x)=2\sin x+1$，$x\in [0,\pi]$，求 $f(x)$ 的最大值。'+'\n![函数图像]('+path+')'
   ans=r'当 $x=\dfrac{\pi}{2}$ 时，$\sin x=1$，所以 $f(x)$ 取最大值 $2\times 1+1=3$。'
   paths=[path]
  elif topic==2:
   stem=fr'集合 $A=\{{x\mid -1<x<{k}\}}$，$B=\{{x\mid x\geq 1\}}$，求 $A\cap B$。'
   ans=fr'由交集定义得 $A\cap B=[1,{k})$。'
  elif topic in (1,4):
   stem=fr'在 $\triangle ABC$ 中，$a={k}$，$b={k+1}$，$C=60^\circ$。求边 $c$ 的长。'
   ans=fr'由余弦定理可知 $c^2=a^2+b^2-2ab\cos C={k*k+k+1}$，故 $c=\sqrt{{{k*k+k+1}}}$。'
  else:
   stem=fr'设函数 $f(x)=x^2-{2*k}x+{k*k+1}$，求函数的最小值及对应的 $x$。'
   ans=fr'用配方法，$f(x)=(x-{k})^2+1$，所以当 $x={k}$ 时，函数有最小值 $1$。'
  if (i%17)==0: ans+='\n'+'还可以从函数图像观察取值范围，注意先确定定义域，再核对等号成立条件。'*12
  yield (i,i,stem,'detailed_answer','必修第一册','','','normal',f'合成练习 · {i}',ans,'',json.dumps(paths),'','2026-01-01 09:20:00.000000')
with db.engine.begin() as c:
 assert c.exec_driver_sql('select count(*) from questions').scalar()==0
 c.connection.driver_connection.executemany('INSERT INTO questions (id,display_order,content,question_type,category_compulsory,category_chapter,category_knowledge,difficulty,source,answer_markdown,review,image_paths,tags,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',questions())
 print('Inserted', c.exec_driver_sql('select count(*) from questions').scalar())
