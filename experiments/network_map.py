import json
from pathlib import Path

from scripts import config

ROOT = config.BASE_DIR
J = lambda *p: json.loads(ROOT.joinpath(*p).read_text(encoding="utf-8"))
SHORT = {"Universitätsspital Zürich (USZ)": "USZ", "Inselspital Bern (Universitätsspital Bern)": "Inselspital Bern", "Hôpitaux Universitaires de Genève (HUG)": "HUG",
         "Centre Hospitalier Universitaire Vaudois (CHUV)": "CHUV", "Universitätsspital Basel / Clarunis": "USB / Clarunis", "Kantonsspital St. Gallen / HOCH Health Ostschweiz": "KSSG St. Gallen",
         "Luzerner Kantonsspital (LUKS)": "LUKS Luzern", "Epatocentro Ticino": "Epatocentro Ticino", "Ente Ospedaliero Cantonale (EOC)": "EOC Ticino",
         "Ospedale Regionale di Lugano, Civico (EOC)": "EOC Lugano", "Kantonsspital Baselland (KSBL)": "KSBL Liestal", "Kantonsspital Aarau (KSA)": "KSA Aarau",
         "Kantonsspital Winterthur (KSW)": "KSW Winterthur", "Kantonsspital Graubünden (KSGR)": "KSGR Chur",
         "Zentrum für Gastroenterologie und Hepatologie (ZGH)": "ZGH Zürich", "GastroZentrum Hirslanden (Zurich)": "GastroZentrum Hirslanden"}
GROUPS = [("Hepatology", "Hepatology", "#0b6e99"), ("GI/IBD", "GI / IBD", "#d98a1f"), ("Interventional ERCP", "Interventional (ERCP)", "#2e8b57")]
TYPES = [("coauthorship", "Published together", "#1f3a5f", ""), ("shared_trial", "Same clinical trial", "#7b3fa0", ""), ("shared_cohort", "Same Swiss cohort", "#1b998b", ""),
         ("shared_session", "Same congress session", "#d1495b", ""), ("same_hospital", "Same hospital", "#7f8c8d", "5 4")]


def role_text(k):
    for r in k["team_page_roles"]:
        if r.get("role_text") and "peopledatalabs" not in (r.get("page_url") or ""):
            return r["role_text"].split("|")[-1].strip()[:80]
    return (k.get("designation") or "").split(" / ")[-1][:80]


def reason(t, d):
    if t == "coauthorship":
        n = d["papers_excl_large"]
        if n:
            return f"Published {n} paper{'s' if n > 1 else ''} together (latest {d['latest_year']})", d["evidence_url"]
        return f"Named on the same large multi-author paper{'s' if d['shared_papers'] > 1 else ''} ({d['shared_papers']})", d["evidence_url"]
    if t == "same_hospital":
        return f"Both work at {SHORT.get(d['hospital'], d['hospital'])}", None
    items = list(dict.fromkeys(d["items"]))
    if t == "shared_session":
        items = list(dict.fromkeys(i.split(": ")[0].replace("Journées pluridisciplinaires de pathologie hépatobiliaire, pancréatique et digestive", "Multidisciplinary hepatobiliary, pancreatic and digestive pathology days") for i in items))
    txt = "; ".join(items[:3]) + (f" (+{len(items) - 3} more)" if len(items) > 3 else "")
    prefix = {"shared_trial": "Both named in trial: ", "shared_cohort": "Both listed in: ", "shared_session": "Both on the programme of: "}[t]
    return prefix + txt, next((u for u in d["urls"] if u), None)


