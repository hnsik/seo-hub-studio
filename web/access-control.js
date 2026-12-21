'use strict';

$('access-control').onclick = action(async () => {
  await save();
  const current = state.project;
  if (!current) return;
  const [initial, library] = await Promise.all([api('access/status',{}),api('library')]);
  const flow = element('div',undefined,'studio-flow');
  const banner = element('p',undefined,'flow-note');
  const options = element('div',undefined,'studio-flow');
  const active = element('div',undefined,'studio-flow');
  const secrets = element('div',undefined,'studio-flow');
  const log = element('details',undefined,'flow-report');
  const status = element('p',undefined,'flow-alert');
  status.setAttribute('role','status');
  const checks = () => element('div',undefined,'flow-checks');
  const channels = checks();
  const mobile = flowCheck(channels,'Мобильная панель',true);
  const mcp = flowCheck(channels,'MCP для чтения');
  const tools = checks();
  const rights = {};
  for (const [key,label] of Object.entries(initial.capabilities)) rights[key] = flowCheck(tools,label);
  const factors = checks();
  const totp = flowCheck(factors,'Второй фактор через приложение-аутентификатор');
  const projects = checks();
  const selected = library.projects.map(item=>({item,box:flowCheck(projects,item.name,item.id===current.id)}));
  const scope = element('div',undefined,'flow-grid');
  const port = flowField(scope,'Локальный порт',Object.assign(element('input'),{type:'number',min:0,max:65535,value:0}));
  const dataset = flowSelect(scope,'Доступ к исследованию',{'':'Без исследований'});
  for (const item of initial.datasets) dataset.add(new Option(item.name,item.id));
  const confirmBox = checks();
  const confirm = flowCheck(confirmBox,'Подтверждаю доступ к выбранным данным на один час');
  const start = element('button','Включить доступ','primary');
  const stop = element('button','Отключить и отозвать доступ','primary');
  const test = element('button','Проверить соединение');
  const refresh = element('button','Обновить журнал');
  const buttons = element('div',undefined,'segments');
  buttons.append(stop,test);
  const connection = element('div',undefined,'flow-box');
  const instructions = element('details');
  instructions.append(element('summary','Как подключиться через защищённый канал'),
    element('p','Сервер доступен только на 127.0.0.1. На другом устройстве используйте зашифрованную пересылку порта по уже настроенному SSH. Выберите одинаковые локальный и удалённый порты. В браузере телефона откройте указанный адрес 127.0.0.1. Проброс порта основного редактора запрещён.', 'flow-subtle'),
    element('p','MCP использует Streamable HTTP и отдельный Bearer-токен. Нужен совместимый клиент, имеющий доступ к этому адресу. Облачное подключение ChatGPT не включается автоматически.', 'flow-subtle'));
  options.append(flowBox('Каналы подключения',channels,factors),
    flowBox('Проекты · до десяти',projects),flowBox('Права доступа',
      element('p','Базовый доступ включает названия, структуру, версии проектов и статусы публикации. Решения по правкам доступны только на телефоне со вторым фактором.', 'flow-subtle'),
      tools,scope,element('small','0 — выбрать свободный порт автоматически. Набор исследования открывается целиком для обоих выбранных каналов.')),
    confirmBox,start);
  active.append(connection,buttons,secrets);
  function restrictions() {
    for (const node of [rights.approve,rights.preview,totp]) {
      node.parentNode.hidden = !mobile.checked;
      if (!mobile.checked) node.checked = false;
    }
    if (rights.approve.checked) totp.checked = true;
  }
  options.oninput = e => { if (e.target !== confirm) confirm.checked=false; restrictions(); };
  const labels = {start:'Включение',stop:'Отзыв доступа',expired:'Истёк срок',idle:'Завершён по бездействию',
    login:'Вход',logout:'Выход',authentication:'Проверка доступа',initialize:'Подключение',dashboard:'Сводка',
    preview:'Предпросмотр',apply:'Приняты правки',reject:'Отклонены правки',diagnostic:'Проверка связи',action:'Запрос',tool:'Инструмент'};
  function draw(data) {
    options.hidden = data.active;
    active.hidden = !data.active;
    banner.textContent = data.active ? 'Доступ включён · осталось ' + Math.ceil(data.remaining/60) + ' мин'
      : 'Доступ выключен. Ключи и разрешения действуют до отключения, перезапуска или окончания часа.';
    if (data.active) {
      const base = 'http://127.0.0.1:' + data.port;
      const names = library.projects.filter(p=>data.projects.includes(p.id)).map(p=>p.name);
      connection.replaceChildren(element('strong',names.join(' · ')),
        element('p',data.permissions.map(k=>data.capabilities[k] || 'Исследование').join(' · ') || 'Базовые права'));
      if (data.mobile) connection.append(element('p','Панель · ' + base + '/ · ' + (data.paired?'выполнен вход':'нет активного сеанса')));
      if (data.mcp) connection.append(element('p','MCP · ' + base + '/mcp'));
    } else secrets.replaceChildren();
    log.replaceChildren(element('summary','Журнал доступа · ' + data.events.length));
    for (const item of data.events) {
      const name = library.projects.find(p=>p.id===item.project)?.name;
      log.append(element('p',[new Date(item.created).toLocaleString('ru'),item.channel,labels[item.event]||item.event,
        name,item.outcome==='denied'?'Отказ':''].filter(Boolean).join(' · '),'flow-subtle'));
    }
  }
  let closed = false;
  let busy = false;
  let timer;
  async function run(job) {
    if (busy || closed) return;
    busy=true;
    const nodes=[...flow.querySelectorAll('input,select,button')];
    nodes.forEach(x=>{x.disabled=true;});
    status.textContent='';
    try { await job(); } catch (e) { status.textContent=e.message; }
    finally { nodes.forEach(x=>{x.disabled=false;}); busy=false; }
  }
  start.onclick = ()=>run(async()=>{
    if (!confirm.checked) throw Error('Подтвердите набор прав.');
    const data=await api('access/start',{channels:[...(mobile.checked?['mobile']:[]),...(mcp.checked?['mcp']:[])],
      permissions:Object.keys(rights).filter(k=>rights[k].checked),two_factor:totp.checked,
      port:Number(port.value),projects:selected.filter(x=>x.box.checked).map(x=>x.item.id),
      dataset:dataset.value,confirmed:true});
    confirm.checked=false;
    if (closed) return;
    const codes=element('div',undefined,'flow-grid');
    for (const [label,value] of [['Одноразовый код входа',data.pair],['Секрет TOTP',data.seed],['Токен MCP',data.key]]) {
      if (value) flowField(codes,label,Object.assign(element('input'),{value,readOnly:true,autocomplete:'off',spellcheck:false}));
    }
    const hide=element('button','Скрыть ключи');
    hide.onclick=()=>secrets.replaceChildren();
    secrets.replaceChildren(flowBox('Ключи показываются один раз',codes,
      element('p','Код входа на телефон действует пять минут. Если включён TOTP, добавьте секрет в аутентификатор вручную (SHA-1, 6 цифр, 30 с). Сеанс телефона завершится через 10 минут без запросов. Для повторного входа отключите и включите доступ.','flow-subtle'),hide));
    timer=setTimeout(()=>secrets.replaceChildren(),300000);
    draw(await api('access/status',{}));
    $('dialog').scrollTop=0;
  });
  stop.onclick=()=>run(async()=>{
    clearTimeout(timer);
    secrets.replaceChildren();
    draw(await api('access/stop',{}));
    status.textContent='Ключи отозваны. Локальный порт закрыт.';
  });
  test.onclick=()=>run(async()=>{
    const data=await api('access/test',{});
    draw(data);
    status.textContent=data.connected?'Локальный сервер отвечает. Внешний канал проверяется на устройстве.':'Сервер недоступен.';
  });
  refresh.onclick=()=>run(async()=>draw(await api('access/status',{})));
  draw(initial);
  flow.append(banner,options,active,status,instructions,refresh,log);
  flowDialog('Доступ с телефона и MCP',flow,()=>{closed=true; clearTimeout(timer); secrets.replaceChildren();});
});
