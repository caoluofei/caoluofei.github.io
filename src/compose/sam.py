exec(open('gen.py').read().split("songs=[]")[0])
songs=[]
def song(title,bpm,echo,tracks):
    L=[tot(n) for _,_,n in tracks]; assert len(set(L))==1,(title,L); songs.append((title,bpm,echo,tracks))
# 背货的人 — B 小调，脚步一样的底鼓从头走到尾，低音铺底，旋律坚定一点
A=[('B2',[0,7,12,14,15]),('G2',[0,7,12,14,16]),('D3',[0,7,12,14,16]),('A2',[0,7,12,14,16])]
B=[('E2',[0,7,12,14,15]),('G2',[0,7,12,14,16]),('B2',[0,7,12,14,15]),('F#2',[0,7,12,13,16])]
order=A+A+B+A+B+A+[('B2',[0,7,12,14,15]),('B2',[0,7,12,14,15])]   # 26 小节
pat=[0,1,2,1,3,1,4,1]
arps=rest(16)+[x for r,i in order[4:24] for x in arp(chord(r,i),pat,.5,1)]+rest(8)
pad=[x for r,i in order for x in hold([chord(r,i)[1]],4)]
pad2=[x for r,i in order for x in hold([chord(r,i)[4]],4)]
bass=rest(16)+[x for r,i in order[4:24] for x in [(nm(chord(r,i)[0]-12),3),(nm(chord(r,i)[0]-12),1)]]+rest(8)
mel=rest(48)+line('F#4:2 B4:2 C#5:3 D5 E5:2 D5 C#5 B4:4 A4:2 D5:2 E5:3 F#5 E5:4 r:2 D5 C#5 B4:2 C#5:2 D5:4 C#5:2 B4 A#4 B4:6 r:2')
mel+=line('F#5:3 E5 D5:4 E5:2 D5 C#5 B4:4 A4:2 B4 C#5 D5:3 E5 F#5:4 A5:4 G5:2 F#5 E5 D5:2 C#5:2 D5:4 C#5:2 A#4:2 B4:8')
mel+=rest(104-tot(mel))
steps=drum('k...k...',24)+drum('k.......',1)+rest(4)
gear=rest(32)+drum('..h...h.',16)+rest(8)
song('背货的人',70,.75,[('pad',.03,pad),('pad',.018,pad2),('pluck',.04,arps),('tri',.08,bass),('bell',.065,mel),('drum',.05,steps),('drum',.012,gear)])
for t,bpm,echo,tr in songs:
    print(t,round(tot(tr[0][2])*60/bpm),'s')
    open('sam.js','w').write(f"  {{title:'{t}',by:'XM 原创',bpm:{bpm},echo:{echo},tracks:[\n"+',\n'.join(f"    {{w:'{w}',v:{v},n:seq('{S(n)}',1)}}" for w,v,n in tr)+"]},\n")