def run():
    net = J("data", "gold", "network.json")
    sh = {x["name"]: x for x in J("data", "gold", "shortlist.json")["shortlist"]}
    gold = {k["kol_id"]: k for k in J("data", "gold", "kols.json")["kols"]}
    nodes_in = {n["name"]: n for n in net["nodes"]}
    gi = {g[0]: i for i, g in enumerate(GROUPS)}
    order = sorted(nodes_in, key=lambda n: (gi[nodes_in[n]["axis"]], nodes_in[n]["hospital"], nodes_in[n]["overall_rank"]))
    idx = {n: i for i, n in enumerate(order)}
    nodes = []
    for n in order:
        x, k = sh[n], gold[sh[n]["id"]]
        nodes.append({"name": n, "group": gi[x["axis"]], "hospital": SHORT.get(x["hospital"], x["hospital"]), "city": k["city"], "role": role_text(k), "score": round(x["composite"], 2),
                      "rank": x["rank"], "papers": k["hepatology_gi_papers_2016_2026"], "psc": k["psc_papers"]})
    links = []
    for e in net["edges"]:
        for t, label, color, dash in TYPES:
            d = e["detail"].get(t)
            if d:
                text, url = reason(t, d)
                strength = d["papers_excl_large"] if t == "coauthorship" else d.get("count", 1)
                links.append({"a": idx[e["a"]], "b": idx[e["b"]], "t": t, "s": strength, "text": text, "url": url})
    data = {"nodes": nodes, "links": links, "types": [{"key": k, "label": l, "color": c, "dash": d} for k, l, c, d in TYPES],
            "groups": [{"label": l, "color": c} for _, l, c in GROUPS], "total": len(nodes), "total_scored": len(J("data", "gold", "scores.json")["kols"])}
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\/")
    script = SCRIPT.replace("__DATA__", payload)
    html = TEMPLATE.replace("__SCRIPT__", script)
    out = Path(__file__).resolve().parent / "network_map.html"
    out.write_text(html, encoding="utf-8")
    print("saved", out)
    print("nodes", len(nodes), "links", len(links))


