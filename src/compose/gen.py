# 生成几首“荒野行走”氛围的原创 8bit 曲子 → JS 的 SONGS 条目
NAMES=['C','C#','D','D#','E','F','F#','G','G#','A','A#','B']
def nm(m): return NAMES[m%12]+str(m//12-1)
def M(s):  # 'D4' -> midi
    import re; a,b,c=re.match(r'([A-G])(#?)(\d)',s).groups(); return (int(c)+1)*12+{'C':0,'D':2,'E':4,'F':5,'G':7,'A':9,'B':11}[a]+(1 if b else 0)
def S(notes): return ' '.join(f'{n}:{d:g}' if d!=1 else n for n,d in notes)
def tot(notes): return sum(d for _,d in notes)
def rest(b): return [('r',b)]
def chord(root,ints): r=M(root); return [r+i for i in ints]
def arp(ch,pat,unit,bars,bpb=4):
    out=[]; steps=int(bpb/unit)
    for _ in range(bars):
        for k in range(steps): out.append((nm(ch[pat[k%len(pat)]]),unit))
    return out
def hold(ms,beats): return [(nm(m),beats) for m in ms]
def line(s):  # 'A4:2 r:1 C5'
    out=[]
    for t in s.split():
        n,_,d=t.partition(':'); out.append((n,float(d) if d else 1.0))
    return out
def drum(pat,bars,unit=.5): return [(('r' if c=='.' else c),unit) for _ in range(bars) for c in pat]
songs=[]
def song(title,bpm,echo,tracks):
    L=[tot(n) for _,_,n in tracks]; assert len(set(L))==1,(title,L)
    songs.append((title,bpm,echo,tracks))

# 1 无人之路 — D 多利亚，慢速拨弦琶音 + 长音铺底 + 稀疏铃声旋律
prog=[('D3',[0,7,14,15,19]),('A#2',[0,7,14,16,19]),('F3',[0,7,14,16,19]),('C3',[0,7,14,16,21])]  # Dm(add9) Bbmaj(add9) F(add9) C6/9
prog2=[('G2',[0,7,14,15,19]),('A#2',[0,7,14,16,19]),('D3',[0,7,14,15,19]),('A2',[0,7,14,17,19])]
pat=[0,1,2,3,4,3,2,1]
def sec(pr,bars_each=1): 
    return [x for r,i in pr for x in arp(chord(r,i),pat,.5,bars_each)]
pl=sec(prog)+sec(prog)+sec(prog)+sec(prog2)+sec(prog)+sec(prog2)
pad=rest(16)+[x for r,i in prog+prog+prog2+prog+prog2 for x in hold([chord(r,i)[1]+12],4)]
padb=rest(16)+[x for r,i in prog+prog+prog2+prog+prog2 for x in hold([chord(r,i)[2]+12-2 if False else chord(r,i)[3]+12],4)]
bass=rest(16)+[x for r,i in prog+prog+prog2+prog+prog2 for x in hold([chord(r,i)[0]-12],4)]
mel=rest(32)+line('r:2 A4 D5 E5:4 r:1 F5 E5:2 D5 C5:3 r:2 A4:2 r:2 C5 D5:1.5 A4:.5 A#4:4 r:2 G4 A4 F4:6 r:2 A4 D5 E5:4 r:1 F5 G5:2 A5 G5:2 F5:2 E5:4 r:2 D5 E5 F5:2 E5:1.5 D5:.5 C#5:4 D5:4 r:4')
mel+=rest(96-tot(mel))
song('无人之路',72,.5,[('pluck',.05,pl),('pad',.022,pad),('pad',.018,padb),('tri',.07,bass),('bell',.055,mel)])

# 2 远方的信号 — E 小调，轻扫弦 + 假声似的方波旋律，副歌进轻鼓
P=[('E3',[0,7,12,15,19]),('C3',[0,7,12,16,19]),('G2',[0,7,12,16,19]),('D3',[0,7,12,14,18])]
P2=[('A2',[0,7,12,15,19]),('C3',[0,7,12,16,19]),('E3',[0,7,12,15,19]),('B2',[0,7,12,17,19])]
strum=[0,2,1,3,4,3,1,2]
def sec2(pr): return [x for r,i in pr for x in arp(chord(r,i),strum,.5,1)]
g=sec2(P)+sec2(P)+sec2(P)+sec2(P2)+sec2(P)+sec2(P2)+sec2(P)
bass2=[x for r,i in (P+P+P+P2+P+P2+P) for x in [(nm(chord(r,i)[0]-12),1.5),(nm(chord(r,i)[0]-12),.5),(nm(chord(r,i)[1]-12),2)]]
v=rest(16)+line('B4:1.5 G4:.5 E4:2 r:1 E4 G4 A4 B4:2 A4 G4 D5:3 r:1 B4:1.5 G4:.5 E4:2 r:1 D4 E4 G4 A4:3 G4 F#4:4')
v+=line('E5:2 D5 B4 C5:3 r:1 B4:1.5 A4:.5 G4 E4 G4:2 A4:2 E5:2 G5 F#5 E5:3 D5 B4:4 r:4')
v+=line('B4:1.5 G4:.5 E4:2 r:1 E4 G4 A4 B4:2 A4 G4 D5:3 r:1 G4:2 A4 B4 E4:12')
v+=rest(112-tot(v))
pad2=[x for r,i in (P+P+P+P2+P+P2+P) for x in hold([chord(r,i)[3]+12],4)]
dr=rest(48)+drum('k...k...',8)+drum('k.......',4)+rest(16)+rest(16)
dr+=rest(112-tot(dr))
song('远方的信号',84,.36,[('pluck',.045,g),('tri',.075,bass2),('p25',.032,v),('pad',.018,pad2),('drum',.035,dr)])

# 3 雨后结绳 — A 小调钢琴似的铃声，慢，回声很长
pr3=[('A2',[0,12,19,23,24]),('F2',[0,12,19,23,28]),('C3',[0,12,16,19,23]),('G2',[0,12,16,19,21])]
def bellarp(pr): 
    o=[]
    for r,i in pr: c=chord(r,i); o+= [(nm(c[1]),1),(nm(c[2]),1),(nm(c[3]),1),(nm(c[4]),1)]
    return o
b1=bellarp(pr3)*2+bellarp(pr3)*2+bellarp(pr3)*2
low=[x for r,i in pr3*6 for x in hold([chord(r,i)[0]],4)]
top=rest(32)+line('E5:3 D5 C5:4 B4:3 C5 G4:4 A4:2 B4 C5 E5:4 D5:6 r:2 E5:3 G5 A5:4 G5:2 E5 D5 C5:4 B4:2 C5 D5 A4:8 r:8')
top+=rest(96-tot(top))
song('雨后结绳',60,.75,[('bell',.05,b1),('pad',.026,low),('bell',.06,top)])

# 4 归途 — C 利底亚，温暖一点的收尾，后半段进鼓
pr4=[('C3',[0,7,14,16,19]),('D3',[0,7,9,14,18]),('E3',[0,7,10,14,15]),('A2',[0,7,10,14,15]),('F2',[0,7,11,14,16]),('G2',[0,7,14,16,19]),('C3',[0,7,14,16,19]),('C3',[0,7,14,16,19])]
pat4=[0,1,2,3,4,2,3,1]
g4=[x for r,i in pr4*3 for x in arp(chord(r,i),pat4,.5,1)]
bass4=[x for r,i in pr4*3 for x in [(nm(chord(r,i)[0]-12),2),(nm(chord(r,i)[1]-12),2)]]
m4=rest(32)+line('E5:2 G5 E5 D5:4 F#5:2 A5 F#5 E5:4 G5:2 E5 D5 B4:2 C5:2 A4:4 r:2 C5 D5 E5:2 F5:2 G5:4 r:2 E5 G5 C6:6 r:2 B5:2 A5 G5 E5:4 F#5:2 E5 D5 E5:4 D5:2 B4 C5 A4:4 r:4 C5:4 B4:2 D5:2 C5:8')
m4+=rest(96-tot(m4))
pad4=[x for r,i in pr4*3 for x in hold([chord(r,i)[3]+12],4)]
dr4=rest(48)+drum('k...s...',12)
song('归途',76,.4,[('pluck',.045,g4),('tri',.075,bass4),('p50',.026,m4),('pad',.02,pad4),('drum',.03,dr4)])

js=[]
for t,bpm,echo,tr in songs:
    sec=tot(tr[0][2])*60/bpm
    print(t,bpm,'bpm',round(sec),'s')
    js.append(f"  {{title:'{t}',by:'XM 原创',bpm:{bpm},echo:{echo},tracks:[\n"+',\n'.join(f"    {{w:'{w}',v:{v},n:seq('{S(n)}',1)}}" for w,v,n in tr)+"]},")
open('/home/claude/compose/songs.js','w').write('\n'.join(js)+'\n')
