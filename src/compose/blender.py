exec(open('gen.py').read().split("songs=[]")[0])
C={'D':('D3',[0,4,7,12,16]),'A':('A2',[0,4,7,12,16]),'Bm':('B2',[0,3,7,12,15]),'G':('G2',[0,4,7,12,16]),'Em':('E3',[0,3,7,12,15])}
intro=['D','A','Bm','G']
verse=['Bm','G','D','A','Bm','G','Em','A']
chorus=['D','A','Bm','G','D','A','G','A']
outro=['D','D','D','D']
order=intro+verse+chorus+verse+chorus+chorus+outro   # 48 小节
pat=[0,1,2,3,4,3,2,1]
arps=[x for k in order[:-2] for x in arp(chord(*C[k]),pat,.5,1)]+line('D3:.5 F#3:.5 A3:.5 D4:.5 F#4:.5 A4:.5 D5:5')
pad=[x for k in order for x in hold([chord(*C[k])[1]+12],4)]
def bassbar(k,sec):
    r=chord(*C[k])[0]-12
    if sec=='c': return [(nm(r),.5),(nm(r+12),.5)]*4
    if sec=='v': return [(nm(r),1.5),(nm(r),.5),(nm(r+7),2)]
    return [(nm(r),4)]
secs=['i']*4+['v']*8+['c']*8+['v']*8+['c']*16+['o']*4
bass=[x for k,s in zip(order,secs) for x in bassbar(k,s)]
V=line('F#4 F#4 B4 A4 G4:2 F#4 E4 F#4:1.5 A4:.5 D5 A4 E4:3 r F#4 F#4 B4 C#5 D5:2 C#5 B4 G4 B4 E5 D5 C#5:2 E5:2')
CH=line('D5:1.5 E5:.5 F#5 A5 A5:2 G5 F#5 F#5:1.5 E5:.5 D5 B4 D5:3 r D5:1.5 E5:.5 F#5 A5 B5:2 A5 G5 D5 E5 F#5 G5 A5:3 r')
CH2=CH[:-2]+line('A5:2 C#6:2')   # 最后一遍副歌前往上推
lead=rest(16)+V+CH+V+CH2+CH[:-2]+line('D6:4')[:0]+line('A5:4')+line('D6:4 A5:2 F#5:2 D6:8')
assert tot(V)==32 and tot(CH)==32
lead+=rest(192-tot(lead))
dr=drum('k...s...',4)+drum('k.h.s.h.',8)+drum('k.hks.hh',8)+drum('k.h.s.h.',8)+drum('k.hks.hh',15)+drum('s.s.ssss',1)+drum('k.......',1)+rest(12)
song_tr=[('p25',.045,lead),('pluck',.035,arps),('pad',.022,pad),('tri',.085,bass),('drum',.05,dr)]
L=[tot(n) for _,_,n in song_tr]; print(L); assert len(set(L))==1
bpm=120; print(round(L[0]*60/bpm),'s')
open('blender.js','w').write("  {title:'Blender 赞歌',by:'XM 原创',bpm:%d,echo:0.5,tracks:[\n"%bpm+',\n'.join(f"    {{w:'{w}',v:{v},n:seq('{S(n)}',1)}}" for w,v,n in song_tr)+"]},\n")
