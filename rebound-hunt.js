(()=>{
'use strict';
const $=id=>document.getElementById(id);
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const num=v=>v==null?'—':Number(v).toLocaleString('en-US',{maximumFractionDigits:4});
const money=v=>v==null?'—':'$'+num(v);
const pct=v=>v==null?'—':(v>0?'+':'')+num(v)+'%';
const labels={detected:'تم الرصد',pullback:'تحت التصحيح',approaching:'اقترب من الدعم',testing:'اختبار الدعم',rebound:'بداية الارتداد',ready:'الأجهز',moved:'ابتعد عن الدعم',stale:'بيانات غير آنية',failed:'كسر الدعم'};
let data=null,busy=false;const selectedFrames=new Map();
function chart(r){
 const tf=selectedFrames.get(r.symbol)||'15';
 const bars=(r.candles?.[tf]||[]).filter(b=>[b.o,b.h,b.l,b.c].every(Number.isFinite));
 const zones=(r.zones||[]).filter(z=>Number.isFinite(z.low)&&Number.isFinite(z.high)&&Number.isFinite(z.price));
 const controls='<div class="rh-timeframes" aria-label="الفريم">'+['5','15','60'].map(f=>'<button type="button" data-rh-tf="'+f+'" data-rh-symbol="'+esc(r.symbol)+'" aria-pressed="'+(tf===f)+'">'+(f==='60'?'1H':f+'M')+'</button>').join('')+'</div>';
 if(!bars.length)return controls+'<div class="rh-empty">شموع هذا الفريم غير متاحة أو لم تكتمل بعد.</div>';
 const active=r.active_zone&&Number.isFinite(r.active_zone.low)&&Number.isFinite(r.active_zone.high)&&Number.isFinite(r.active_zone.price)?r.active_zone:null;
 const secondary=active?zones.filter(z=>!z.broken&&z.high<active.low).sort((a,b)=>b.high-a.high)[0]:null;
 const display=[active,secondary].filter(Boolean);
 const resistance=(r.resistances||[])[0];
 const nearest=resistance&&Number.isFinite(resistance.low)&&Number.isFinite(resistance.high)?resistance:null;
 const fmtZone=z=>money(z.low)+(z.high!==z.low?' – '+money(z.high):'');
 const vals=bars.flatMap(b=>[b.l,b.h]);display.forEach(z=>vals.push(z.low,z.high));
 if(nearest)vals.push(nearest.low,nearest.high);
 else if(Number.isFinite(r.target))vals.push(r.target);
 if(Number.isFinite(r.stop))vals.push(r.stop);
 const min=Math.min(...vals),max=Math.max(...vals),pad=Math.max((max-min)*.07,max*.005),lo=Math.max(0,min-pad),hi=max+pad;
 const L=8,R=258,T=12,B=172,W=R-L;
 const y=n=>T+(hi-n)/(hi-lo)*(B-T),step=W/bars.length,cw=Math.min(10,Math.max(.7,step*.64)),x=i=>L+step*(i+.5);
 const launch=r.launch_candle;
 const launchTime=Date.parse(launch?.at);
 const launchIndex=Number.isFinite(launchTime)?bars.findIndex(b=>{const start=Date.parse(b.t);return start<=launchTime&&launchTime<start+Number(tf)*60000;}):-1;
 let svg='<svg viewBox="0 0 320 198" role="img" aria-label="شموع فعلية، شمعة الانطلاق والدعوم وأقرب مقاومة">';
 for(let i=0;i<5;i++){const v=lo+(hi-lo)*i/4,yy=y(v);svg+='<line class="rh-gridline" x1="'+L+'" x2="'+R+'" y1="'+yy+'" y2="'+yy+'"/><text class="rh-axis" x="264" y="'+(yy+3)+'">'+esc(money(v))+'</text>';}
 if(launchIndex>=0){
  const xx=x(launchIndex),ww=Math.max(4,Math.min(step,16));
  svg+='<rect class="rh-launch-band" x="'+Math.max(L,xx-ww/2)+'" y="'+T+'" width="'+Math.min(ww,R-Math.max(L,xx-ww/2))+'" height="'+(B-T)+'" rx="1"><title>'+esc(launch?.confirmed_rule?'شمعة الانطلاق 5M':'بداية الأفتر المرجعية')+'</title></rect>';
  svg+='<path class="rh-launch-marker" d="M '+(xx-3)+' 4 L '+(xx+3)+' 4 L '+xx+' 9 Z"/>';
 }
 for(const [z,kind] of [[secondary,'secondary'],[active,'main']])if(z){
  // The band represents actual high/low boundaries; a single-price zone is a line.
  if(z.high>z.low)svg+='<rect class="rh-band-'+kind+'" x="'+L+'" y="'+y(z.high)+'" width="'+W+'" height="'+Math.max(.3,y(z.low)-y(z.high))+'"/>';
  svg+='<line class="rh-level-'+kind+'" x1="'+L+'" x2="'+R+'" y1="'+y(z.price)+'" y2="'+y(z.price)+'"/>';
 }
 if(nearest){
  if(nearest.high>nearest.low)svg+='<rect class="rh-band-resistance" x="'+L+'" y="'+y(nearest.high)+'" width="'+W+'" height="'+Math.max(.3,y(nearest.low)-y(nearest.high))+'"/>';
  svg+='<line class="rh-level-resistance" x1="'+L+'" x2="'+R+'" y1="'+y(nearest.low)+'" y2="'+y(nearest.low)+'"/>';
 }
 for(const [v,kind] of [[nearest?null:r.target,'target'],[r.stop,'stop']])if(Number.isFinite(v))svg+='<line class="rh-level-'+kind+'" x1="'+L+'" x2="'+R+'" y1="'+y(v)+'" y2="'+y(v)+'"/>';
 bars.forEach((b,i)=>{const xx=x(i),cl=b.c>=b.o?'rh-candle-up':'rh-candle-down';svg+='<g class="'+cl+'" opacity="'+(b.coverage<.67?.65:1)+'"><title>'+esc(b.t+' · O '+money(b.o)+' H '+money(b.h)+' L '+money(b.l)+' C '+money(b.c))+'</title><line x1="'+xx+'" x2="'+xx+'" y1="'+y(b.h)+'" y2="'+y(b.l)+'" stroke-width=".8"/><rect x="'+(xx-cw/2)+'" y="'+y(Math.max(b.o,b.c))+'" width="'+cw+'" height="'+Math.max(.8,Math.abs(y(b.o)-y(b.c)))+'" stroke="none"/></g>';});
 const change=bars.findIndex((b,i)=>i>0&&b.t.slice(0,10)!==bars[i-1].t.slice(0,10));
 if(change>0){const xx=L+change*step;svg+='<line class="rh-gridline" x1="'+xx+'" x2="'+xx+'" y1="'+T+'" y2="'+B+'"/>';}
 svg+='<text class="rh-axis" x="'+L+'" y="190">'+esc(bars[0].t.slice(11,16))+'</text><text class="rh-axis" x="'+R+'" text-anchor="end" y="190">'+esc(bars.at(-1).t.slice(11,16))+' NY</text></svg>';
 const key=(kind,label,value)=>'<div class="rh-chart-key '+kind+'"><i></i><span>'+label+'</span><b>'+esc(value)+'</b></div>';
 const legend=(launchIndex>=0?key('launch',launch?.confirmed_rule?(tf==='5'?'شمعة الانطلاق':'فترة الانطلاق 5M'):'بداية الأفتر',launch.at.slice(11,16)+' NY'):'')+(active?key('main','الدعم',fmtZone(active)):'')+(secondary?key('secondary','التالي',fmtZone(secondary)):'')+(nearest?key('resistance','أقرب مقاومة',fmtZone(nearest)):'')+(Number.isFinite(r.target)?key('target','الهدف الأول',money(r.target)):'')+(Number.isFinite(r.stop)?key('stop','الوقف',money(r.stop)):'');
 const same=(a,b)=>a&&b&&a.low===b.low&&a.high===b.high;
 const zoneItem=z=>'<div class="rh-zone-item '+(z.broken?'rh-zone-broken':same(z,active)?'active':'')+'"><b>'+esc(fmtZone(z))+'</b><span>'+esc((z.frames||[]).map(f=>f===60?'1H':f+'M').join(' · '))+'</span><small>'+esc(z.broken?'كسر مؤكد':(z.launch?'شمعة الانطلاق · ':'')+z.touches+' ارتداد مؤكد')+'</small></div>';
 const shown=display.map(zoneItem).join('');
 const other=zones.filter(z=>!display.some(a=>same(z,a)));
 return controls+'<div class="rh-chart-wrap">'+svg+'</div>'+(legend?'<div class="rh-chart-legend">'+legend+'</div>':'')+(shown?'<div class="rh-zone-list">'+shown+'</div>':'')+(other.length?'<details class="rh-more-zones"><summary>بقية الدعوم ('+other.length+')</summary><div class="rh-zone-list">'+other.map(zoneItem).join('')+'</div></details>':'');
}
function launchPanel(r){
 const a=r.launch_candle;
 if(!a)return '<section class="rh-launch-panel"><h3>شمعة الانطلاق</h3><small>لم تكتمل بيانات الشمعة بعد.</small></section>';
 const fmtTime=()=>{const d=new Date(a.at);return Number.isFinite(d.getTime())?new Intl.DateTimeFormat('ar-SA',{timeZone:'Asia/Riyadh',hour:'2-digit',minute:'2-digit',hour12:false}).format(d)+' السعودية':'—';};
 const vals=[['الافتتاح',money(a.open)],['القمة',money(a.high)],['القاع',money(a.low)],['منتصف النطاق',money(a.midpoint)],['حركة جسم الشمعة',pct(a.body_pct)],['عن الإغلاق العادي',pct(a.from_regular_close_pct)],['السعر عن القاع',pct(r.launch_low_distance_pct)],['السعر عن المنتصف',pct(r.launch_midpoint_distance_pct)]];
 return '<section class="rh-launch-panel"><div class="rh-launch-head"><h3>'+esc(a.confirmed_rule?'شمعة الانطلاق':'بداية الأفتر المرجعية')+'</h3><button type="button" data-rh-tf="5" data-rh-symbol="'+esc(r.symbol)+'">5M · عرض الشمعة</button></div><small>'+esc(fmtTime()+' · '+a.at.slice(11,16)+' NY')+'</small>'+(a.confirmed_rule?'':'<p>لم يتحقق شرط شمعة الانطلاق المحددة؛ هذه أول شمعة مرصودة وليست انطلاقاً مؤكداً.</p>')+'<div class="rh-launch-grid">'+vals.map(([l,v])=>'<div><small>'+esc(l)+'</small><b>'+esc(v)+'</b></div>').join('')+'</div></section>';
}
function resistancePanel(r){
 const zones=r.resistances||[],targets=r.targets||[];
 const names={strong:'قوية',medium:'متوسطة',single:'رفض واحد'};
 const kinds={wick:'ذيل علوي',peak:'قمة',body:'رأس جسم'};
 const item=(z,t,i)=>'<div class="rh-resistance-row"><div><small>'+(t?'الهدف '+(i+1):'مقاومة قريبة')+'</small><b>'+esc(t?money(t.price):'—')+'</b><small>'+esc(t?pct(t.pct):'داخل المنطقة أو قريبة جداً')+'</small></div><div><small>المقاومة الفعلية</small><b>'+esc(money(z.low)+(z.high!==z.low?' – '+money(z.high):''))+'</b><small>'+esc((z.frames||[]).map(f=>f===1440?'1D':f===60?'1H':f+'M').join(' · ')+' · '+(names[z.strength]||'—')+' · '+z.touches+' رفض')+'</small><small>'+esc((z.kinds||[]).map(k=>kinds[k]||k).join(' / '))+'</small></div></div>';
 const blocked=zones.length&&(!targets.length||zones[0].low!==targets[0].resistance.low);
 const shown=targets.map((t,i)=>item(t.resistance,t,i));
 if(blocked)shown.unshift(item(zones[0],null,0),'<p>الأهداف الأعلى مشروطة باختراق المقاومة القريبة أولاً.</p>');
 return '<section class="rh-resistance-panel"><h3>المقاومات والأهداف</h3><small class="rh-daily-status">'+(r.daily_resistance_status==='available'?'اليومي + الفريمات المتاحة':'اليومي غير متاح · اعتماد على شموع الساعات الممتدة')+'</small>'+(shown.length?shown.join(''):'<p>لا توجد مقاومة مؤكدة فوق السعر؛ لا هدف مصطنع.</p>')+'</section>';
}
function renderPerformance(){
 if(!data||$('rhPerfBody').hidden)return;
 const days=Number($('rhPerfDays').value),phase=$('rhPerfPhase').value,base=$('rhPerfBase').value;
 const d=Object.fromEntries(new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',year:'numeric',month:'numeric',day:'numeric'}).formatToParts(new Date()).map(p=>[p.type,p.value]));
 const cutoff=new Date(Date.UTC(+d.year,+d.month-1,+d.day-days+1)).toISOString().slice(0,10);
 const all=(data.performance||[]).filter(r=>r.phase===phase&&r.date>=cutoff);
 const sample=all.filter(r=>r[base]),observed=sample.filter(r=>r[base].bars>0);
 const n=sample.length,active=sample.filter(r=>r.status==='tracking').length,missing=sample.filter(r=>!r[base].bars||r.status==='incomplete').length;
 const rise=b=>(b.high/b.price-1)*100;
 const avg=observed.length?observed.reduce((s,r)=>s+rise(r[base]),0)/observed.length:null;
 const rate=g=>{const count=sample.filter(r=>r[base].hits[String(g)]).length;return '<div class="rh-perf-rate"><div><span>+'+g+'%</span><b>'+count+' / '+n+' · '+(n?(count/n*100).toFixed(1)+'%':'—')+'</b></div><div class="rh-perf-track"><i style="width:'+(n?count/n*100:0)+'%"></i></div></div>';};
 $('rhPerfStats').innerHTML='<div class="rh-perf-kpis"><div><small>المرصودة</small><b>'+all.length+'</b></div><div><small>عينة القياس</small><b>'+n+'</b></div><div><small>متوسط أقصى صعود مرصود</small><b>'+esc(avg===null?'—':pct(avg))+'</b></div><div><small>قيد المتابعة / ناقصة*</small><b>'+active+' / '+missing+'</b></div></div>'+[10,20,30,50].map(rate).join('')+'<p class="rh-perf-note">نسب مرصودة من كامل عينة الأساس، لا أرباح تنفيذية. *قد تتداخل الحالات. من تشغيل السجل فقط؛ الشموع المكتملة بعد الرصد، وقد يتأخر المصدر أو توجد فجوات. وقت النسبة = نهاية شمعة 5M.</p>';
 const when=t=>t?new Date(t).toLocaleString('ar-SA',{timeZone:'Asia/Riyadh',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'}):'—';
 const open=new Set(Array.from($('rhPerfRows').querySelectorAll('details[open]')).map(x=>x.dataset.key));
 $('rhPerfRows').innerHTML=all.length?all.map(r=>{const b=r[base],key=r.date+':'+r.phase+':'+r.symbol;return '<details class="rh-perf-record" data-key="'+esc(key)+'"'+(open.has(key)?' open':'')+'><summary><b>'+esc(r.symbol)+'</b><span>'+esc(money(b?.price))+'</span><b>'+esc(b?.bars?pct(rise(b)):'—')+'</b></summary><p>أول رصد: '+esc(when(r.entry.at))+' · '+esc(labels[r.state]||r.state)+'<br>سعر الرصد: '+money(r.entry.price)+' · وقت بيانات السعر: '+esc(when(r.price_at))+'<br>الدعم: '+money(r.support)+' · الوقف: '+money(r.stop)+' · الهدف الأول: '+money(r.target)+'<br>Available: '+num(r.available)+' · Free Float: '+num(r.free_float)+'<br>اختبار الدعم: '+esc(when(r.support_test?.at))+' · تأكيد الارتداد: '+esc(when(r.rebound?.at))+'<br>أعلى / أقل سعر لاحق: '+(b?.bars?money(b.high)+' / '+money(b.low):'—')+'<br>'+[10,20,30,50].map(g=>'+'+g+'%: '+esc(when(b?.hits?.[g]))).join(' · ')+'<br>لمس الوقف: '+esc(when(r.stop_at))+' · استبعاد: '+esc(when(r.failed_at))+'<br>نسب قبل الوقف (أول ظهور): '+esc(Object.keys(r.before_stop||{}).join('%، ')||'—')+'<br>نفس شمعة الوقف (ترتيب مجهول): '+esc((r.ambiguous||[]).join('%، ')||'—')+'<br>آخر شمعة: '+esc(when(r.last_bar))+' · '+esc({closed:'انتهت نافذة القياس',tracking:'قيد المتابعة',incomplete:'تعذر إكمال الرصد'}[r.status]||r.status)+'</p></details>';}).join(''):'<p class="rh-perf-note">لا توجد تسجيلات لهذه الفترة بعد؛ لا يُعاد اختراع أسعار دخول قديمة.</p>';
}
let expandedSymbol=null;
function render(){
 if(!data)return;
 renderPerformance();
 const fresh=data.generated_at && Date.now()-Date.parse(data.generated_at)<120000;
 $('rhStatus').textContent=!fresh?'البيانات متأخرة أو قيد التجهيز':data.status==='closed'?'خارج ساعات الأفتر والبري':data.status==='ok'?'رصد الساعات الممتدة · تحديث تلقائي':'تعذر تحديث الرصد';
 $('rhCoverage').textContent=(data.coverage==='snapshot_candidates'?'مرشحو لقطة الأسهم الأمريكية + الأسهم المتابعة':'نطاق الأسهم المتابعة فقط؛ تغطية السوق الكامل غير مؤكدة')+' · المرشحون: '+num(data.candidate_count)+' · المستبعدة بكسر الدعوم: '+num(data.excluded_count)+(data.generated_at?' · '+new Date(data.generated_at).toLocaleTimeString('ar-SA'):'');
 const activeStates=['approaching','testing','rebound','ready'];
 const rows=(data.rows||[]).filter(r=>r.state!=='failed').map(r=>({...r,state:(!fresh||!r.recent)&&activeStates.includes(r.state)?'stale':r.state}));
 const alerts=fresh?(data.alerts||[]):[];
 $('rhAlertPanel').hidden=!alerts.length;
 $('rhAlerts').innerHTML=alerts.length?alerts.map(a=>'<button type="button" data-rh-alert="'+esc(a.symbol)+'"><b>'+esc(a.symbol)+'</b><span>'+esc(labels[a.state]||a.data?.label)+'</span><small>'+money(a.data?.support)+'</small></button>').join(''):'<small>لا توجد تنبيهات مبكرة حديثة.</small>';
 $('rhCounts').innerHTML=[['all','المرصودة'],['approaching','اقتربت'],['testing','اختبار الدعم'],['rebound','بداية الارتداد'],['ready','الأجهز'],['moved','ابتعدت']].map(([k,l])=>'<button type="button" data-rh-filter="'+k+'" aria-pressed="'+($('rhFilter').value===k)+'"><b>'+rows.filter(r=>k==='all'||r.state===k).length+'</b><small>'+l+'</small></button>').join('');
 const filter=$('rhFilter').value,q=$('rhQuery').value.toUpperCase().trim();
 const selected=rows.filter(r=>(filter==='all'||r.state===filter)&&r.symbol.includes(q));
 $('rhRows').innerHTML=selected.length?selected.map(r=>{
 const metrics=[['ارتفاع الأفتر',pct(r.after_gain)],['من قمة الأفتر',pct(r.pre_change)],['الدعم',money(r.support)],['عن الدعم',pct(r.distance)],['الوقف النظري',money(r.stop)],['الهدف الأول',money(r.target)],['إلى الهدف الأول',pct(r.target_pct)],['Available',num(r.available)],['Free Float',num(r.free_float)]];
 const opened=expandedSymbol===r.symbol;
 const brief=[['الأفتر',pct(r.after_gain)],['الدعم',money(r.support)],['عن الدعم',pct(r.distance)],['الهدف',money(r.target)]];
 return '<article class="rh-row rh-state-'+esc(r.state)+'"><button type="button" class="rh-summary" data-rh-expand="'+esc(r.symbol)+'" aria-expanded="'+opened+'"><div class="rh-row-top"><strong>'+esc(r.symbol)+'</strong><span>'+esc(labels[r.state]||'—')+(r.recent?'':' · بيانات متأخرة')+'</span><strong>'+money(r.price)+'</strong></div><div class="rh-summary-metrics">'+brief.map(([l,v])=>'<div><small>'+esc(l)+'</small><b>'+esc(v)+'</b></div>').join('')+'</div><div class="rh-detail-hint">'+(opened?'إخفاء التفاصيل ▲':'الشارت والتفاصيل ▼')+'</div></button>'+(opened?'<div class="rh-details">'+chart(r)+launchPanel(r)+resistancePanel(r)+'<div class="rh-metrics">'+metrics.map(([l,v])=>'<div><small>'+esc(l)+'</small><b>'+esc(v)+'</b></div>').join('')+'</div><small>جلسة الأفتر: '+esc(r.session)+' · آخر شمعة: '+esc(r.last_bar?.slice(11,16))+' NY</small></div>':'')+'</article>';
 }).join(''):'<div class="rh-empty">لا توجد فرص مؤكدة ضمن التغطية الحالية.</div>';
}
async function load(){
 if(busy||document.hidden||$('reboundPage').hidden)return;
 busy=true;
 try{const r=await fetch('/api/rebound-hunt',{cache:'no-store',signal:AbortSignal.timeout(8000)});if(!r.ok)throw Error();data=await r.json();render();}
 catch{ $('rhStatus').textContent='تعذر جلب البيانات؛ لا توجد إشارة مباشرة'; if(data){data={...data,generated_at:null};render();}}
 finally{busy=false;}
}
$('rhAlerts').addEventListener('click',e=>{const b=e.target.closest('[data-rh-alert]');if(b){expandedSymbol=b.dataset.rhAlert;$('rhQuery').value=b.dataset.rhAlert;$('rhFilter').value='all';render();$('rhRows').scrollIntoView({block:'start',behavior:'smooth'});}});
$('rhPerfToggle').addEventListener('click',()=>{const body=$('rhPerfBody');body.hidden=!body.hidden;$('rhPerfToggle').setAttribute('aria-expanded',String(!body.hidden));renderPerformance();});
for(const id of ['rhPerfDays','rhPerfPhase','rhPerfBase'])$(id).addEventListener('change',renderPerformance);
$('rhQuery').addEventListener('input',render);$('rhFilter').addEventListener('change',render);
$('rhCounts').addEventListener('click',e=>{const b=e.target.closest('[data-rh-filter]');if(b){$('rhFilter').value=b.dataset.rhFilter;render();}});
$('rhRows').addEventListener('click',e=>{const toggle=e.target.closest('[data-rh-expand]');if(toggle){expandedSymbol=expandedSymbol===toggle.dataset.rhExpand?null:toggle.dataset.rhExpand;render();return;}const b=e.target.closest('[data-rh-tf]');if(b){selectedFrames.set(b.dataset.rhSymbol,b.dataset.rhTf);render();}});
new MutationObserver(load).observe($('reboundPage'),{attributes:true,attributeFilter:['hidden']});
setInterval(load,20000);document.addEventListener('visibilitychange',load);load();
})();
