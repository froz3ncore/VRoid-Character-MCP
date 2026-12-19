"""Render an offline comparison from existing numeric hair diagnostics."""
import json
from pathlib import Path


def render(folder):
    folder = Path(folder)
    data = json.loads((folder/'report.json').read_text(encoding='utf8'))
    for n, row in enumerate(data['models']):
        row['slices'] = json.loads((folder/str(n)/'sections.json').read_text(encoding='utf8'))
        row.pop('openings')
        row.pop('new_openings', None)
        row.pop('inter_part_crossings')
    payload = json.dumps(data, ensure_ascii=True, separators=(',', ':'), allow_nan=False).replace('<', r'\u003c')
    (folder/'index.html').write_text(HTML.replace('__DATA__', payload), encoding='utf8')


HTML = """<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>后发几何诊断 · VRM 1.0</title>
<style>
*{box-sizing:border-box}body{max-width:1320px;margin:auto;padding:28px 3vw 60px;background:#0d1521;color:#e9eef7;font:15px/1.6 system-ui,"Microsoft YaHei",sans-serif}
small,footer,p{color:#b5c4da}small{letter-spacing:2px}h1{margin:4px 0}h3{margin:0;font-size:16px;overflow-wrap:anywhere}
section{display:grid;gap:14px;grid-template-columns:repeat(auto-fit,minmax(min(274px,100%),1fr))}
article{padding:16px;background:#172437;border:1px solid #304058;border-radius:14px;min-width:0}
nav,label{display:flex;flex-wrap:wrap;gap:8px;align-items:center}nav{margin:18px 0 0}
button,select{font:inherit;padding:6px 12px;border:1px solid #3a4a62;background:#18263a;color:inherit;border-radius:7px;cursor:pointer}
button[aria-pressed=true]{color:#06231f;background:#59d8c9}
input{flex:1;min-width:120px;accent-color:#59d8c9}label{margin:10px 0 18px}
b{font-size:24px;color:#61e3cf}strong{color:#ffcb70}
figure{position:relative;margin:12px 0}img,canvas{display:block;width:100%;background:#131c2c;border-radius:6px}
img{image-rendering:pixelated}canvas{margin:6px 0}i{position:absolute;left:0;right:0;border-top:1px dashed white;pointer-events:none}
span{color:#bfcee2}footer{margin-top:20px}a{color:#67ddce}details{margin-top:10px}
</style>
<small>VRM 1.0　 /　 静态网格　 /　 背面正交投影</small><h1>后发几何诊断</h1>
<div id="summary"></div>
<nav id="modes"></nav><p id="legend"></p>
<label>横截面高度 <input type="range" min="0" max="24" value="8" id="level"><output id="height"></output>
<select id="filter" aria-label="高亮横截面发片"><option value="-1">高亮变化发片</option></select></label>
<section id="cards"></section>
<footer>白色虚线对应下方水平截面。截面横向以头骨为中心，显示左右各 200 mm，下方靠近后脑，灰线表示皮肤、服装等其余表面。选择发片可在截面上单独高亮。
<br>夹缝面积只统计指定范围内、同一行两侧均有可见发片的非头发像素。后脑覆盖按眼骨以上、头骨后方的皮肤投影抽样。所有三角面按双面不透明处理，未模拟纹理镂空、描边、物理或动作。交线包括隐藏层，长度不能直接作为穿模严重程度评分。
<br><a href="report.json">完整数值与逐行开口记录</a></footer>
<script>
const data=__DATA__, el=id=>document.getElementById(id), models=data.models, f=data.focus_mm;
el('summary').textContent='采样 '+data.pitch_mm+' mm　·　相对头骨高度 '+f[0]+' 至 '+f[1]+' mm　·　左右各 '+f[2]+' mm';
const modes=[
 ['gaps','后发覆盖','青绿色标出各版本中发生变化的发片所在位置，橙色为发间开口，粉色表示后脑未覆盖的皮肤。'],
 ['detail','中段放大','检查区域四周各多显示 10 mm。橙色开口可与下方截面对应。'],
 ['layers','逐片分色','每个颜色对应一个导出图元。只显示该投影方向最靠近观察者的发片。'],
 ['depth','投影层数','蓝色 1 层，绿色 2 层，黄色 3 层，红色 4 层及以上。同一图元只计一次。'],
 ['crossings','空间交线','红线涉及变化发片，灰线为其他发片间交线。未计共面、相切与同图元内部。']];
let mode=0;
function tag(parent,name,text){const n=document.createElement(name);n.textContent=text;parent.append(n);return n}
const buttons=modes.map(([id,title],i)=>{const b=tag(el('modes'),'button',title);b.onclick=()=>{mode=i;update()};return b});
models[0].parts.forEach((p,i)=>{if(p.hair)tag(el('filter'),'option',p.name+' / '+p.primitive).value=i});
const cards=models.map((m,i)=>{
 const a=tag(el('cards'),'article','');tag(a,'h3',m.file);
 tag(a,'b',m.gap_mm2+' mm² ');tag(a,'span','夹缝 · 最宽 '+m.max_gap_mm+' mm');
 const wrap=tag(a,'figure',''),img=tag(wrap,'img',''),line=tag(wrap,'i','');
 const cv=tag(a,'canvas','');cv.width=860;cv.height=540;
 const label=k=>Number(k)<0?'背景':m.parts[k].name+' / '+m.parts[k].primitive;
 const areas=(o,material)=>Object.entries(o||{}).map(([k,v])=>((material&&k!='-1')?m.parts[k].material:label(k))+' ('+v+' mm²)').join('、')||'无';
 tag(a,'div','后脑未覆盖面积 '+(m.scalp_projection_mm2?m.scalp_uncovered_mm2+' mm²':'无可用样本'));
 tag(a,'div',m.hair_primitives+' 个发片图元 · 交线合计 '+(m.crossing_length_mm/1000).toFixed(2)+' m');
 if(m.hair_primitives<2)tag(a,'strong','仅一个头发图元，无法检查层间交线。');
 if(data.marked.length)tag(a,'div','涉及变化发片的交线 '+(m.marked_crossing_mm/1000).toFixed(2)+' m');
 if(i)tag(a,'strong',m.new_gap_mm2?'原本覆盖新增开口的发片　'+areas(m.previous_cover_mm2,false):'检查区内未见新增开口');
 const detail=tag(a,'details','');tag(detail,'summary','开口后方与变化发片');
 tag(detail,'p',areas(m.backing_mm2,true)).style.overflowWrap='anywhere';
 tag(detail,'p','变化图元　'+(m.changed_parts.map(label).join('、')||'无'));
 return {cv,line,img}
});
function update(){
 const level=+el('level').value,filter=+el('filter').value;
 const y=models[0].slices[level].y_mm;
 el('height').textContent=y+' mm';el('legend').textContent=modes[mode][2];
 buttons.forEach((b,i)=>b.setAttribute('aria-pressed',i===mode));
 cards.forEach(({cv,line,img},i)=>{
  const m=models[i],slice=m.slices[level],ctx=cv.getContext('2d');
  const url=i+'/'+modes[mode][0]+'.png';
  if(img.getAttribute('src')!==url)img.src=url;
  img.alt=m.file+' '+modes[mode][1];
  const frac=mode===1?(f[1]+10-y)/(f[1]-f[0]+20):(data.grid_mm[1]+data.pitch_mm/2-y)/(img.naturalHeight*data.pitch_mm);
  line.style.top=(100*frac)+'%';line.hidden=!(frac>=0&&frac<=1);
  ctx.clearRect(0,0,860,540);
  ctx.strokeStyle='#344156';ctx.lineWidth=1;
  for(let j=30;j<=830;j+=100){ctx.beginPath();ctx.moveTo(j,0);ctx.lineTo(j,540);ctx.stroke()}
  const focus=k=>filter<0?data.marked.includes(k):filter===k;
  const depths=slice.lines.filter(r=>m.parts[r[0]].hair).flatMap(r=>[r[2],r[4]]);
  const center=depths.length?(Math.min(...depths)+Math.max(...depths))/2:0;
  for(const pass of [false,true])for(const [k,x,z,X,Z] of slice.lines){
    if(focus(k)!==pass)continue;
    ctx.strokeStyle=pass?'#ffbc60':m.parts[k].hair?'rgb('+data.colors[k]+')':'#607187';
    ctx.lineWidth=pass?5:2;ctx.beginPath();ctx.moveTo(430-2*x,270-2*(z-center));ctx.lineTo(430-2*X,270-2*(Z-center));ctx.stroke()
  }
 })
}
cards.forEach(c=>c.img.onload=update);el('level').oninput=update;el('filter').onchange=update;update()
</script></html>"""
