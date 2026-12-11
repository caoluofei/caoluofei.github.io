exec(open('gen.py').read().split("songs=[]")[0])
songs=[]
ROOT={'E':40,'F':41,'F#':42,'G':43,'G#':44,'A':45,'A#':46,'B':47,'C':48,'C#':49,'D':50,'D#':51}
def rt(ch): return ROOT[ch.rstrip('m')]
def gtr_bar(ch,pat):
    r=nm(rt(ch)); out=[]
    for c in pat:
        if c=='x': out.append([r,.5])
        elif c=='-': out[-1][1]+=.5
        else: out.append(['r',.5])
    return [tuple(x) for x in out]
def build(title,bpm,echo,secs,lead_v=.045,gtr_v=.028,arp=False):
    """secs: list of (chords[], melody str or None, gtr pattern, kick/snare pattern, hat pattern, crash?)"""
    lead,gtr,bass,ks,hh,cr,pl=[],[],[],[],[],[],[]
    for chords,mel,gp,kp,hp,crash in secs:
        n=len(chords)
        m=line(mel) if mel else rest(4*n)
        assert tot(m)==4*n,(title,mel[:20],tot(m),4*n)
        lead+=m
        for ch in chords:
            gtr+=gtr_bar(ch,gp)
            b=nm(rt(ch)); bass+=[(b,.5)]*8 if gp.count('x')>=4 else [(b,2),(b,2)]
            ks+=drum(kp,1) if kp else rest(4); hh+=drum(hp,1) if hp else rest(4)
            if arp:
                r=rt(ch)+12; third=4 if not ch.endswith('m') else 3
                pl+=[(nm(x),.5) for x in [r,r+7,r+12,r+12+third,r+19,r+12+third,r+12,r+7]]
        cr+=[('c',4*n)] if crash else rest(4*n)
    tr=[('p25' if bpm>120 else 'p50',lead_v,lead),('gtr',gtr_v,gtr),('tri',.08,bass),('drum',.05,ks),('drum',.028,hh),('drum',.03,cr)]
    if arp: tr.insert(2,('pluck',.03,pl))
    L=[tot(n) for _,_,n in tr]; assert len(set(L))==1,(title,L)
    songs.append((title,bpm,echo,tr))

# 1 笨蛋公路 — 日系强力流行摇滚，E 大调，蹦着走
V=['E','B','C#m','A','E','B','C#m','A']; C=['A','B','E','C#m','A','B','E','E']
v1='B4:.5 B4:.5 B4 G#4 E4 F#4:2 r D#4 E4 E4 G#4 C#5 B4:3 r B4:.5 B4:.5 B4 G#4 B4 C#5:2 B4 A4 G#4 F#4 E4 G#4 F#4:3 r'
c1='C#5 C#5 B4 C#5 D#5:2 B4:2 E5:1.5 E5:.5 D#5 B4 G#4:3 r C#5 C#5 B4 C#5 D#5 E5 F#5:2 G#5:2 F#5 E5 E5:3 r'
G8='xxxxxxxx'; P='x.xx.xx.'
build('笨蛋公路',168,0.25,[
 (['E','B','C#m','A'],None,'x---x-xx','k.k.s.k.','h.h.h.h.',True),
 (V,v1,P,'k..ks.k.','h.h.h.h.',True),(C,c1,G8,'k.k.s.k.','hhhhhhhh',True),
 (V,v1,P,'k..ks.k.','h.h.h.h.',True),(C,c1,G8,'k.k.s.k.','hhhhhhhh',True),(C,c1,G8,'k.k.s.k.','hhhhhhhh',True),
 (['E','E'],'E5:4 r:4','x-------','k.......','........',True)])

# 2 曼彻斯特的雨 — 英伦摇滚大合唱，G 大调，慢一点、很满
V=['G','D','Em','C','G','D','Em','C']; C=['C','D','G','Em','C','D','G','G']
v2='B4:2 A4 G4 A4:3 r G4 B4 D5 B4 C5:3 r B4:2 A4 G4 F#4:2 A4:2 G4:1.5 A4:.5 B4 G4 E4:3 r'
c2='E5:2 D5 C5 D5:3 A4 B4:2 D5 G5 E5:3 r E5:2 D5 C5 D5 E5 F#5 A5 G5:4 r:4'
STR='x-x-x-x-'
build('曼彻斯特的雨',84,0.75,[
 (['G','D','Em','C'],None,'x-------','k...s...','h.h.h.h.',True),
 (V,v2,STR,'k...s...','h.h.h.h.',True),(C,c2,'x-xxx-xx','k.k.s...','hhhhhhhh',True),
 (V,v2,STR,'k...s...','h.h.h.h.',True),(C,c2,'x-xxx-xx','k.k.s...','hhhhhhhh',True),
 (['G','G'],'G4:8','x-------','k.......','........',True)],lead_v=.05,gtr_v=.024)