TEMPLATE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PSC KOL Network Map</title>
<style>
:root{--ink:#10222e;--mute:#5b6b77;--line:#d8dee4;--navy:#0b3d5c}
*{box-sizing:border-box}html,body{height:100%;margin:0}
body{font-family:"Segoe UI",Arial,sans-serif;color:var(--ink);background:#fff;display:flex;flex-direction:column;overflow:hidden}
header{padding:10px 24px 8px;display:flex;align-items:baseline;gap:18px;flex-wrap:wrap}
h1{margin:0;font-size:20px;color:var(--navy)}header p{margin:0;color:var(--mute);font-size:14px}
.bar{display:flex;gap:8px;align-items:center;flex-wrap:wrap;padding:6px 24px;border-bottom:1px solid var(--line);background:#f7f9fb}
.bar b{font-size:13px;color:var(--mute);margin-right:4px}
.chip{display:flex;align-items:center;gap:8px;border:1.5px solid var(--line);background:#fff;border-radius:20px;padding:4px 12px;font-size:13.5px;cursor:pointer;user-select:none;color:var(--ink)}
.chip i{display:inline-block;width:26px;height:0;border-top:3px solid}
.chip.off{opacity:.45;background:transparent}.chip:hover{border-color:#8aa}
main{flex:1;position:relative;min-height:0}
svg{width:100%;height:100%;display:block}
.legend{margin-left:auto;display:flex;gap:16px;align-items:center;font-size:14px}
.legend span{display:flex;align-items:center;gap:8px}.legend em{width:14px;height:14px;border-radius:50%;display:inline-block}
.legend small{color:var(--mute);font-size:12px}
#tip{position:fixed;pointer-events:none;background:#10222e;color:#fff;border-radius:8px;padding:8px 12px;font-size:13px;line-height:1.4;max-width:340px;display:none;z-index:9;box-shadow:0 4px 14px rgba(0,0,0,.25)}
#tip b{font-size:14px}#tip div{margin-top:3px;color:#d7e0e7}
#card{position:absolute;top:0;right:0;bottom:0;width:410px;max-width:100%;background:#fff;border-left:1px solid var(--line);box-shadow:-8px 0 24px rgba(0,0,0,.08);transform:translateX(105%);transition:transform .2s;overflow:auto;z-index:5}
#card.open{transform:none}
.cardh{padding:18px 20px 14px;border-bottom:1px solid var(--line);position:sticky;top:0;background:#fff;z-index:1}
.x{position:absolute;right:14px;top:12px;border:0;background:#eef2f5;border-radius:50%;width:30px;height:30px;font-size:18px;cursor:pointer;color:var(--mute)}
.cardh h2{margin:0 36px 4px 0;font-size:20px;color:var(--navy)}
.tag{display:inline-block;font-size:12px;color:#fff;border-radius:12px;padding:2px 10px;margin-bottom:6px}
.sub{color:var(--mute);font-size:13.5px;line-height:1.35}
.stats{display:flex;gap:10px;margin-top:12px}.stat{flex:1;background:#f2f6f9;border-radius:8px;padding:8px 6px;text-align:center}
.stat b{display:block;font-size:18px;color:var(--navy)}.stat span{font-size:11.5px;color:var(--mute)}
.sec{padding:12px 20px 4px}.sec h3{margin:0 0 6px;font-size:14px;display:flex;align-items:center;gap:8px}
.sec h3 i{width:22px;border-top:3px solid;display:inline-block}.sec h3 s{text-decoration:none;color:var(--mute);font-weight:400}
.row{padding:8px 10px;margin:0 -10px;border-radius:8px}.row:hover{background:#f2f6f9}
.row a.n{font-weight:600;color:var(--navy);cursor:pointer;text-decoration:none;font-size:14px}.row a.n:hover{text-decoration:underline}
.row p{margin:2px 0 0;font-size:13px;color:var(--mute);line-height:1.35}.row p a{color:#1a4f8a;margin-left:6px;white-space:nowrap}
.pair{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.pair a{font-weight:700;color:var(--navy);cursor:pointer;font-size:18px}
.none{padding:20px;color:var(--mute)}
.hint{position:absolute;left:50%;bottom:16px;transform:translateX(-50%);background:var(--navy);color:#fff;border-radius:20px;padding:7px 18px;font-size:14px;opacity:.95;pointer-events:none;transition:opacity .3s}
</style></head><body>
<header><h1>Network Mapping</h1><p>Click a KOL or a line to see who is connected and why.</p></header>
<div class="bar" id="bar"><b>Show connections:</b></div>
<main><svg id="svg"></svg>
<div class="hint" id="hint">Click any KOL</div>
<aside id="card"></aside></main><div id="tip"></div>
<script>
__SCRIPT__
</script></body></html>
"""


SCRIPT = r"""const D=__DATA__;const NS="http://www.w3.org/2000/svg",CARD_W=410;
const svg=document.getElementById("svg"),tip=document.getElementById("tip"),card=document.getElementById("card"),main=document.querySelector("main");
const T=Object.fromEntries(D.types.map(t=>[t.key,t]));
let enabled=new Set(["coauthorship"]),sel=null;
const n=D.nodes.length;
D.nodes.forEach((d,i)=>{d.i=i;d.links=[];});
D.links.forEach(l=>{D.nodes[l.a].links.push(l);D.nodes[l.b].links.push(l);});
const pairs={};D.links.forEach(l=>{const k=l.a+"-"+l.b;(pairs[k]=pairs[k]||[]).push(l);});
const el=(t,a,p)=>{const e=document.createElementNS(NS,t);for(const k in a)e.setAttribute(k,a[k]);(p||svg).appendChild(e);return e;};
const other=(l,i)=>l.a===i?l.b:l.a;
const gc=d=>D.groups[d.group].color;
const rad=d=>9+(d.score-1.8)*14;

function rng(seed){return()=>{seed=(seed*1664525+1013904223)%4294967296;return seed/4294967296;};}
(function(){
 const r=rng(7),anchors=[[.27,.5],[.75,.42],[.52,.9]];
 const P=D.nodes.map(d=>({x:anchors[d.group][0]+(r()-.5)*.25,y:anchors[d.group][1]+(r()-.5)*.25,vx:0,vy:0}));
 const co=D.links.filter(l=>l.t==="coauthorship"&&l.s>0);
 for(let it=0;it<500;it++){
  const cool=1-it/500;
  for(let i=0;i<n;i++)for(let j=i+1;j<n;j++){let dx=P[i].x-P[j].x,dy=P[i].y-P[j].y,d2=dx*dx+dy*dy+1e-4,f=.0030/d2;if(f>.05)f=.05;const d=Math.sqrt(d2);P[i].vx+=dx/d*f;P[i].vy+=dy/d*f;P[j].vx-=dx/d*f;P[j].vy-=dy/d*f;}
  co.forEach(l=>{const a=P[l.a],b=P[l.b];const dx=b.x-a.x,dy=b.y-a.y,d=Math.hypot(dx,dy)+1e-6;const k=.006*Math.log(1+l.s)/Math.log(30);const f=k*(d-.14);a.vx+=dx/d*f;a.vy+=dy/d*f;b.vx-=dx/d*f;b.vy-=dy/d*f;});
  D.nodes.forEach((d,i)=>{const an=anchors[d.group];P[i].vx+=(an[0]-P[i].x)*.006;P[i].vy+=(an[1]-P[i].y)*.006;
   P[i].x+=P[i].vx*cool*1.2;P[i].y+=P[i].vy*cool*1.2;P[i].vx*=.6;P[i].vy*=.6;});
 }
 let x0=Math.min(...P.map(p=>p.x)),x1=Math.max(...P.map(p=>p.x)),y0=Math.min(...P.map(p=>p.y)),y1=Math.max(...P.map(p=>p.y));
 D.nodes.forEach((d,i)=>{d.ux=(P[i].x-x0)/(x1-x0||1);d.uy=(P[i].y-y0)/(y1-y0||1);});
})();

function place(W,H){
 const padL=50,padR=240,padT=40,padB=60,w=W-padL-padR,h=H-padT-padB;
 const pts=D.nodes.map(d=>{const x=padL+d.ux*w,bw=d.name.length*7.4+rad(d)*2+30;return{x,y:padT+d.uy*h,bw,bh:30,off:(x>W-padRight()?-1:1)*(bw/2-rad(d)-6)};});
 for(let it=0;it<250;it++){let moved=false;
  for(let i=0;i<n;i++)for(let j=i+1;j<n;j++){const a=pts[i],b=pts[j];const ox=(a.bw+b.bw)/2-Math.abs((a.x+a.off)-(b.x+b.off)),oy=(a.bh+b.bh)/2-Math.abs(a.y-b.y);
   if(ox>0&&oy>0){moved=true;if(oy<ox){const s=(a.y<=b.y?-1:1)*oy/2;a.y+=s;b.y-=s;}else{const s=((a.x+a.off)<=(b.x+b.off)?-1:1)*ox/2;a.x+=s;b.x-=s;}}}
  pts.forEach(p=>{p.x=Math.min(padL+w+40,Math.max(padL-20,p.x));p.y=Math.min(padT+h+20,Math.max(padT-10,p.y));});
  if(!moved)break;}
 return pts;
}
let cur=null,anim=0;
function area(){return[main.clientWidth-(sel?CARD_W:0),main.clientHeight];}
function relayout(animate){
 const[W,H]=area();const tgt=place(W,H);svg.setAttribute("viewBox",`0 0 ${main.clientWidth} ${main.clientHeight}`);
 if(!cur||!animate){D.nodes.forEach((d,i)=>{d.x=tgt[i].x;d.y=tgt[i].y;});draw();return;}
 const from=D.nodes.map(d=>[d.x,d.y]);const t0=performance.now();cancelAnimationFrame(anim);
 const step=t=>{const k=Math.min(1,(t-t0)/260),e=k<.5?2*k*k:1-Math.pow(-2*k+2,2)/2;
  D.nodes.forEach((d,i)=>{d.x=from[i][0]+(tgt[i].x-from[i][0])*e;d.y=from[i][1]+(tgt[i].y-from[i][1])*e;});draw();if(k<1)anim=requestAnimationFrame(step);};
 anim=requestAnimationFrame(step);
}

const bar=document.getElementById("bar");
D.types.forEach(t=>{const c=document.createElement("div");c.className="chip"+(enabled.has(t.key)?"":" off");
 const cnt=D.links.filter(l=>l.t===t.key).length;
 c.innerHTML=`<i style="border-color:${t.color};${t.dash?"border-top-style:dashed":""}"></i>${t.label} <small style="color:#5b6b77">${cnt}</small>`;
 c.onclick=()=>{enabled.has(t.key)?enabled.delete(t.key):enabled.add(t.key);c.classList.toggle("off");draw();};bar.appendChild(c);});
const lg=document.createElement("div");lg.className="legend";
lg.innerHTML=D.groups.map(g=>`<span><em style="background:${g.color}"></em>${g.label}</span>`).join("")+`<small>Bigger circle = higher score</small>`;bar.appendChild(lg);

const gl=el("g",{}),gn=el("g",{}),gt=el("g",{});
function pathFor(l,k,cnt){const A=D.nodes[l.a],B=D.nodes[l.b];const mx=(A.x+B.x)/2,my=(A.y+B.y)/2;
 const dx=B.x-A.x,dy=B.y-A.y,len=Math.hypot(dx,dy)||1;const off=(k-(cnt-1)/2)*26+(cnt===1?0:0);
 return `M${A.x},${A.y} Q${mx-dy/len*off},${my+dx/len*off} ${B.x},${B.y}`;}
function visible(l){if(sel&&sel.n!=null)return l.a===sel.n||l.b===sel.n;if(sel&&sel.p)return(l.a===sel.p[0]&&l.b===sel.p[1]);return enabled.has(l.t);}
function connectedSet(){const s=new Set();if(!sel)return null;if(sel.n!=null){s.add(sel.n);D.nodes[sel.n].links.forEach(l=>s.add(other(l,sel.n)));}else sel.p.forEach(i=>s.add(i));return s;}
function draw(){
 gl.innerHTML="";gn.innerHTML="";gt.innerHTML="";const cs=connectedSet();const[W]=area();
 const shown=D.links.filter(visible);const byPair={};shown.forEach(l=>(byPair[l.a+"-"+l.b]=byPair[l.a+"-"+l.b]||[]).push(l));
 Object.values(byPair).forEach(arr=>arr.forEach((l,k)=>{const t=T[l.t];const w=l.t==="coauthorship"?1.2+Math.min(l.s,40)/7:2.4;
  const op=sel?.9:Math.min(.7,.22+(l.t==="coauthorship"?Math.min(l.s,30)/45:.35));
  const d=pathFor(l,k,arr.length);
  const v=el("path",{d,fill:"none",stroke:t.color,"stroke-width":w,"stroke-opacity":op,"stroke-dasharray":t.dash,"stroke-linecap":"round"},gl);
  const h=el("path",{d,fill:"none",stroke:"transparent","stroke-width":12,style:"cursor:pointer"},gl);
  h.onmouseenter=e=>{v.setAttribute("stroke-width",w+2.5);showTip(e,pairTip(l.a,l.b));};h.onmousemove=moveTip;h.onmouseleave=()=>{v.setAttribute("stroke-width",w);hideTip();};
  h.onclick=e=>{e.stopPropagation();select({p:[l.a,l.b]});};}));
 D.nodes.forEach(d=>{const dim=cs&&!cs.has(d.i);const r=rad(d);const g=el("g",{style:"cursor:pointer",opacity:dim?.25:1},gn);
  const act=sel&&((sel.n===d.i)||(sel.p&&sel.p.includes(d.i)));
  if(act)el("circle",{cx:d.x,cy:d.y,r:r+7,fill:"none",stroke:gc(d),"stroke-width":3,"stroke-opacity":.45},g);
  el("circle",{cx:d.x,cy:d.y,r,fill:gc(d),stroke:"#fff","stroke-width":2},g);
  const left=d.x>W-padRight();
  const tx=el("text",{x:d.x+(left?-1:1)*(r+7),y:d.y+4.5,"text-anchor":left?"end":"start","font-size":14,fill:"#10222e","font-weight":act?700:500,opacity:dim?.4:1,stroke:"#fff","stroke-width":4,"paint-order":"stroke","stroke-linejoin":"round",style:"cursor:pointer"},gt);tx.textContent=d.name;
  const over=e=>showTip(e,nodeTip(d)),clk=e=>{e.stopPropagation();select({n:d.i});};
  g.onmouseenter=over;g.onmousemove=moveTip;g.onmouseleave=hideTip;g.onclick=clk;tx.onmouseenter=over;tx.onmousemove=moveTip;tx.onmouseleave=hideTip;tx.onclick=clk;});
}
function padRight(){return 260;}
const reasonsHTML=ls=>ls.map(l=>`<div>• ${T[l.t].label}: ${l.text}</div>`).join("");
function nodeTip(d){const c=new Set(d.links.map(l=>other(l,d.i))).size;return `<b>${d.name}</b><div>${D.groups[d.group].label} · ${d.hospital}</div><div>Connected to ${c} of the other ${n-1} KOLs</div><div style="color:#9fb3c2">Click for details</div>`;}
function pairTip(a,b){return `<b>${D.nodes[a].name} ↔ ${D.nodes[b].name}</b>${reasonsHTML(pairs[a+"-"+b])}<div style="color:#9fb3c2">Click for details</div>`;}
function showTip(e,h){tip.innerHTML=h;tip.style.display="block";moveTip(e);}
function moveTip(e){const w=tip.offsetWidth,h=tip.offsetHeight;let x=e.clientX+16,y=e.clientY+16;if(x+w>innerWidth-8)x=e.clientX-w-16;if(y+h>innerHeight-8)y=e.clientY-h-16;tip.style.left=x+"px";tip.style.top=y+"px";}
function hideTip(){tip.style.display="none";}
const link=(u)=>u?` <a href="${u}" target="_blank" rel="noopener">source ↗</a>`:"";
function select(s){const wasOpen=!!sel;sel=s;hideTip();document.getElementById("hint").style.opacity=0;openCard();if(wasOpen!==!!sel)relayout(true);else draw();}
function openCard(){
 if(!sel){card.classList.remove("open");return;}
 let h=`<div class="cardh"><button class="x" onclick="select(null)" aria-label="Close">×</button>`;
 if(sel.n!=null){const d=D.nodes[sel.n];const by={};d.links.forEach(l=>(by[l.t]=by[l.t]||[]).push(l));const cnt=new Set(d.links.map(l=>other(l,d.i))).size;
  h+=`<h2>${d.name}</h2><span class="tag" style="background:${gc(d)}">${D.groups[d.group].label}</span><div class="sub">${d.hospital}${d.city&&!d.hospital.toLowerCase().includes(d.city.toLowerCase())?", "+d.city:""}</div>
  <div class="stats"><div class="stat"><b>#${d.rank}</b><span>overall rank of ${D.total_scored}</span></div><div class="stat"><b>${d.score.toFixed(2)}</b><span>score</span></div></div></div>`;
  h+=`<div class="sec"><div class="sub" style="color:#10222e;font-size:14.5px">Connected to <b>${cnt}</b> of the other ${n-1} KOLs</div></div>`;
  D.types.forEach(t=>{const ls=(by[t.key]||[]).slice().sort((x,y)=>y.s-x.s);if(!ls.length)return;
   h+=`<div class="sec"><h3><i style="border-color:${t.color};${t.dash?"border-top-style:dashed":""}"></i>${t.label} <s>${ls.length}</s></h3>`;
   ls.forEach(l=>{const o=other(l,d.i);h+=`<div class="row"><a class="n" onclick="select({n:${o}})">${D.nodes[o].name}</a><p>${l.text}${link(l.url)}</p></div>`;});h+=`</div>`;});
 }else{const [a,b]=sel.p,A=D.nodes[a],B=D.nodes[b];
  h+=`<div class="pair"><a onclick="select({n:${a}})">${A.name}</a><span>↔</span><a onclick="select({n:${b}})">${B.name}</a></div><div class="sub" style="margin-top:6px">${A.hospital} · ${B.hospital}</div></div>
  <div class="sec"><div class="sub" style="color:#10222e;font-size:14.5px">Why they are connected</div></div>`;
  (pairs[a+"-"+b]||[]).forEach(l=>{const t=T[l.t];h+=`<div class="sec"><h3><i style="border-color:${t.color};${t.dash?"border-top-style:dashed":""}"></i>${t.label}</h3><div class="row"><p style="color:#10222e;font-size:14px;margin:0">${l.text}${link(l.url)}</p></div></div>`;});
 }
 card.innerHTML=h;card.scrollTop=0;card.classList.add("open");
}
svg.onclick=()=>select(null);
addEventListener("keydown",e=>{if(e.key==="Escape")select(null);});
let rz;addEventListener("resize",()=>{clearTimeout(rz);rz=setTimeout(()=>relayout(false),120);});
relayout(false);cur=true;setTimeout(()=>document.getElementById("hint").style.opacity=0,6000);
"""


if __name__ == "__main__":
    run()
