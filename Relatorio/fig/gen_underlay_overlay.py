import xml.etree.ElementTree as ET, sys
r=ET.parse('/home/claude/proj/gh/ESR-TP2-main/Topologia/Topologia_test3.xml').getroot()
pos={};typ={}
for d in r.iter('device'): pos[d.get('name')]=(float(d.find('position').get('x')),float(d.find('position').get('y'))); typ[d.get('name')]=d.get('type')
for n in r.iter('network'): pos[n.get('name')]=(float(n.find('position').get('x')),float(n.find('position').get('y'))); typ[n.get('name')]='SWITCH'
ids={}
for d in r.iter('device'): ids[d.get('id')]=d.get('name')
for n in r.iter('network'): ids[n.get('id')]=n.get('name')
links=[(ids[l.get('node1')],ids[l.get('node2')]) for l in r.iter('link')]
ZO=3.3
RL={'R2':'below right=-1pt'}
PL={'Server2':'above=0.6pt','PC5':'above=0.6pt','PC6':'above=0.6pt','PC4':'above=0.6pt','Server':'above=0.6pt','Bootstrapper':'right=0.6pt'}   # altura do plano overlay
def P(n,z=0.0):
    x,y=pos[n]; u=x/1100*8.6; v=(740-y)/740*5.2
    return (u+0.62*v, 0.42*v+z)
OV={'S1':'Server','S2':'Server2','O1':'PC1','O2':'PC4','O3':'PC2','O4':'PC9','O5':'PC7'}
CLI={'PC5':'O2','PC3':'O3','PC8':'O4','PC6':'O5'}
OE=[('S1','O1'),('S1','O2'),('S1','O3'),('S2','O2'),('S2','O4'),('S2','O5'),('O1','O2'),('O1','O3'),('O2','O3'),('O2','O4'),('O2','O5'),('O3','O4'),('O4','O5')]
def plane(z,fill,label):
    c=[P_uv(-0.4,-0.45,z),P_uv(9.0,-0.45,z),P_uv(9.0,5.75,z),P_uv(-0.4,5.75,z)]
    s=f"\\fill[{fill}] "+" -- ".join(f"({a:.2f},{b:.2f})" for a,b in c)+" -- cycle;\n"
    s+=f"\\node[font=\\scriptsize\\bfseries,anchor=west] at ({c[1][0]+0.05:.2f},{c[1][1]+0.15:.2f}) {{{label}}};\n"
    return s
def P_uv(u,v,z): return (u+0.62*v, 0.42*v+z)
out=[]
out.append(plane(0,'black!4','Underlay (CORE)'))
out.append(plane(ZO,'blue!5','Overlay'))
# underlay links
for a,b in links:
    (x1,y1),(x2,y2)=P(a),P(b)
    out.append(f"\\draw[black!35,line width=0.4pt] ({x1:.2f},{y1:.2f}) -- ({x2:.2f},{y2:.2f});")
# underlay nodes
for n,t in typ.items():
    x,y=P(n)
    if t=='router': out.append(f"\\node[circle,fill=black!55,inner sep=1.1pt] at ({x:.2f},{y:.2f}) {{}};\\node[font=\\fontsize{{4.6}}{{5}}\\selectfont,black!60,{RL.get(n,'above right=-1pt')}] at ({x:.2f},{y:.2f}) {{{n}}};")
    elif t=='SWITCH': out.append(f"\\node[rectangle,fill=black!35,minimum size=3pt,inner sep=0pt] at ({x:.2f},{y:.2f}) {{}};")
    else:
        role=[k for k,v in OV.items() if v==n]
        col='blue!70!black' if role else ('green!45!black' if n in CLI else ('orange!80!black' if n=='Bootstrapper' else 'black!60'))
        lab=n if n!='Bootstrapper' else 'Boot.'
        out.append(f"\\node[rectangle,draw={col},fill=white,line width=0.5pt,minimum width=5pt,minimum height=3.5pt,inner sep=0pt] at ({x:.2f},{y:.2f}) {{}};\\node[font=\\fontsize{{5.2}}{{6}}\\selectfont,{col},{PL.get(n,'below=0.6pt')}] at ({x:.2f},{y:.2f}) {{{lab}}};")
# vertical mapping
for o,pc in OV.items():
    (x,y)=P(pc); (X,Y)=P(pc,ZO)
    out.append(f"\\draw[blue!50,dashed,line width=0.35pt] ({x:.2f},{y+0.06:.2f}) -- ({X:.2f},{Y-0.16:.2f});")
# overlay links
for a,b in OE:
    (x1,y1),(x2,y2)=P(OV[a],ZO),P(OV[b],ZO)
    out.append(f"\\draw[blue!70!black,line width=0.8pt] ({x1:.2f},{y1:.2f}) -- ({x2:.2f},{y2:.2f});")
for o,pc in OV.items():
    X,Y=P(pc,ZO)
    if o.startswith('S'):
        out.append(f"\\node[rectangle,rounded corners=1pt,fill=blue!55!black,text=white,font=\\fontsize{{6.5}}{{7}}\\selectfont\\bfseries,inner sep=1.4pt] at ({X:.2f},{Y:.2f}) {{{o}}};")
    else:
        out.append(f"\\node[circle,draw=blue!70!black,fill=white,line width=0.6pt,font=\\fontsize{{6.5}}{{7}}\\selectfont\\bfseries,inner sep=0.6pt,minimum size=9pt] at ({X:.2f},{Y:.2f}) {{{o}}};")
open('fig.tikz','w').write("\\begin{tikzpicture}\n"+"\n".join(out)+"\n\\end{tikzpicture}\n")