# 3 环八号线 — 快、紧、有点焦躁的日系吉他摇滚，A 大调 / 升 F 小调
V=['D','A','E','F#m','D','A','E','F#m']; C=['D','E','C#m','F#m','D','E','A','A']
v3='F#4 A4 F#4 E4 C#4:2 r E4 G#4 B4 G#4 F#4 A4:3 r F#4 A4 D5 C#5 C#5:2 B4 A4 B4 G#4 E4 G#4 F#4:4'
c3='A4 D5 D5 E5 E5:2 F#5 E5 E5 C#5 B4 C#5 A4:3 r A4 D5 D5 E5 F#5:2 G#5:2 A5:2 E5 C#5 A5:3 r'
build('环八号线',176,0.25,[
 (['F#m','D','E','E'],None,'x.xx.x.x','k.k.s.k.','hhhhhhhh',True),
 (V,v3,'x.xx.x.x','k..ks.k.','hhhhhhhh',True),(C,c3,G8,'k.k.s.ks','hhhhhhhh',True),
 (V,v3,'x.xx.x.x','k..ks.k.','hhhhhhhh',True),(C,c3,G8,'k.k.s.ks','hhhhhhhh',True),(C,c3,G8,'k.k.s.ks','hhhhhhhh',True),
 (['A','A'],'A4:8','x-------','k.......','........',True)])

# 4 车库星期六 — 三个和弦的车库朋克，A 大调，最快
V=['A','D','E','D','A','D','E','D']; C=['D','E','A','F#m','D','E','A','A']
v4='E5 E5 E5 C#5 D5:2 A4:2 B4 B4 B4 G#4 A4:3 r E5 E5 E5 C#5 F#5:2 E5 D5 E5 D5 B4 G#4 A4:3 r'
c4='F#5:2 F#5 E5 E5:2 B4:2 C#5 E5 A5 E5 F#5:3 r F#5:2 F#5 E5 G#5:2 B5:2 A5:4 r:4'
build('车库星期六',192,0.25,[
 (['A','A','D','E'],None,G8,'k.k.k.k.','........',True),
 (V,v4,G8,'k.s.k.s.','h.h.h.h.',True),(C,c4,G8,'k.s.k.s.','hhhhhhhh',True),
 (V,v4,G8,'k.s.k.s.','h.h.h.h.',True),(C,c4,G8,'k.s.k.s.','hhhhhhhh',True),(C,c4,G8,'k.s.k.s.','hhhhhhhh',True),
 (['A','A'],'A5:2 E5:2 A4:4','x.x.x---','k.k.k...','........',True)])

# 5 最后一班电车 — 慢摇滚情歌，D 大调，越往后越响
V=['D','A','Bm','G','D','A','G','A']; C=['G','A','F#m','Bm','G','A','D','D']
v5='F#4:2 A4 F#4 E4:3 r D4 F#4 B4 A4 G4:3 r F#4:2 A4 D5 C#5:2 B4 A4 B4:1.5 A4:.5 G4 E4 E4:3 r'
c5='D5:2 D5 E5 E5:2 C#5:2 C#5 A4 C#5 E5 D5:3 r B4:2 D5 G5 F#5:2 E5:2 D5:4 r:4'
build('最后一班电车',76,1,[
 (['D','A','G','A'],None,'x-------',None,None,False),
 (V,v5,'x-------',None,'h...h...',False),(C,c5,'x---x---','k...s...','h.h.h.h.',True),
 (V,v5,'x---x---','k...s...','h.h.h.h.',False),(C,c5,'x-x-x-x-','k.k.s...','hhhhhhhh',True),
 (['D','D','D','D'],'D5:4 A4:4 D4:8','x-------','k.......','........',True)],lead_v=.05,gtr_v=.022,arp=True)

js=[]
for t,bpm,echo,tr in songs:
    print(t,bpm,round(tot(tr[0][2])*60/bpm),'s')
    js.append(f"  {{title:'{t}',by:'XM 原创',bpm:{bpm},echo:{echo},tracks:[\n"+',\n'.join(f"    {{w:'{w}',v:{v},n:seq('{S(n)}',1)}}" for w,v,n in tr)+"]},")
open('rock.js','w').write('\n'.join(js)+'\n')
