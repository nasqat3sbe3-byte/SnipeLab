(()=>{
'use strict';
const $=id=>document.getElementById(id);
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const num=v=>v==null?'—':Number(v).toLocaleString('en-US',{maximumFractionDigits:4});
const money=v=>v==null?'—':'$'+num(v);
const pct=v=>v==null?'—':(v>0?'+':'')+num(v)+'%';
const labels={detected:'تم الرصد',pullback:'تحت التصحيح',testing:'اختبار الدعم',ready:'الأجهز',failed:'كسر الدعم'};
let data=null,busy=false;
function spark(path,support){
 if(!Array.isArray(path)||path.length<2)return '';
 const v=path.filter(Number.isFinite);if(v.length<2)return '';
 const values=Number.isFinite(support)?[...v,support]:v;
 const lo=Math.min(...values),hi=Math.max(...values),span=hi-lo||1;
 const y=n=>55-(n-lo)/span*47;
 const p=v.map((n,i)=>(i*300/(v.length-1)).toFixed(1)+','+y(n).toFixed(1)).join(' ');
 return '<svg class="rh-spark" viewBox="0 0 300 60" role="img" aria-label="مسار الأفتر والبري">'+(Number.isFinite(support)?'<line x1="0" x2="300" y1="'+y(support)+'" y2="'+y(support)+'" stroke="#b09053" stroke-dasharray="4 3"/>':'')+'<polyline points="'+p+'" fill="none" stroke="#27896a" stroke-width="2" stroke-linejoin="round"/></svg>';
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
 return '<article class="rh-row"><div class="rh-row-top"><strong>'+esc(r.symbol)+'</strong><span>'+esc(labels[r.state]||'—')+(r.recent?'':' · آخر بيانات مرصودة')+'</span><strong>'+money(r.price)+'</strong></div>'+spark(r.path,r.support)+'<div class="rh-metrics">'+metrics.map(([l,v])=>'<div><small>'+esc(l)+'</small><b>'+esc(v)+'</b></div>').join('')+'</div><small>جلسة الأفتر: '+esc(r.session)+' · آخر شمعة: '+esc(r.last_bar?.slice(11,16))+' NY</small></article>';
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
new MutationObserver(load).observe($('reboundPage'),{attributes:true,attributeFilter:['hidden']});
setInterval(load,20000);document.addEventListener('visibilitychange',load);load();
})();
