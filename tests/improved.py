"""Las tres escenas de comparación con las herramientas de la fase 3 (guardadas como mejor_*).
Uso: python tests/improved.py <carpeta> retrato,mesa,pared .655 2.05  (altura de la mesa y Z de la columna)"""
import sys,json,base64,io
sys.path.insert(0,__import__('os').path.dirname(__import__('os').path.dirname(__import__('os').path.abspath(__file__))))
import server as s,poses
from PIL import Image
S=sys.argv[1]; which=sys.argv[2].split(','); J=json.loads
P={p['n']:p['path'] for p in poses.catalog()}
C={n:f'female/MyChara/{n}.png' for n in('Alice','Emma','Camille','Eleanor')}|{'Asmon':'male/Koikatu_M_20260929223022423_Asmon V.png'}
char=lambda n,**k:J(s.add_character(C[n],**k))['id']
def done(n):
    s.save_scene(f'mejor_{n}','Escena de comparación tras la fase 3',['base'],overwrite=True)
    print(n,[(i['id'],i['detail']) for i in s.call('check',floor=0)['issues']],flush=True)
    open(f'{S}\\after_{n}.png','wb').write(base64.b64decode(s.call('render',width=1280,height=720)))
    open(f'{S}\\v_{n}.jpg','wb').write(base64.b64decode(s.call('capture_views',size=480,yaw=0)))
from server import call
TOP=float(sys.argv[3]); WALLZ=float(sys.argv[4])
def cheat(c,o,pt,tilt):
    s.look_at(c,point=pt,eyes=False,tilt=tilt); s.look_at(c,target_id=o,head=False)
desk=lambda: next((i['other_id'] for i in s.call('check')['issues'] if 'desk' in i['detail']),None)
if 'retrato' in which:
    s.open_studio_scene(backup=False); s.set_map(24)
    a=char('Eleanor',position=[-1.7,0,.2],rotation=[0,-20,0])
    s.load_pose(a,P[785]); s.relax_pose(a,'relaxed',weight=.5,hands=False); s.set_expression(a,'smile')
    s.look_at(a,point=[-1.6,1.42,2],tilt=6)
    s.set_camera(target=[-1.78,1.36,.2],rotation=[1,182,0],distance=1.75,fov=23); done('retrato')
if 'mesa' in which:
    s.open_studio_scene(backup=False); s.set_map(24)
    a=char('Alice',position=[.1,0,.6],rotation=[0,180,0]); b=char('Asmon',position=[1,0,.6],rotation=[0,180,0])
    ch={i['id']:i['other_id'] for i in s.call('check')['issues'] if 'isu' in i['detail']}
    s.load_pose(a,P[256]); s.load_pose(b,P[255]); 
    s.sit_on(a,ch[a],yaw=8,forward=-.02); s.sit_on(b,ch[b],yaw=-10,forward=-.02); d=desk(); print('mesa',d)
    s.relax_pose(a,'curious'); s.relax_pose(b,'relaxed')
    H=[]
    for c,l,x,z,f in((a,'left_hand',.26,.17,[-.45,0,-1]),(a,'right_hand',-.04,.2,[.6,0,-.8]),(b,'left_hand',1.1,.1,[-.8,0,-.6]),(b,'right_hand',.84,.17,[.2,0,-1])):
        r=J(s.reach(c,l,point=[x,TOP,z],side='above',fingers=f)); H.append((l,round(r['miss_distance'],3),r.get('body_lean')))
    print(H)
    cheat(a,b,[.85,1.12,-.35],-5); cheat(b,a,[.1,1.05,-.05],4); s.set_expression(a,'happy'); s.set_expression(b,'smile'); s.refresh_contacts()
    s.set_camera(target=[.55,.98,.35],rotation=[7,6,0],distance=3,fov=23); done('mesa')
if 'pared' in which:
    s.open_studio_scene(backup=False); s.set_map(24)
    a=char('Emma',position=[-3.1,0,WALLZ],rotation=[0,180,0]); b=char('Asmon',position=[-2.3,0,1.85],rotation=[0,-112,0])
    s.load_pose(a,P[139]); s.load_pose(b,P[28])
    s.relax_pose(a,'relaxed'); s.relax_pose(b,'relaxed',weight=-.5,hands=False)
    cheat(a,b,[-2.35,1.4,1.3],5); cheat(b,a,[-3.1,1.3,1.55],-3); s.set_expression(a,'smile'); s.set_expression(b,'happy')
    s.set_camera(target=[-2.72,1.02,1.8],rotation=[3,8,0],distance=4.1,fov=23); done('pared')
