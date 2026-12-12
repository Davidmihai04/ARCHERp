const $ = id => document.getElementById(id);
const form = $('post'), request = $('request'), fields = form.elements;
const format = n => n.toLocaleString('ro-RO',{maximumFractionDigits:2});
const money = cents => cents == null ? '—' : format(cents/100)+' lei';
const stamp = t => new Date(t*1000).toLocaleString('ro-RO');
let role, records=[], busy=false;
function node(parent, tag, text, cls=''){
  const el=document.createElement(tag);
  el.textContent=text;
  el.className=cls;
  parent.append(el);
  return el;
}
function button(parent,label,handler){
  const btn=node(parent,'button',label);
  btn.type='button';
  btn.onclick=handler;
}
function metric(parent,label,value){
  const box=node(parent,'div','','kpi');
  node(box,'small',label);
  node(box,'strong',value);
}
async function run(fn){
  if(busy) return;
  busy=true;
  $('message').className='';
  $('message').textContent='Se actualizează…';
  try { $('message').textContent=await fn() || ''; }
  catch(e){ $('message').className='error'; $('message').textContent=e.message; }
  finally {busy=false;}
}
async function api(path,body){
  const res=await fetch('/api/'+path,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{cache:'no-store'});
  if(res.status===401) location.replace('index.html#login');
  const data=await res.json();
  if(!res.ok) throw Error(data.error || 'Cerere nereușită.');
  return data;
}
function draw(data){
  role=data.role;
  records=data.records;
  const brand=role==='business';
  $('intro').textContent=role==='admin'?'Previzualizare administrator. Rezultatele altor conturi sunt private.':brand?'Compară campaniile cu influenceri. Rezultatele sunt private pentru contul firmei.':'Urmărește colaborările cu branduri. Rezultatele sunt private pentru contul tău.';
  $('entry').hidden=$('csvbox').hidden=role==='admin';
  $('party').textContent=brand?'Influencer':'Brand';
  $('income').textContent=brand?'Venit atribuit (lei)':'Onorariu (lei)';
  const previous=$('filter').value;
  $('filter').replaceChildren(new Option('Toți partenerii',''));
  const names=[...new Set(records.map(r=>r.partner))].sort();
  names.forEach(name=>$('filter').add(new Option(name,name)));
  if(names.includes(previous)) $('filter').value=previous;
  render();
}
function render(){
  const rows=records.filter(r=>(!$('filter').value||r.partner===$('filter').value)&&(!$('network').value||r.platform===$('network').value)&&r.day>=$('from').value&&(!$('to').value||r.day<=$('to').value));
  const stats=$('stats'),chart=$('chart'),posts=$('posts');
  [stats,chart,posts].forEach(el=>el.replaceChildren());
  const total=k=>rows.reduce((s,r)=>s+r[k],0);
  const views=total('views'), reactions=total('likes')+total('comments');
  const complete=k=>rows.length && rows.every(r=>r[k]!==null);
  metric(stats,'Postări',rows.length);
  metric(stats,'Vizualizări',format(views));
  metric(stats,'Interacțiuni',format(reactions));
  metric(stats,'Rată de interacțiune',views?format(100*reactions/views)+'%':'—');
  metric(stats,role==='business'?'Venit atribuit':'Onorarii',complete('income')?money(total('income')):'—');
  metric(stats,'Costuri',complete('cost')?money(total('cost')):'—');
  metric(stats,'ROI',complete('income')&&complete('cost')&&total('cost')?format(100*(total('income')-total('cost'))/total('cost'))+'%':'—');
  const groups=new Map();
  rows.forEach(r=>groups.set(r.partner,(groups.get(r.partner)||0)+r.views));
  if(!rows.length) node(chart,'p',records.length?'Nu există rezultate pentru filtrele alese.':'Nu ai date încă. Adaugă o postare sau importă un CSV.');
  const max=Math.max(1,...groups.values());
  for(const [name,n] of [...groups].sort((a,b)=>b[1]-a[1])){
    node(chart,'b',name+' · '+format(n));
    node(node(chart,'div','','bar'),'div','').style.width=(n/max*100)+'%';
  }
  for(const r of rows){
    const card=node(posts,'article','');
    node(card,'small',r.platform+' · '+r.day+' · '+({sync:'API',csv:'CSV',manual:'Manual'})[r.source]+' · Actualizat '+stamp(r.updated));
    node(card,'h2',r.campaign+' · '+r.partner);
    node(card,'p',format(r.views)+' vizualizări · '+format(r.likes)+' aprecieri · '+format(r.comments)+' comentarii');
    node(card,'p','Venituri '+money(r.income)+' · Costuri '+money(r.cost));
    const actions=node(card,'div','','row');
    button(actions,'Editează',()=>edit(r,'manual'));
    button(actions,'Sincronizează',()=>edit(r,'sync'));
    button(actions,'Șterge',()=>{if(confirm('Ștergi rezultatele acestei postări?'))run(async()=>draw(await api('analytics',{action:'delete',id:r.id})));});
  }
}
for(const id of ['filter','network','from','to']) $(id).onchange=render;
function mode(){
  const sync=fields.action.value==='sync';
  $('access').hidden=!sync;
  $('manual').hidden=sync;
  $('manual').querySelectorAll('input').forEach(el=>el.disabled=sync);
  fields.token.value='';
  $('hint').textContent=({
    YouTube:'Link sau ID video și cheia YouTube Data API v3. Lasă cheia necompletată dacă este configurată pe server.',
    TikTok:'Link complet sau ID numeric și tokenul titularului cu permisiunea video.list.',
    Instagram:'ID numeric media din Instagram API și tokenul contului profesional cu acces la Insights.'
  })[fields.platform.value];
  $('post').querySelector('.primary').textContent=sync?'Preia și salvează':'Salvează';
}
fields.platform.onchange=fields.action.onchange=mode;
form.onreset=()=>queueMicrotask(mode);
mode();
function edit(row,action){
  for(const k of Object.keys(row)){
    if(!fields.namedItem(k)) continue;
    fields.namedItem(k).value=['income','cost'].includes(k)?(row[k]==null?'':row[k]/100):row[k];
  }
  fields.action.value=action;
  mode();
  $('entry').open=true;
  $('entry').scrollIntoView();
}
form.onsubmit=e=>{
  e.preventDefault();
  const {token,action,...record}=Object.fromEntries(new FormData(form));
  fields.token.value='';
  run(async()=>{
    draw(await api('analytics',{action,records:[record],token:action==='sync'?token:''}));
    form.reset();
    $('entry').open=false;
    return 'Postare salvată.';
  });
};
const headers='partner;campaign;day;platform;media;views;likes;comments;income;cost';
$('template').onclick=()=>{
  const link=document.createElement('a');
  link.href='data:text/csv;charset=utf-8,'+encodeURIComponent(headers+'\r\n');
  link.download='model-colaborari.csv';
  link.click();
};
$('import').onclick=()=>run(async()=>{
  const file=$('csv').files[0];
  if(!file||file.size>1000000) throw Error('Alege un CSV de maximum 1 MB.');
  const [head,...lines]=(await file.text()).trim().split(/\r?\n/);
  if(head!==headers) throw Error('Folosește antetul din modelul CSV.');
  const keys=headers.split(';');
  const batch=lines.map((line,i)=>{
    const parts=line.split(';');
    if(parts.length!==keys.length) throw Error('Coloane incorecte la rândul '+(i+2));
    return Object.fromEntries(keys.map((k,j)=>[k,parts[j].trim()]));
  });
  if(!confirm('Importă '+batch.length+' rânduri? ID-urile existente vor fi actualizate.'))return;
  draw(await api('analytics',{action:'csv',records:batch}));
  $('csvbox').open=false;
  return 'Import finalizat.';
});

