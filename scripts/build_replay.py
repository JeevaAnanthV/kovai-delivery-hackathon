"""Build docs/replay/index.html: a self-contained, offline replay of one mission.

Input : a trace written by the agent (KOVAI_TRACE=runs/latest.jsonl, one JSON line per tick) plus
        data/fleet.csv and data/orders.csv for drone classes and delivery points.
Output: one HTML file with the data embedded (positions quantised to 0.1 units, delta-encoded per drone,
        message text interned), so it opens from disk with no network.

Usage:  python scripts/build_replay.py [runs/latest.jsonl] [docs/replay/index.html]
"""
from __future__ import annotations

import csv
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_trace(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def build(trace_path: Path, out_path: Path) -> dict:
    ticks = load_trace(trace_path)
    fleet = list(csv.DictReader(open(ROOT / "data" / "fleet.csv")))
    orders = list(csv.DictReader(open(ROOT / "data" / "orders.csv")))
    names = [d["name"] for d in fleet]
    idx = {n: i for i, n in enumerate(names)}
    types = sorted({d["type"] for d in fleet}, key=lambda t: float(next(f["capacity"] for f in fleet if f["type"] == t)))
    drone_type = [types.index(d["type"]) for d in fleet]
    order_ids = [int(o["order_id"]) for o in orders]
    oidx = {oid: i for i, oid in enumerate(order_ids)}
    odest = [(float(o["x"]), float(o["y"])) for o in orders]

    # strings are interned to keep the file small
    strings: list[str] = []
    sidx: dict[str, int] = {}

    def s(v: str) -> int:
        v = v.replace("\\u2026", "…")
        if v not in sidx:
            sidx[v] = len(strings)
            strings.append(v)
        return sidx[v]

    frames = []
    prev: dict[int, tuple] = {}
    assigned_to: dict[int, int] = {}          # order index -> drone index
    one_way_drones: set[int] = set()
    open_orders_of: dict[int, set] = {}       # drone -> undelivered order indexes on board
    delivered_at = [-1] * len(orders)
    assigned_at = [-1] * len(orders)
    parked: set[int] = set()
    parked_at = [-1] * len(names)
    for rec in ticks:
        t = rec["t"]
        delta = []
        for name, (x, y, bat, st, load) in rec["d"].items():
            i = idx[name]
            # trace status letters: I(DLE), T (IN_TRANSIT), C (CHARGING or CRASHED; a crashed drone has 0 battery)
            code = {"I": 0, "T": 1}.get(st, 3 if bat <= 0 else 2)  # 0 idle, 1 transit, 2 charging, 3 crashed
            v = (round(x * 10), round(y * 10), round(bat), code, 1 if load > 0 else 0)
            if prev.get(i) != v:
                delta.append([i, *v])
                prev[i] = v
        events = []
        for e in rec.get("e", []):
            if e.get("type") == "assign":
                d = idx[e["drone"]]
                for oid in e["orders"]:
                    oi = oidx[oid]
                    assigned_to[oi] = d
                    assigned_at[oi] = t
                    open_orders_of.setdefault(d, set()).add(oi)
                if e.get("one_way"):
                    one_way_drones.add(d)
                events.append([0, d, [oidx[o] for o in e["orders"]], 1 if e.get("one_way") else 0])
        # deliveries: a DELIVER action at a drone's position drops its orders for that point (engine rule)
        for name, act in rec.get("a", {}).items():
            if act != "D":
                continue
            d = idx[name]
            x, y = rec["d"][name][0], rec["d"][name][1]
            for oi in list(open_orders_of.get(d, ())):
                if math.dist((x, y), odest[oi]) < 0.1 + 0.02:
                    delivered_at[oi] = t + 1
                    open_orders_of[d].discard(oi)
            if d in one_way_drones and not open_orders_of.get(d) and d not in parked:
                parked.add(d)
                parked_at[d] = t + 1
        msgs = []
        for m in rec.get("m", []):
            if "method" in m:
                msgs.append([s(m["from"]), s(m["to"]), s(m["method"]), s(m.get("params", ""))])
            elif "error" in m:
                msgs.append([s(m["from"]), s(m["to"]), -2, s(m["error"])])
            else:
                msgs.append([s(m["from"]), s(m["to"]), -1, s(m.get("result", ""))])
        st = rec["s"]
        frames.append({"t": t, "w": "CWS".index(rec["w"][0]), "dl": delta, "del": st["deliveries"],
                       "dist": st["distance_traveled"], "bat": st["battery_used"], "p": rec["p"], "h": rec["h"],
                       "pk": len(parked), "m": msgs})
    data = {
        "names": names, "types": types, "droneType": drone_type, "parkedAt": parked_at,
        "orders": [[odest[i][0], odest[i][1], float(o["mass"]), o["description"].split("]")[0].lstrip("["),
                    int(o["request_tick"]), assigned_at[i], delivered_at[i]] for i, o in enumerate(orders)],
        "orderIds": order_ids, "strings": strings, "frames": frames,
        "storm": [100, 150],
    }
    payload = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
    html = TEMPLATE.replace("__DATA__", payload.replace("</", "<\\/"))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html, encoding="utf-8")
    last = frames[-1]
    return {"ticks": len(frames), "delivered": last["del"], "bytes": len(html.encode()),
            "reconstructed_deliveries": sum(1 for x in delivered_at if x >= 0)}


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>KovaiDelivery mission replay</title>
<style>
:root{--paper:#F3F1EC;--card:#FBFAF7;--ink:#14202F;--soft:#5A6372;--faint:#8A929E;--line:#DCD7CC;
--spd:#2F6DB5;--std:#7A5BA6;--hvy:#D9822B;--ok:#2E7D5B;--storm:#3E4A5C;--wind:#AAB6C7;--clear:#E8E3D8}
*{box-sizing:border-box}html,body{margin:0;height:100%;background:var(--paper);color:var(--ink);
font:14px/1.45 ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,"Liberation Mono",monospace}
.app{display:grid;grid-template-columns:minmax(0,1fr) 400px;grid-template-rows:auto minmax(0,1fr) auto;height:100vh;gap:0}
header{grid-column:1/3;display:flex;align-items:baseline;gap:18px;padding:16px 24px 10px;border-bottom:1px solid var(--line)}
header h1{font-size:17px;margin:0;font-weight:650;letter-spacing:-.01em}
header .sub{color:var(--soft);font-size:13px}
.mapwrap{position:relative;padding:14px 10px 6px 24px;min-height:0}
canvas#map{width:100%;height:100%;display:block}
.legend{position:absolute;left:36px;top:24px;background:#FBFAF7E6;border:1px solid var(--line);border-radius:8px;padding:8px 12px;font-size:12px;color:var(--soft)}
.legend div{display:flex;align-items:center;gap:8px;margin:2px 0}
.sw{width:10px;height:10px;border-radius:50%;display:inline-block}
.ring{width:10px;height:10px;border-radius:50%;border:1.5px solid var(--faint);display:inline-block}
aside{border-left:1px solid var(--line);display:flex;flex-direction:column;min-height:0;background:var(--card)}
.now{padding:16px 20px 12px;border-bottom:1px solid var(--line)}
.tickrow{display:flex;align-items:center;justify-content:space-between}
.tick{font-size:30px;font-weight:650;letter-spacing:-.02em}
.tick small{font-size:13px;color:var(--soft);font-weight:400;margin-left:6px}
.chip{font-size:12px;padding:3px 10px;border-radius:999px;border:1px solid var(--line);color:var(--ink)}
.chip.STORMY{background:var(--storm);color:#F3F1EC;border-color:var(--storm)}
.chip.WINDY{background:var(--wind);border-color:var(--wind)}
.stats{display:grid;grid-template-columns:repeat(3,1fr);gap:10px 12px;margin-top:12px}
.stat .v{font-size:20px;font-weight:650;font-variant-numeric:tabular-nums}
.stat .k{font-size:11.5px;color:var(--soft)}
.stat.alert .v{color:#B23B2E}
.msgs{flex:1;min-height:0;display:flex;flex-direction:column}
.msgs h2{font-size:12px;font-weight:600;color:var(--soft);margin:0;padding:12px 20px 6px;letter-spacing:.04em;text-transform:uppercase}
.msglist{overflow:auto;padding:0 12px 16px 20px;font-size:12px}
.msg{padding:5px 0;border-bottom:1px dashed #E6E1D6}
.msg .route{color:var(--ink)}
.msg .route b{font-weight:600}
.msg .pv{color:var(--soft);word-break:break-all;margin-top:1px}
.msg.reply{padding-left:14px}.msg.reply .route{color:var(--soft)}
.msg.err .pv{color:#B23B2E}
.empty{color:var(--faint);padding:8px 0}
footer{grid-column:1/3;border-top:1px solid var(--line);padding:10px 24px 14px;display:grid;grid-template-columns:auto 1fr auto;gap:16px;align-items:center;background:var(--card)}
.ctrls{display:flex;gap:6px;align-items:center}
button{font:inherit;font-size:13px;border:1px solid var(--line);background:#fff;color:var(--ink);border-radius:7px;padding:5px 11px;cursor:pointer}
button:hover{border-color:var(--faint)}button.on{background:var(--ink);color:#F3F1EC;border-color:var(--ink)}
.tl{position:relative;height:34px}
canvas#band{position:absolute;left:0;right:0;top:0;width:100%;height:12px;border-radius:3px}
input[type=range]{position:absolute;left:0;right:0;top:12px;width:100%;margin:0;accent-color:var(--ink)}
.hint{color:var(--faint);font-size:12px}
#tip{position:fixed;pointer-events:none;background:var(--ink);color:#F3F1EC;font-size:12px;padding:6px 9px;border-radius:6px;display:none;white-space:nowrap}
</style></head><body>
<div class="app">
<header><h1>KovaiDelivery mission replay</h1><span class="sub">100 drones · 200 orders · 1,000 ticks · forced storm at ticks 100–150 · drones fly only in clear weather</span></header>
<div class="mapwrap"><canvas id="map"></canvas>
<div class="legend">
<div><span class="sw" style="background:var(--spd)"></span>Speedster (2 kg)</div>
<div><span class="sw" style="background:var(--std)"></span>Standard (5 kg)</div>
<div><span class="sw" style="background:var(--hvy)"></span>Heavy (10 kg)</div>
<div><span class="ring"></span>order waiting <span class="ring" style="border-color:var(--ink);margin-left:6px"></span>assigned</div>
<div><span class="sw" style="background:var(--ok);width:7px;height:7px"></span>delivered</div>
<div style="margin-top:4px">ring around a drone = battery left</div>
<div><span style="width:9px;height:9px;border:1.8px solid var(--hvy);display:inline-block"></span>parked after a one-way trip</div>
</div></div>
<aside>
<div class="now">
<div class="tickrow"><div class="tick" id="tick">0<small>/ 999</small></div><span class="chip" id="wx">CLEAR</span></div>
<div class="stats">
<div class="stat"><div class="v" id="sDel">0</div><div class="k">delivered</div></div>
<div class="stat"><div class="v" id="sPend">0</div><div class="k">waiting</div></div>
<div class="stat"><div class="v" id="sFly">0</div><div class="k">flying</div></div>
<div class="stat"><div class="v" id="sHold">0</div><div class="k">moves held by auditor</div></div>
<div class="stat"><div class="v" id="sPark">0</div><div class="k">parked after one-way</div></div>
<div class="stat" id="crashBox"><div class="v" id="sCrash">0</div><div class="k">crashed</div></div>
<div class="stat"><div class="v mono" id="sEff">–</div><div class="k">efficiency (dist ÷ battery)</div></div>
<div class="stat"><div class="v" id="sChg">0</div><div class="k">charging at hub</div></div>
<div class="stat"><div class="v" id="sMsg">0</div><div class="k">A2A messages this tick</div></div>
</div></div>
<div class="msgs"><h2>Agent-to-agent messages (JSON-RPC)</h2><div class="msglist" id="msgs"></div></div>
</aside>
<footer>
<div class="ctrls"><button id="play" class="on">Pause</button><button data-sp="1">1×</button><button data-sp="4" class="on">4×</button><button data-sp="16">16×</button></div>
<div class="tl"><canvas id="band"></canvas><input id="scrub" type="range" min="0" max="999" value="0"></div>
<div class="hint">space play/pause · ← → step · drag the timeline</div>
</footer></div>
<div id="tip"></div>
<script>
const D=__DATA__;
const N=D.names.length,F=D.frames.length,COLORS=['#2F6DB5','#7A5BA6','#D9822B'];
// rebuild full drone state per tick from deltas: x,y (x10), battery, code(0 idle,1 transit,2 charging,3 crashed), loaded
const X=new Int16Array(F*N),Y=new Int16Array(F*N),B=new Uint8Array(F*N),C=new Uint8Array(F*N),L=new Uint8Array(F*N);
{const cx=new Int16Array(N),cy=new Int16Array(N),cb=new Uint8Array(N).fill(100),cc=new Uint8Array(N),cl=new Uint8Array(N);
for(let f=0;f<F;f++){for(const d of D.frames[f].dl){const i=d[0];cx[i]=d[1];cy[i]=d[2];cb[i]=d[3];cc[i]=d[4];cl[i]=d[5];}
X.set(cx,f*N);Y.set(cy,f*N);B.set(cb,f*N);C.set(cc,f*N);L.set(cl,f*N);}}
const map=document.getElementById('map'),ctx=map.getContext('2d'),band=document.getElementById('band'),bctx=band.getContext('2d');
const scrub=document.getElementById('scrub');scrub.max=F-1;
let f=0,playing=true,speed=4,acc=0,last=performance.now(),EXT=30,geo={};
function size(){const r=window.devicePixelRatio||1;for(const c of [map,band]){const b=c.getBoundingClientRect();c.width=b.width*r;c.height=b.height*r;c.getContext('2d').setTransform(r,0,0,r,0,0);}
const b=map.getBoundingClientRect(),s=Math.min(b.width,b.height)-20;geo={s:s,ox:(b.width-s)/2,oy:(b.height-s)/2};drawBand();draw();}
function P(x,y){return [geo.ox+(x+EXT)/(2*EXT)*geo.s,geo.oy+(EXT-y)/(2*EXT)*geo.s];}
function drawBand(){const b=band.getBoundingClientRect(),w=b.width,cols={0:'#E8E3D8',1:'#AAB6C7',2:'#3E4A5C'};
bctx.clearRect(0,0,w,12);for(let i=0;i<F;i++){bctx.fillStyle=cols[D.frames[i].w];bctx.fillRect(i/F*w,0,w/F+0.6,12);}
bctx.strokeStyle='#B23B2E';bctx.lineWidth=1.5;const a=D.storm[0]/F*w,z=(D.storm[1]+1)/F*w;bctx.strokeRect(a,0.75,z-a,10.5);}
function draw(){const s=geo.s;ctx.clearRect(0,0,map.width,map.height);
const fr=D.frames[f],storm=fr.w===2,wind=fr.w===1;
ctx.fillStyle=storm?'#E4E2DE':'#FBFAF7';ctx.fillRect(geo.ox,geo.oy,s,s);
if(storm||wind){ctx.save();ctx.beginPath();ctx.rect(geo.ox,geo.oy,s,s);ctx.clip();ctx.strokeStyle=storm?'#C9CCD2':'#E2E5EA';ctx.lineWidth=1;
for(let k=-s;k<s;k+=14){ctx.beginPath();ctx.moveTo(geo.ox+k,geo.oy);ctx.lineTo(geo.ox+k+s*0.35,geo.oy+s);ctx.stroke();}ctx.restore();}
ctx.strokeStyle='#ECE8DF';ctx.lineWidth=1;for(let g=-EXT;g<=EXT;g+=5){let [a,b]=P(g,-EXT),[c,d]=P(g,EXT);ctx.beginPath();ctx.moveTo(a,b);ctx.lineTo(c,d);ctx.stroke();[a,b]=P(-EXT,g);[c,d]=P(EXT,g);ctx.beginPath();ctx.moveTo(a,b);ctx.lineTo(c,d);ctx.stroke();}
const [hx,hy]=P(0,0);ctx.strokeStyle='#D8D2C5';ctx.setLineDash([3,5]);for(const r of [10,20]){ctx.beginPath();ctx.arc(hx,hy,r/(2*EXT)*s,0,7);ctx.stroke();}ctx.setLineDash([]);
ctx.fillStyle='#A39C8E';ctx.font='11px ui-monospace,monospace';ctx.fillText('10',hx+10/(2*EXT)*s+3,hy-3);ctx.fillText('20',hx+20/(2*EXT)*s+3,hy-3);
ctx.strokeStyle='#C9C3B6';ctx.strokeRect(geo.ox+.5,geo.oy+.5,s-1,s-1);
const t=fr.t;for(const o of D.orders){if(o[4]>t)continue;const [x,y]=P(o[0],o[1]);
if(o[6]>=0&&o[6]<=t){ctx.fillStyle='#2E7D5B';ctx.beginPath();ctx.arc(x,y,2.6,0,7);ctx.fill();}
else{ctx.strokeStyle=(o[5]>=0&&o[5]<=t)?'#14202F':'#9AA1AB';ctx.lineWidth=1.3;ctx.beginPath();ctx.arc(x,y,4,0,7);ctx.stroke();}}
const base=f*N;
for(let i=0;i<N;i++){const k=base+i,[x,y]=P(X[k]/10,Y[k]/10),col=COLORS[D.droneType[i]],code=C[k];
if(code===3){ctx.strokeStyle='#B23B2E';ctx.lineWidth=2;ctx.beginPath();ctx.moveTo(x-5,y-5);ctx.lineTo(x+5,y+5);ctx.moveTo(x+5,y-5);ctx.lineTo(x-5,y+5);ctx.stroke();continue;}
const atHub=X[k]===0&&Y[k]===0;if(atHub)continue;
const pk=D.parkedAt[i]>=0&&D.parkedAt[i]<=D.frames[f].t;
if(pk){ctx.fillStyle='#FBFAF7';ctx.strokeStyle=col;ctx.lineWidth=1.8;ctx.beginPath();ctx.rect(x-4,y-4,8,8);ctx.fill();ctx.stroke();continue;}
ctx.fillStyle=col;ctx.beginPath();ctx.arc(x,y,4.2,0,7);ctx.fill();
ctx.strokeStyle=col;ctx.globalAlpha=.55;ctx.lineWidth=1.6;ctx.beginPath();ctx.arc(x,y,7.2,-Math.PI/2,-Math.PI/2+B[k]/100*Math.PI*2);ctx.stroke();ctx.globalAlpha=1;}
// hub with drones parked there
let hub=[0,0,0];for(let i=0;i<N;i++){const k=base+i;if(X[k]===0&&Y[k]===0&&C[k]!==3)hub[D.droneType[i]]++;}
ctx.fillStyle='#14202F';ctx.fillRect(hx-16,hy-9,32,18);ctx.fillStyle='#F3F1EC';ctx.font='600 10px ui-sans-serif,system-ui';ctx.textAlign='center';ctx.fillText('HUB',hx,hy+3.5);ctx.textAlign='left';
ctx.fillStyle='#14202F';ctx.font='12px ui-sans-serif,system-ui';ctx.textAlign='right';ctx.fillText('At the hub: '+hub[0]+' Speedster · '+hub[1]+' Standard · '+hub[2]+' Heavy',geo.ox+s-12,geo.oy+20);ctx.textAlign='left';
let air=0;for(let i=0;i<N;i++){const k=base+i;if(C[k]!==3&&!(X[k]===0&&Y[k]===0)&&!(D.parkedAt[i]>=0&&D.parkedAt[i]<=t))air++;}
if(storm||wind){ctx.fillStyle=storm?'#3E4A5C':'#5A6372';ctx.font='600 13px ui-sans-serif,system-ui';
ctx.fillText((storm?'STORM: ':'WINDY: ')+(air?air+' drone'+(air>1?'s':'')+' in the air hold position until it clears; holding uses no battery':'no drone in the air'),geo.ox+14,geo.oy+s-14);}
panel();}
const $=id=>document.getElementById(id);
function panel(){const fr=D.frames[f],base=f*N;let fly=0,chg=0,crash=0;
for(let i=0;i<N;i++){const c=C[base+i];if(c===3)crash++;else if(c===2)chg++;else if(!(X[base+i]===0&&Y[base+i]===0))fly++;}
$('tick').innerHTML=fr.t+'<small>/ '+(D.frames[F-1].t)+'</small>';const wn=['CLEAR','WINDY','STORMY'][fr.w];$('wx').textContent=wn;$('wx').className='chip '+wn;
$('sDel').textContent=fr.del;$('sPend').textContent=fr.p;$('sFly').textContent=Math.max(0,fly-fr.pk);$('sHold').textContent=fr.h;$('sPark').textContent=fr.pk;
$('sCrash').textContent=crash;$('crashBox').classList.toggle('alert',crash>0);$('sChg').textContent=chg;$('sMsg').textContent=fr.m.length;
$('sEff').textContent=fr.bat>0?(fr.dist/fr.bat).toFixed(3):'–';scrub.value=f;
const S=D.strings,box=$('msgs');if(!fr.m.length){box.innerHTML='<div class="empty">No messages this tick.</div>';return;}
let h='';const lim=60;fr.m.slice(0,lim).forEach(m=>{const req=m[2]>=0,err=m[2]===-2,esc=v=>v.replace(/&/g,'&amp;').replace(/</g,'&lt;');
h+='<div class="msg'+(req?'':' reply')+(err?' err':'')+'"><div class="route mono">'+(req?'':'↩ ')+esc(S[m[0]])+' → '+esc(S[m[1]])+(req?' · <b>'+esc(S[m[2]])+'</b>':(err?' · error':''))+'</div><div class="pv mono">'+esc(S[m[3]])+'</div></div>';});
if(fr.m.length>lim)h+='<div class="empty">+ '+(fr.m.length-lim)+' more</div>';box.innerHTML=h;}
function loop(now){const dt=now-last;last=now;if(playing){acc+=dt*speed/100;while(acc>=1){acc-=1;if(f<F-1)f++;else{playing=false;setPlay();}}draw();}requestAnimationFrame(loop);}
function setPlay(){$('play').textContent=playing?'Pause':'Play';$('play').classList.toggle('on',playing);}
$('play').onclick=()=>{if(!playing&&f>=F-1)f=0;playing=!playing;setPlay();};
document.querySelectorAll('[data-sp]').forEach(b=>b.onclick=()=>{speed=+b.dataset.sp;document.querySelectorAll('[data-sp]').forEach(x=>x.classList.toggle('on',x===b));});
scrub.oninput=()=>{f=+scrub.value;draw();};
addEventListener('keydown',e=>{if(e.key===' '){e.preventDefault();$('play').click();}else if(e.key==='ArrowRight'){f=Math.min(F-1,f+1);draw();}else if(e.key==='ArrowLeft'){f=Math.max(0,f-1);draw();}});
const tip=$('tip');map.addEventListener('mousemove',e=>{const r=map.getBoundingClientRect(),mx=e.clientX-r.left,my=e.clientY-r.top,base=f*N;let best=-1,bd=81;
for(let i=0;i<N;i++){const k=base+i;if(X[k]===0&&Y[k]===0)continue;const [x,y]=P(X[k]/10,Y[k]/10),d=(x-mx)**2+(y-my)**2;if(d<bd){bd=d;best=i;}}
if(best<0){tip.style.display='none';return;}const k=base+best;tip.style.display='block';tip.style.left=(e.clientX+14)+'px';tip.style.top=(e.clientY+10)+'px';
const pkd=D.parkedAt[best]>=0&&D.parkedAt[best]<=D.frames[f].t;tip.textContent=D.names[best]+' · '+D.types[D.droneType[best]]+' · battery '+B[k]+'% · '+(pkd?'parked at customer':(['idle','in transit','charging','crashed'][C[k]]))+(L[k]?' · loaded':'');});
map.addEventListener('mouseleave',()=>tip.style.display='none');
const q=new URLSearchParams(location.search);if(q.has('t')){f=Math.max(0,Math.min(F-1,+q.get('t')));playing=false;setPlay();}
addEventListener('resize',size);size();requestAnimationFrame(loop);
</script></body></html>"""


if __name__ == "__main__":
    trace = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "runs" / "latest.jsonl"
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "docs" / "replay" / "index.html"
    info = build(trace, out)
    print(f"wrote {out} ({info['bytes'] / 1e6:.2f} MB, {info['ticks']} ticks, {info['delivered']} delivered; "
          f"deliveries reconstructed from the trace: {info['reconstructed_deliveries']})")
