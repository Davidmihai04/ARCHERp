const $=id=>document.getElementById(id);
const query=new URLSearchParams(location.search);
const account=query.get('account'), post=query.get('post');
let uid, before, loading=false, previewUrl;
function el(parent,tag,text='',cls=''){
  const n=document.createElement(tag);
  n.className=cls;
  n.textContent=text;
  parent.append(n);
  return n;
}
function anchor(parent,label,href,cls=''){
  const a=el(parent,'a',label,cls);
  a.href=href;
  return a;
}
function external(parent,url,label,cls=''){
  try {
    const target=new URL(url);
    if(!['https:','http:'].includes(target.protocol))return;
    const a=anchor(parent,label||target.hostname+' ↗',target.href,cls);
    a.target='_blank';
    a.rel='noopener noreferrer';
  }catch{}
}
function button(parent,label,fn,cls=''){
  const btn=el(parent,'button',label,cls);
  btn.type='button';
  btn.onclick=async()=>{
    btn.disabled=true;
    try{ await fn(); }catch(e){if(e.name!=='AbortError')message(e.message);}
    finally{btn.disabled=false;}
  };
  return btn;
}
function message(text){$('msg').textContent=text;}
async function api(data,params){
  const res=await fetch('/api/wall'+(params?'?'+params:''),data?{
    method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)
  }:{cache:'no-store'});
  if(res.status===401){
    const target=account?'account='+account:post?'post='+post:'';
    location.replace('index.html?wall='+encodeURIComponent(target)+'#login');
    throw Error('Se deschide autentificarea…');
  }
  const result=await res.json();
  if(!res.ok) throw Error(result.error||'Operațiunea nu a reușit.');
  return result;
}
async function share(kind,id){
  const url=new URL('wall.html?'+kind+'='+id,location.href).href;
  if(navigator.share){await navigator.share({url});return;}
  try{await navigator.clipboard.writeText(url);message('Link copiat. Destinatarul are nevoie de acces la acest site și de un cont.');}
  catch{prompt('Copiază linkul',url);}
}
function reactions(parent,kind,id,actions){
  for(const action of ['like','follow']){
    const key=[kind,id,action].join('-');
    const own=kind==='account'&&uid===Number(id);
    const btn=button(parent,'',async()=>{
      const active=btn.getAttribute('aria-pressed')!=='true';
      const updated=await api({action,kind,id,active});
      document.querySelectorAll('[data-key="'+key+'"]').forEach(item=>paint(item,updated[action]));
    });
    function paint(item,value){
      const on=!!value?.active;
      item.setAttribute('aria-pressed',String(on));
      const label=action==='like'?(on?'♥ Apreciat':'♡ Apreciază'):(on?'✓ Urmărești':'+ Urmărește');
      item.textContent=(own?(action==='like'?'Aprecieri':'Urmăritori'):label)+' · '+(value?.count||0);
      if(own){item.disabled=true;item.style.cssText='opacity:1;cursor:default';}
    }
    btn.dataset.key=key;
    paint(btn,actions[action]);
  }
  button(parent,'↗ Distribuie',()=>share(kind,id));
}
function avatar(parent,a){
  if(a.photo){
    const img=el(parent,'img','','avatar');
    img.src=a.photo;img.alt='';
  }else el(parent,'span',a.name[0].toUpperCase(),'avatar');
}
function profile(a){
  const box=$('account');
  box.hidden=false;
  box.replaceChildren();
  document.querySelector('h1').textContent=Number(account)===uid?'Profilul meu':'Profil';
  if(!a){el(box,'p','Acest cont nu există.');return;}
  document.title=a.name+' · ARCHER';
  const head=el(box,'div','','profile-head');
  const top=el(head,'div','','row');
  avatar(top,a);
  const title=el(top,'div');
  el(title,'h2',a.name);
  const type={business:'Business',influencer:'Influencer',admin:'Administrator'}[a.role];
  el(title,'small',[type,a.verified?'✓ Verificat':'Date nepublicate',a.details?.domain,a.total+' postări'].filter(Boolean).join(' · '));
  const controls=el(box,'div','','row');
  reactions(controls,'account',account,a.actions);
  const d=a.details;
  if(uid===Number(account)&&a.role!=='admin'){
    anchor(controls,d?'Editează profilul':'Completează profilul','app.html?profil=edit','tab active');
    if(!a.verified)el(box,'p','Doar tu vezi datele de profil nepublicate. Postările tale sunt vizibile membrilor sub numele Utilizator #'+uid+'.');
  }
  if(d){
    const facts=el(box,'div','','facts');
    function fact(label,value,wide=false){
      if(!value)return;
      const item=el(facts,'div','',wide?'fact wide':'fact');
      el(item,'small',label);
      el(item,'div',value);
    }
    if(a.role==='business'){
      fact('Denumire juridică',d.legal_name);
      fact('CUI',d.cui);
      fact('Echipă',d.company_size);
      fact('Sediu',d.headquarters);
      fact('Despre companie',d.description,true);
      fact('Misiune și valori',d.mission_values,true);
      fact('Produse și servicii',d.products_services,true);
      if(d.website||d.socials){
        const links=el(facts,'div','','fact wide');
        el(links,'small','Canale oficiale');
        external(links,d.website);
        d.socials.split('\n').forEach(line=>external(links,line.slice(line.indexOf(':')+1).trim(),line.split(':')[0]+' ↗'));
      }
    }else{
      fact('Cont social',d.social_platform+' @'+d.social_username);
      if(d.platforms) fact('Urmăritori',d.platforms);
      if(d.engagement != null) fact('Engagement declarat',d.engagement+'%');
      fact('Audiență',[d.audience_age,d.audience_country,d.interests].filter(Boolean).join('\n'));
      fact('Tarife orientative',d.rates);
      fact('Colaborări anterioare',d.collaborations);
      if(d.portfolio){
        const links=el(facts,'div','','fact wide');
        el(links,'small','Portofoliu');
        d.portfolio.split('\n').forEach(url=>external(links,url));
      }
    }
  }
  anchor(box,'Vezi toate postările din Social →','wall.html');
}
function card(p,a){
  const article=el($('feed'),'article');
  const head=el(article,'div','','row spread');
  const author=anchor(head,'','?account='+p.author,'author');
  avatar(author,a);
  const name=el(author,'div');
  el(name,'b',a.name+(a.verified?' ✓':''));
  el(name,'time',new Date(p.created*1000).toLocaleString('ro-RO'));
  if(!account&&uid!==p.author)reactions(el(head,'div','','row compact'),'account',p.author,a.actions);
  if(p.body)el(article,'p',p.body);
  if(p.mime){
    const video=el(article,'video');
    video.controls=true;video.preload='metadata';video.playsInline=true;
    video.src='/api/wall/video/'+p.id;
    video.onplay=()=>document.querySelectorAll('video').forEach(v=>{if(v!==video)v.pause();});
  }
  if(p.link)external(article,p.link,p.link+' ↗','external');
  const bar=el(article,'div','','row actions');
  reactions(bar,'post',p.id,p.actions);
  if(uid===p.author)button(bar,'Șterge',async()=>{
    if(!confirm('Ștergi definitiv postarea și reacțiile ei?'))return;
    await api({action:'delete',kind:'post',id:p.id});
    location.replace(post?'wall.html':location.href);
  },'delete');
}