function ledger(data){
  const brand=role==='business';
  $('locked').textContent=!data.verified?'Pentru a trimite sau confirma cereri ai nevoie de un profil verificat.':!data.partners.length?'Momentan nu există parteneri publici verificați.':'';
  request.hidden=!data.verified||!data.partners.length;
  request.elements.partner.replaceChildren(new Option('Alege partenerul',''));
  for(const p of data.partners) request.elements.partner.add(new Option(p.name,p.id));
  $('requestTitle').textContent=brand?'Declară o plată efectuată':'Trimite un livrabil';
  $('amount').hidden=request.elements.amount.disabled=!brand;
  $('ref').textContent=brand?'Referință tranzacție':'Link public la postare';
  request.elements.reference.type=brand?'text':'url';
  const list=$('history'), balance=$('balance');
  list.replaceChildren();
  balance.replaceChildren();
  metric(balance,'De verificat',data.items.filter(r=>r.incoming&&r.state==='pending').length);
  metric(balance,'Contestate',data.items.filter(r=>r.state==='disputed').length);
  metric(balance,'Plăți confirmate intern',money(data.items.reduce((s,r)=>s+(r.state==='confirmed'&&r.kind==='payment'?r.amount:0),0)));
  if(!data.items.length) node(list,'p','Nu există cereri trimise sau primite.');
  for(const r of data.items){
    const card=node(list,'article','');
    const title=r.kind==='payment'?'Plată de '+money(r.amount):'Livrabil';
    node(card,'small','#'+r.id+' · '+stamp(r.created)+' · '+r.sender_name+' → '+r.recipient_name);
    node(card,'h2',title+' · '+r.campaign);
    node(card,'p',r.reference);
    const status={pending:'În așteptare',confirmed:'Confirmat de destinatar',disputed:'Contestat de destinatar'};
    node(card,'div',status[r.state]+(r.decided?' · '+stamp(r.decided):''),'state '+r.state);
    if(r.reason) node(card,'p',r.reason);
    if(data.verified&&r.incoming&&r.state==='pending'){
      const actions=node(card,'div','','row');
      const question=r.kind==='payment'?'Ai verificat în contul bancar primirea sumei de '+money(r.amount)+' de la '+r.sender_name+'?':'Ai verificat postarea și îndeplinirea cerințelor campaniei?';
      button(actions,r.kind==='payment'?'Confirm încasarea':'Confirm livrabilul',()=>{
        if(confirm(question+' Decizia va fi definitivă.')) decide(r.id,'confirmed','');
      });
      button(actions,'Contestă',()=>{
        const reason=prompt('Motivul contestației va fi vizibil partenerului. Decizia este definitivă.');
        if(reason?.trim()) decide(r.id,'disputed',reason.trim());
      });
    }
  }
}
function decide(id,action,reason){
  run(async()=>ledger(await api('confirmations',{action,id,reason})));
}
request.onsubmit=e=>{
  e.preventDefault();
  const values=Object.fromEntries(new FormData(request));
  if(!confirm('Trimiți cererea către '+request.elements.partner.selectedOptions[0].text+' pentru '+values.campaign+'? Datele nu vor mai putea fi modificate.'))return;
  run(async()=>{
    ledger(await api('confirmations',{action:'create',...values}));
    request.reset();
    return 'Cerere trimisă.';
  });
};
function route(){
  const registry=location.hash==='#registru';
  $('analytics').hidden=registry;
  $('registru').hidden=!registry;
  document.querySelectorAll('nav a').forEach(a=>a.classList.toggle('active',a.hash===(registry?'#registru':'#analytics')));
  window.scrollTo(0,0);
}
window.addEventListener('pagehide',()=>{fields.token.value='';});
window.addEventListener('pageshow',event=>{if(event.persisted) location.reload();});
window.onhashchange=()=>{route();if(location.hash==='#registru')run(async()=>ledger(await api('confirmations')));};
run(async()=>{
  draw(await api('analytics'));
  ledger(await api('confirmations'));
  route();
});

