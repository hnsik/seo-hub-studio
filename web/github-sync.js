'use strict';

$('github-sync').onclick = action(async () => {
  await save();
  const project = state.project;
  if (!project) return;
  const log = await api('github-sync/journal', {id: project.id});
  const flow = element('div', undefined, 'studio-flow');
  const inputs = element('div', undefined, 'flow-grid');
  const repository = flowField(inputs, 'Приватный репозиторий');
  repository.maxLength = 140;
  repository.placeholder = 'владелец/репозиторий';
  repository.value = log[0]?.repository || '';
  const slot = flowField(inputs, 'Папка проекта');
  slot.maxLength = 60;
  slot.value = log[0]?.slot || project.id;
  const token = flowField(inputs, 'Токен GitHub', Object.assign(element('input'),
    {type:'password', autocomplete:'off', spellcheck:false, maxLength:1024}));
  const createPanel = element('details');
  const createCheck = element('div', undefined, 'flow-checks');
  const approveCreation = flowCheck(createCheck, 'Подтверждаю создание приватного репозитория в моём аккаунте');
  const createButton = element('button', 'Создать приватный репозиторий');
  createPanel.append(element('summary', 'Новый репозиторий'),
    element('p', 'Введите новое имя в поле репозитория выше. Создание требует отдельного права GitHub. Проект останется на компьютере до подтверждения отправки.', 'flow-subtle'),
    createCheck, createButton);
  const compare = element('button', 'Сравнить версии', 'primary');
  const info = element('p', undefined, 'flow-alert');
  info.setAttribute('role','status');
  const plan = element('div', undefined, 'studio-flow');
  const journal = element('details');
  journal.append(element('summary', 'Журнал синхронизации · ' + log.length));
  const actions = {push:'Отправить коммит', pull:'Заменить локальную версию', copy:'Открыть как новый проект', link:'Связать совпадающие версии'};
  const past = {push:'Отправка', pull:'Получение', copy:'Создание копии', link:'Сверка'};
  const states = {new:'Новая папка проекта', equal:'Версии совпадают', local:'Изменён локальный проект',
    remote:'Изменена версия на GitHub', conflict:'Конфликт · обе версии изменились', unrelated:'Общая версия пока не установлена',
    history:'Выбрана версия из истории', deleted:'Папка удалена на GitHub'};
  const date = input => new Date(input).toLocaleString('ru');
  function drawEntry(item) {
    return element('p', date(item.created) + ' · ' + past[item.operation] + ' · версия ' + item.revision +
      ' · ' + item.repository + ' / ' + item.branch + ' / ' + item.slot + ' · ' + item.oid.slice(0,12), 'flow-subtle');
  }
  for (const item of log) journal.append(drawEntry(item));
  let closed = false;
  let busy = false;
  function reset() {
    plan.replaceChildren();
    info.textContent = '';
    approveCreation.checked = false;
  }
  inputs.oninput = reset;
  const connection = () => ({id:project.id, revision:project.revision, token:token.value.trim(),
    repository:repository.value.trim(), slot:slot.value.trim()});
  async function run(job) {
    if (closed || busy) return;
    busy = true;
    const nodes = [...flow.querySelectorAll('input,button,select')].filter(x => !x.disabled);
    for (const node of nodes) node.disabled = true;
    info.textContent = 'Запрос к GitHub…';
    try { await job(); }
    catch (error) {
      info.textContent = error.message;
      info.scrollIntoView({block:'nearest'});
    } finally {
      for (const node of nodes) node.disabled = false;
      busy = false;
    }
  }
  createButton.onclick = () => run(async () => {
    if (!approveCreation.checked) throw Error('Подтвердите создание приватного репозитория.');
    const payload = connection();
    reset();
    const created = await api('github-sync/create', {...payload,confirmed:true});
    if (closed) return;
    repository.value = created.repository;
    createPanel.open = false;
    info.textContent = 'Создан приватный репозиторий ' + created.repository + '. Сравните версии перед отправкой.';
  });
  function version(label, item) {
    if (!item) return flowBox(label, element('p','В этой папке нет проекта.'));
    return flowBox(label, element('strong', item.name), element('p', item.title),
      element('small', 'Страниц — ' + item.pages + ' · блоков — ' + item.blocks + ' · медиа — ' + item.media),
      element('small',item.base || 'Адрес сайта не указан'),
      element('small',item.code ? 'Есть пользовательский код. Проверьте его перед публикацией.' : '', 'flow-alert'));
  }
  async function inspect(commit = '') {
    const payload = connection();
    plan.replaceChildren();
    const data = await api('github-sync/compare', {...payload,commit});
    if (closed) return;
    info.textContent = '';
    const t = data.target;
    const sides = element('div', undefined, 'flow-grid');
    sides.append(version('Компьютер · версия ' + project.revision, data.local), version('GitHub · ' +
      (data.selected || t.head).slice(0,12), data.remote));
    const timeline = element('div', undefined, 'flow-grid');
    const history = flowSelect(timeline, 'История версий GitHub', {'':'Текущая версия ветки'});
    for (const item of data.history) history.add(new Option(date(item.date) + ' · ' + item.oid.slice(0,12),item.oid));
    history.value = commit;
    history.onchange = () => run(() => inspect(history.value));
    const names = {name:'название',title:'заголовок',base:'адрес',description:'описание',lang:'язык',motion:'анимация',
      blocks:'блоки',pages:'страницы',background:'фон',accent:'акцент',theme_style:'стиль',page_code:'код страницы'};
    const header = flowBox(states[data.state], element('p', t.repository + ' · ' + t.branch + ' / ' + t.prefix,'flow-note'),
      timeline, sides);
    if (data.local_error) header.append(element('p',data.local_error,'flow-alert'));
    if (data.fields.length && data.remote)
      header.append(element('p', 'Различаются поля — ' + data.fields.map(x => names[x] || x).join(', ')));
    plan.append(header);
    if (data.actions.includes('push')) {
      const files = element('details',undefined,'flow-report');
      files.append(element('summary','Файлы для отправки · ' + data.bytes.toLocaleString('ru') + ' байт в проекте'));
      for (const [field,title] of [['added','Добавить'],['updated','Обновить'],['removed','Удалить']])
        for (const path of data.changes[field]) files.append(element('p', title + ' · ' + path));
      files.open = true;
      plan.append(files);
    }
    const controls = element('div',undefined,'flow-grid');
    const method = flowSelect(controls,'Действие',Object.fromEntries(data.actions.map(key => [key,actions[key]])));
    const checks = element('div',undefined,'flow-checks');
    const privacy = flowCheck(checks,'Проверил текст, код и медиа. В них нет секретов и личных данных');
    const replace = flowCheck(checks,'Разрешаю замену существующей версии');
    const confirm = flowCheck(checks,'Подтверждаю выбранное действие');
    const note = element('p',undefined,'flow-subtle');
    const submit = element('button',undefined,'primary');
    function select() {
      for (const checkbox of [privacy,replace,confirm]) checkbox.checked = false;
      const value = method.value;
      privacy.parentNode.hidden = value !== 'push';
      replace.parentNode.hidden = !(value === 'pull' || (value === 'push' && data.state !== 'new'));
      submit.textContent = actions[value];
      note.textContent = {push:'Создаст коммит в указанной ветке. Изменения могут запустить автоматизацию репозитория.',
        copy:'Сохранит отдельный проект в Studio. Текущий проект и ветка останутся без изменений.',
        pull:'Прежняя локальная версия попадёт в историю проекта. Папки и метки сохранятся.',
        link:'Запомнит текущий коммит как общую версию.'}[value];
    }
    method.onchange = select;
    select();
    submit.onclick = () => run(async () => {
      if (!confirm.checked || (!privacy.parentNode.hidden && !privacy.checked) || (!replace.parentNode.hidden && !replace.checked))
        throw Error('Проверьте назначение и отметьте необходимые подтверждения.');
      const action = method.value;
      const request = {...connection(), plan:data.plan, action, confirmed:true, reviewed:privacy.checked, replace:replace.checked};
      token.value = '';
      plan.replaceChildren();
      const result = await api('github-sync/apply',request);
      if (closed) return;
      if (action === 'pull' || action === 'copy') {
        const updated = await api('project/' + result.id);
        catalog = await api('library');
        if (closed) return;
        $('dialog').close();
        open(updated,'',action === 'pull');
      } else {
        info.textContent = (action === 'push' ? 'Коммит отправлен' : 'Версии связаны') + ' · ' + result.oid.slice(0,12);
        const entries = await api('github-sync/journal',{id:project.id});
        journal.replaceChildren(element('summary','Журнал синхронизации · ' + entries.length), ...entries.map(drawEntry));
      }
    });
    plan.append(flowBox('Решение', controls, note, checks, submit));
    header.scrollIntoView({block:'nearest'});
  }
  compare.onclick = () => run(() => inspect());
  flow.append(flowBox('Синхронизация · ' + project.name, element('p',
    'Используйте приватный репозиторий без GitHub Pages. В одну папку попадут редактируемый проект, исходники сайта и медиа. Данные профиля и журнал остаются на компьютере.', 'flow-subtle'),
    inputs, createPanel, compare), info, plan, journal);
  flowDialog('GitHub Sync',flow,()=> { closed = true; token.value = ''; plan.replaceChildren(); });
});