async function loadFeed(append=false){
  if(loading)return;
  loading=true;
  try{
    const params=new URLSearchParams(query);
    params.delete('before');
    if(append)params.set('before',before);
    const data=await api(null,params);
    uid=data.uid;
    if(!append){
      $('feed').replaceChildren();
      $('mine').href='?account='+uid;
      $('mine').hidden=Number(account)===uid;
      if(account)profile(data.authors[account]);
      $('composer').hidden=!!post || (account?Number(account)!==uid:query.has('filter'));
      document.querySelectorAll('.tabs a').forEach(tab=>tab.classList.toggle('active',!account&&!post&&new URL(tab.href).searchParams.get('filter')===query.get('filter')));
      if(account)el($('feed'),'h2','Postări');
      if(!data.posts.length) el($('feed'),'div',post?'Postarea nu mai este disponibilă.':query.get('filter')==='following'?'Urmărește conturi sau postări pentru a le vedea aici.':'Nu sunt încă postări aici.','empty');
    }
    for(const p of data.posts){card(p,data.authors[p.author]);before=p.id;}
    $('more').hidden=!data.more;
    message('');
  }catch(e){message(e.message);}
  finally{loading=false;}
}
$('more').onclick=()=>loadFeed(true);
function clearClip(){
  if(previewUrl)URL.revokeObjectURL(previewUrl);
  $('file').value='';
  $('preview').removeAttribute('src');
  $('preview').hidden=$('remove').hidden=true;
}
$('remove').onclick=clearClip;
$('file').onchange=()=>{
  const file=$('file').files[0];
  if(!file)return clearClip();
  if(file.size>25*1024*1024){clearClip();message('Alege un clip de maximum 25 MB.');return;}
  if(previewUrl)URL.revokeObjectURL(previewUrl);
  $('preview').src=previewUrl=URL.createObjectURL(file);
  $('preview').hidden=$('remove').hidden=false;
};
$('composer').onsubmit=async e=>{
  e.preventDefault();
  $('publish').disabled=true;
  message('Se publică…');
  try{
    const file=$('file').files[0];
    const clip=file?await new Promise((resolve,reject)=>{
      const reader=new FileReader();
      reader.onload=()=>resolve(reader.result.split(',')[1]);
      reader.onerror=()=>reject(Error('Clipul nu a putut fi citit.'));
      reader.readAsDataURL(file);
    }):'';
    await api({action:'create',body:$('body').value,link:$('link').value,clip});
    clearClip();$('composer').reset();await loadFeed();
  }catch(e){message(e.message);}
  finally{$('publish').disabled=false;}
};
window.addEventListener('pageshow',e=>{if(e.persisted)location.reload();});
loadFeed();

