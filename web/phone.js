'use strict';
const get = id=>document.getElementById(id);
const node = (tag,text,cls)=>{
  const item=document.createElement(tag);
  if (text!==undefined) item.textContent=text;
  if (cls) item.className=cls;
  return item;
};
let session='';
let grants=[];
let idle;
let busy=false;
let generation=0;
let end=0;
let inactive=0;
function message(text) {
  get('message').textContent=text;
  get('message').hidden=!text;
}
function clear(text='') {
  generation++;
  clearTimeout(idle);
  session='';
  grants=[];
  get('projects').replaceChildren();
  get('data').replaceChildren();
  get('auth').reset();
  get('workspace').hidden=get('exit').hidden=true;
  get('login').hidden=false;
  message(text);
}
function timeout() {
  clearTimeout(idle);
  inactive=Math.min(end,Date.now()+600000);
  idle=setTimeout(()=>clear('Сеанс завершён. Создайте новый код в Studio.'),inactive-Date.now());
}
async function request(path,body) {
  const current=generation;
  const headers={'Content-Type':'application/json','X-Studio-Mobile':'1'};
  if (session) headers.Authorization='Bearer '+session;
  let response;
  try {
    response=await fetch(path,{method:'POST',headers,body:JSON.stringify(body),credentials:'omit',
      cache:'no-store',redirect:'error',signal:AbortSignal.timeout(20000)});
  } catch {
    if (current===generation) clear();
    throw Error('Нет связи. Проверьте доступ в Studio и защищённый канал.');
  }
  const data=await response.json();
  if (current!==generation) throw Error('Сеанс завершён.');
  if (!response.ok) {
    if (response.status===401 && session) clear();
    throw Error(data.error || 'Запрос отклонён.');
  }
  if (session) timeout();
  return data;
}
const call=(action,extra={})=>request('/panel',{action,project:get('projects').value,...extra});
function task(job) {
  return async event=>{
    event.preventDefault();
    if (busy) return;
    busy=true;
    const controls=[...document.querySelectorAll('input,select,button')];
    controls.forEach(c=>{c.disabled=true;});
    message('');
    try { await job(); }
    catch (e) { message(e.message); get('message').scrollIntoView({block:'nearest'}); }
    finally { controls.forEach(c=>{c.disabled=false;}); busy=false; }
  };
}
function section(title,...children) {
  const card=node('section');
  card.append(node('h2',title),...children);
  get('data').append(card);
  return card;
}
function list(rows,empty='Сохранённых данных пока нет.') {
  const wrap=node('div',undefined,'result');
  for (const line of rows.length?rows:[empty]) wrap.append(node('p',line));
  return wrap;
}
function button(label,fn,cls) {
  const b=node('button',label,cls);
  b.onclick=task(fn);
  return b;
}
function approvals(data) {
  for (const item of data.pending || []) {
    const label=node('label',undefined,'confirm');
    const confirmed=node('input');
    confirmed.type='checkbox';
    label.append(confirmed,'Я проверил правки для версии '+item.revision);
    const actions=node('div',undefined,'actions');
    for (const [value,title] of [['apply','Принять'],['reject','Отклонить']]) {
      actions.append(button(title,async()=>{
        if (!confirmed.checked) throw Error('Подтвердите проверку правок.');
        await call('decide',{decision:value,confirmed:true,plan:item.id,revision:item.revision});
        await dashboard();
        message(value==='apply'?'Изменения сохранены.':'Изменения отклонены.');
      },value==='apply'?'primary':undefined));
    }
    section('Предложение агента',list(item.changes),label,actions);
  }
}
function preview(data) {
  const pages=node('select');
  pages.setAttribute('aria-label','Предпросмотр страницы');
  for (const p of data.project.pages) pages.add(new Option(p.name,p.slug));
  const result=node('div',undefined,'result');
  pages.onchange=()=>result.replaceChildren();
  section('Сайт',pages,button('Показать страницу',async()=>{
    const snapshot=await call('preview',{page:pages.value});
    const frame=node('iframe');
    frame.title='Макет сайта';
    frame.setAttribute('sandbox','');
    frame.referrerPolicy='no-referrer';
    frame.srcdoc=snapshot.html;
    result.replaceChildren(node('small','Статический макет. Скрипты и внешние ресурсы отключены. Пропущено медиа — '+snapshot.omitted+'.'),frame);
  }),result);
}
function audits() {
  const actions=node('div',undefined,'actions');
  const result=node('div');
  actions.append(button('SEO-аудит',async()=>{
    const report=await call('run_seo_audit');
    result.replaceChildren(node('strong','Замечаний — '+report.total),
      list(report.findings.map(x=>x.page+' · '+x.message),'Замечаний нет.'));
  }),button('Мобильная проверка',async()=>{
    const rows=await call('run_mobile_audit');
    result.replaceChildren(node('strong','Проверок — '+rows.length),
      list(rows.filter(x=>!x.passed).map(x=>x.page+' · '+x.check),'Замечаний нет.'));
  }));
  section('Проверки',actions,result);
}
async function dashboard() {
  get('data').replaceChildren();
  const data=await call('dashboard');
  const p=data.project;
  section(p.name,node('p','Версия '+p.revision+' · страниц '+p.pages.length+' · блоков '+p.pages.reduce((n,row)=>n+row.blocks,0)));
  approvals(data);
  if (grants.includes('audit')) audits();
  if (grants.includes('preview')) preview(data);
  if (data.get_analytics) section('Поисковый трафик',list(data.get_analytics.map(x=>{
    const key='clicks' in x.previous?'clicks':'organic_sessions';
    return x.source+' · '+x.metric+' · по '+x.end+'\n'+(x.previous[key]??'—')+' → '+(x.current[key]??'—')+'\n'+x.advice;
  })));
  if (data.get_positions) section('Позиции · '+data.get_positions.total,
    list(data.get_positions.series.map(x=>x.query+' · '+x.engine+' · '+x.geo+' · '+x.device+'\n'+
      x.dates.map(row=>row.day+' — '+(row.position??'вне выдачи')).join(' · '))));
  if (data.get_expenses) {
    const cost=data.get_expenses;
    const money=(n,c)=>(n/100).toLocaleString('ru')+' '+c;
    section('Финансы · '+cost.month,list([...cost.totals.map(x=>'Расходы '+money(x.cost,x.currency)+
      ' · доход '+money(x.revenue,x.currency)+' · прибыль '+money(x.profit,x.currency)),
      ...cost.budgets.filter(x=>x.remaining!==null).map(x=>'Остаток бюджета '+money(x.remaining,x.currency))]));
  }
  if (data.get_research_results) {
    const study=data.get_research_results;
    section(study.name,node('small','Запросов с частотностью — '+study.measured+' из '+study.rows),
      list(study.top.map(x=>x.query+' · '+x.country+' · '+x.volume)));
  }
  section('Публикации',list(data.get_deployment_status.map(x=>x.provider+' · версия '+x.revision+' · '+(x.status||'—'))));
}
get('auth').onsubmit=task(async()=>{
  const pair=get('pair').value.trim();
  const otp=get('otp').value.trim();
  get('auth').reset();
  const data=await request('/login',{key:pair,otp});
  session=data.session;
  grants=data.permissions;
  end=Date.now()+data.remaining*1000;
  timeout();
  get('login').hidden=true;
  get('workspace').hidden=get('exit').hidden=false;
  get('projects').replaceChildren(...data.projects.map(p=>new Option(p.name,p.id)));
  await dashboard();
});
get('refresh').onclick=task(dashboard);
get('projects').onchange=task(dashboard);
get('exit').onclick=task(async()=>{try{await call('logout');}finally{clear('Вы вышли из Studio.');}});
window.addEventListener('pagehide',()=>clear());
document.addEventListener('visibilitychange',()=>{if(session && Date.now()>=inactive)clear();});
