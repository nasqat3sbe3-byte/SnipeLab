(()=>{
'use strict';
const $=id=>document.getElementById(id);
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const num=v=>v==null?'—':Number(v).toLocaleString('en-US',{maximumFractionDigits:4});
const money=v=>v==null?'—':'$'+num(v);
const pct=v=>v==null?'—':(v>0?'+':'')+num(v)+'%';
const labels={detected:'تم الرصد',pullback:'تحت التصحيح',testing:'اختبار الدعم',ready:'الأجهز',failed:'كسر الدعم'};
let data=null,busy=false;const selectedFrames=new Map();
function chart(r){
 const tf=selectedFrames.get(r.symbol)||'15';
 const bars=(r.candles?.[tf]||[]).filter(b=>[b.o,b.h,b.l,b.c].every(Number.isFinite));
 const zones=(r.zones||[]).filter(z=>Number.isFinite(z.low)&&Number.isFinite(z.high));
 const controls='<div class="rh-timeframes" aria-label="الفريم">'+['5','15','60'].map(f=>'<button type="button" data-rh-tf="'+f+'" data-rh-symbol="'+esc(r.symbol)+'" aria-pressed="'+(tf===f)+'">'+(f==='60'?'1H':f+'M')+'</button>').join('')+'</div>';
 if(!bars.length)return controls+'<div class="rh-empty">شموع هذا الفريم غير متاحة أو لم تكتمل بعد.</div>';
 const vals=bars.flatMap(b=>[b.l,b.h]);
 zones.filter(z=>!z.broken).forEach(z=>vals.push(z.low,z.high));
 if(Number.isFinite(r.target))vals.push(r.target);
 if(Number.isFinite(r.stop))vals.push(r.stop);
 const min=Math.min(...vals),max=Math.max(...vals),pad=Math.max((max-min)*.08,max*.005),lo=min-pad,hi=max+pad;
 const y=n=>10+(hi-n)/(hi-lo)*110,step=250/bars.length,cw=Math.min(9,Math.max(1.5,step*.66)),x=i=>5+step*(i+.5);
 let svg='<svg class="rh-candle-chart" viewBox="0 0 320 142" role="img" aria-label="شموع حقيقية ومناطق الدعم">';
 for(let i=0;i<4;i++){const v=lo+(hi-lo)*i/3;svg+='<line class="rh-gridline" x1="5" x2="255" y1="'+y(v)+'" y2="'+y(v)+'"/><text class="rh-axis" x="260" y="'+(y(v)+3)+'">'+esc(money(v))+'</text>';}
 const active=r.active_zone;
 const display=zones.filter(z=>!z.broken&&z.low>=lo&&z.high<=hi).slice(0,6);
 if(active&&!display.some(z=>z.low===active.low&&z.high===active.high))display.push(active);
 for(const z of display){
  const main=active&&active.low===z.low&&active.high===z.high,cl=main?'rh-support-main':'rh-support-secondary';
  svg+='<rect class="'+cl+' rh-zone" x="5" y="'+(y(z.high)-1.5)+'" width="250" height="'+Math.max(3,y(z.low)-y(z.high)+3)+'"/><line class="'+cl+' rh-support-line" x1="5" x2="255" y1="'+y(z.price)+'" y2="'+y(z.price)+'"/><text class="'+cl+' rh-support-label" x="8" y="'+Math.max(9,y(z.high)-4)+'">'+(main?'S1 ':'S ') +esc(money(z.low))+'</text>';
 }
 bars.forEach((b,i)=>{const xx=x(i),cl=b.c>=b.o?'rh-candle-up':'rh-candle-down';svg+='<g class="'+cl+'" opacity="'+(b.coverage<.67?.65:1)+'"><title>'+esc(b.t+' · O '+money(b.o)+' H '+money(b.h)+' L '+money(b.l)+' C '+money(b.c))+'</title><line x1="'+xx+'" x2="'+xx+'" y1="'+y(b.h)+'" y2="'+y(b.l)+'"/><rect x="'+(xx-cw/2)+'" y="'+y(Math.max(b.o,b.c))+'" width="'+cw+'" height="'+Math.max(1,Math.abs(y(b.o)-y(b.c)))+'"/></g>';});
 for(const [v,cl,label] of [[r.target,'rh-target','T'],[r.stop,'rh-stop','SL']])if(Number.isFinite(v))svg+='<line class="'+cl+'" x1="5" x2="255" y1="'+y(v)+'" y2="'+y(v)+'"/><text class="'+cl+' rh-support-label" x="252" text-anchor="end" y="'+(y(v)-3)+'">'+label+' '+esc(money(v))+'</text>';
 svg+='<text class="rh-axis" x="5" y="137">'+esc(bars[0].t.slice(11,16))+'</text><text class="rh-axis" x="255" text-anchor="end" y="137">'+esc(bars.at(-1).t.slice(11,16))+' NY</text></svg>';
 const fmtZone=z=>money(z.low)+(z.high!==z.low?' – '+money(z.high):'');
 const list=zones.map(z=>'<div class="rh-zone-item '+(z.broken?'rh-zone-broken':'')+'"><b>'+esc(fmtZone(z))+'</b><span>'+esc((z.frames||[]).map(f=>f===60?'1H':f+'M').join(' · '))+'</span><small>'+esc(z.broken?'كسر مؤكد':z.launch?'شمعة الانطلاق · '+z.touches+' ارتداد مؤكد':z.touches+' ارتداد مؤكد')+'</small></div>').join('');
 return controls+svg+(list?'<div class="rh-zone-list">'+list+'</div>':'');
}
function render(){
 if(!data)return;
 const fresh=data.generated_at && Date.now()-Date.parse(data.generated_at)<120000;
 $('rhStatus').textContent=!fresh?'البيانات متأخرة أو قيد التجهيز':data.status==='closed'?'خارج ساعات الأفتر والبري':data.status==='ok'?'رصد الساعات الممتدة · تحديث تلقائي':'تعذر تحديث الرصد';
 $('rhCoverage').textContent=(data.coverage==='snapshot_candidates'?'مرشحو لقطة الأسهم الأمريكية + الأسهم المتابعة':'نطاق الأسهم المتابعة فقط؛ تغطية السوق الكامل غير مؤكدة')+' · المرشحون: '+num(data.candidate_count)+(data.generated_at?' · '+new Date(data.generated_at).toLocaleTimeString('ar-SA'):'');
 const rows=(data.rows||[]).map(r=>({...r,state:!fresh&&r.state==='ready'?'testing':r.state}));
 $('rhCounts').innerHTML=[['all','المرصودة'],['pullback','التصحيح'],['testing','اختبار الدعم'],['ready','الأجهز']].map(([k,l])=>'<button type="button" data-rh-filter="'+k+'"><b>'+rows.filter(r=>k==='all'||r.state===k).length+'</b><small>'+l+'</small></button>').join('');
 const filter=$('rhFilter').value,q=$('rhQuery').value.toUpperCase().trim();
 const selected=rows.filter(r=>(filter==='all'||r.state===filter)&&r.symbol.includes(q));
 $('rhRows').innerHTML=selected.length?selected.map(r=>{
 const metrics=[['ارتفاع الأفتر',pct(r.after_gain)],['من قمة الأفتر',pct(r.pre_change)],['الدعم',money(r.support)],['عن الدعم',pct(r.distance)],['الوقف النظري',money(r.stop)],['الهدف النظري',money(r.target)],['إلى الهدف',pct(r.target_pct)],['Available',num(r.available)],['Free Float',num(r.free_float)]];
 return '<article class="rh-row"><div class="rh-row-top"><strong>'+esc(r.symbol)+'</strong><span>'+esc(labels[r.state]||'—')+(r.recent?'':' · آخر بيانات مرصودة')+'</span><strong>'+money(r.price)+'</strong></div>'+chart(r)+'<div class="rh-metrics">'+metrics.map(([l,v])=>'<div><small>'+esc(l)+'</small><b>'+esc(v)+'</b></div>').join('')+'</div><small>جلسة الأفتر: '+esc(r.session)+' · آخر شمعة: '+esc(r.last_bar?.slice(11,16))+' NY</small></article>';
 }).join(''):'<div class="rh-empty">لا توجد فرص مؤكدة ضمن التغطية الحالية.</div>';
}
async function load(){
 if(busy||document.hidden||$('reboundPage').hidden)return;
 busy=true;
 try{const r=await fetch('/api/rebound-hunt',{cache:'no-store',signal:AbortSignal.timeout(8000)});if(!r.ok)throw Error();data=await r.json();render();}
 catch{ $('rhStatus').textContent='تعذر جلب البيانات؛ لا توجد إشارة مباشرة'; if(data){data={...data,generated_at:null};render();}}
 finally{busy=false;}
}
$('rhQuery').addEventListener('input',render);$('rhFilter').addEventListener('change',render);
$('rhCounts').addEventListener('click',e=>{const b=e.target.closest('[data-rh-filter]');if(b){$('rhFilter').value=b.dataset.rhFilter;render();}});
$('rhRows').addEventListener('click',e=>{const b=e.target.closest('[data-rh-tf]');if(b){selectedFrames.set(b.dataset.rhSymbol,b.dataset.rhTf);render();}});
new MutationObserver(load).observe($('reboundPage'),{attributes:true,attributeFilter:['hidden']});
setInterval(load,20000);document.addEventListener('visibilitychange',load);load();
})();
