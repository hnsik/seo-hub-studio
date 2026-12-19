'use strict';

function agentResultLines(key, value) {
  const money = (n, currency) => (n / 100).toLocaleString('ru') + ' ' + currency;
  const warning = x => x.page + ' · ' + x.message + (x.advice ? ' — ' + x.advice : '');
  switch (key) {
    case 'overview':
      return ['Страниц — ' + value.pages + ', блоков — ' + value.blocks + ', язык — ' + value.lang,
        value.address || 'Адрес сайта не задан.'];
    case 'seo':
      return ['Замечаний — ' + value.total + '. Показано — ' + value.findings.length, ...value.findings.map(warning)];
    case 'mobile':
      return ['Страниц — ' + value.pages + ', замечаний — ' + value.failures.length + ', предложений — ' + value.total,
        ...value.failures.map(warning), ...value.suggestions.map(x => x.page + ' · ' + x.block + ' — ' + x.suggestion)];
    case 'links':
      return ['Битых ссылок и ресурсов — ' + (value.counts.broken || 0) + '. Внешних адресов без запроса — ' + (value.counts.skipped || 0),
        ...value.findings.map(x => x.page + ' · ' + x.target + ' — проверьте путь или восстановите файл.')];
    case 'quality':
      return ['Замечаний — ' + value.warnings.length + ', групп повторов — ' + value.duplicates.length,
        ...value.warnings.map(warning), ...value.duplicates.map(group => 'Повтор · ' + group.map(row => row.page).join(', '))];
    case 'traffic':
      return value.length ? value.map(x => {
        const key = Object.hasOwn(x.current, 'clicks') ? 'clicks' : 'organic_sessions';
        const extra = key === 'clicks' ? ' Показы ' + (x.previous.impressions ?? '—') + ' → ' + (x.current.impressions ?? '—') + '.' : '';
        return x.source + ' · ' + x.target + ' ' + x.device + ' · ' + x.metric + ' за две недели по ' + x.end +
          ', дней данных ' + x.days.join(' и ') + '. ' + (x.previous[key] ?? '—') + ' → ' + (x.current[key] ?? '—') + '.' + extra + ' ' + x.advice;
      }) : ['Данных нет. Загрузите дневные отчёты в разделе аналитики.'];
    case 'cost':
      return [value.month + (value.totals.length ? '' : ' · В журнале нет операций.'),
        ...value.totals.map(x => 'Расходы ' + money(x.cost, x.currency) + ', оценка ' + money(x.estimate, x.currency) +
          ', доход ' + money(x.revenue, x.currency) + ', прибыль ' + money(x.profit, x.currency)),
        ...value.budgets.filter(x => x.remaining !== null).map(x => 'Остаток бюджета ' + money(x.remaining, x.currency))];
    case 'competition':
      return value.total ? ['Снимков — ' + value.total + ', без viewport — ' + value.missingViewport,
        ...value.sources.map(x => x.requested + ' · H1 ' + (x.h1 ?? '—') + ', H2 ' + (x.h2 ?? '—') +
          ', слов ' + (x.words ?? '—') + ', изображений без alt ' + (x.missing_alt ?? '—'))] :
        ['Нет сохранённых снимков. Откройте «Сравнение страниц» и сохраните результат.'];
    case 'research':
      return [value.name + ' · Наблюдений ' + value.rows + ', с указанной частотностью ' + value.measured,
        ...value.top.map(x => x.country + ' · ' + x.query + ' — ' + x.volume + ' · ' + x.engine + ' · ' + x.source + ' · ' + x.date)];
    default: return [];
  }
}

$('studio-agent').onclick = action(async () => {
  await save();
  const current = state.project;
  if (!current) return;
  const [config, library] = await Promise.all([api('agent'), api('library')]);
  const flow = element('div', undefined, 'studio-flow');
  const inputs = element('div', undefined, 'studio-flow');
  const result = element('div', undefined, 'studio-flow');
  const controls = element('div', undefined, 'flow-grid');
  const history = flowSelect(controls, 'Журнал агента', {'': 'Новый план'});
  const info = element('p', undefined, 'flow-alert');
  info.setAttribute('role', 'status');
  const projects = element('div', undefined, 'flow-checks');
  let projectOptions = [];
  function refreshProjects(library) {
    const checked = new Set(projectOptions.length ? projectOptions.filter(p => p.box.checked).map(p => p.item.id) : [current.id]);
    projects.replaceChildren();
    projectOptions = library.projects.filter(x => !x.archived || x.id === current.id).map(item =>
    ({item, box: flowCheck(projects, item.name + ' · версия ' + item.revision, checked.has(item.id))}));
  }
  refreshProjects(library);
  const task = Object.assign(element('textarea'), {rows: 2, maxLength: 1200, placeholder: 'Проверь сайты на ошибки мобильной адаптации'});
  const selectAll = element('button', 'Выбрать все');
  const onlyOne = element('button', 'Только текущий');
  const switches = element('div', undefined, 'segments');
  switches.append(selectAll, onlyOne);
  const filters = element('div', undefined, 'flow-grid');
  const dataset = flowSelect(filters, 'Исследование GEO', {'': 'Выберите набор'});
  const template = flowSelect(filters, 'Пользовательский шаблон', {'': 'Выберите шаблон'});
  for (const row of config.datasets) dataset.add(new Option(row.name, row.id));
  for (const row of config.templates) template.add(new Option(row.name, row.id));
  const checks = element('div', undefined, 'flow-checks');
  const edits = element('div', undefined, 'flow-checks');
  const toolNames = {...config.read, ...config.write};
  const allow = {};
  for (const [key, label] of Object.entries(config.read))
    allow[key] = flowCheck(checks, label, ['overview','seo','mobile','links','quality'].includes(key));
  for (const [key, label] of Object.entries(config.write)) allow[key] = flowCheck(edits, label);
  const newText = element('div', undefined, 'flow-grid');
  const content = {};
  for (const [key, title, limit] of [['title','Новый SEO-заголовок',240],['description','Новое метаописание',700],
    ['body','Новый текст первого обычного блока',10000]]) {
    content[key] = flowField(newText, title, Object.assign(element('textarea'), {rows: 2, maxLength: limit}));
  }
  const designBox = element('div', undefined, 'flow-grid');
  const design = flowField(designBox, 'Команды оформления', Object.assign(element('textarea'),
    {rows: 3, maxLength: 2000, placeholder: 'Фон #142340\nАкцент #155090'}));
  const ai = flowProvider(current, 'Разрешаю отправить задание и названия инструментов, а при разрешении правки текста также заголовок, описание и начало первого текста. Согласен с возможной оплатой одного запроса.');
  function refresh() {
    const local = ai.box.querySelector('select').value === 'local';
    newText.hidden = !allow.content.checked || !local;
    designBox.hidden = !allow.design.checked || !local;
    template.parentNode.hidden = !allow.preset.checked;
    dataset.parentNode.hidden = !allow.research.checked;
    filters.hidden = template.parentNode.hidden && dataset.parentNode.hidden;
  }
  refresh();
  function choose(all) {
    for (const {box, item} of projectOptions) box.checked = all || item.id === current.id;
    ai.consent.checked = false;
  }
  selectAll.onclick = () => choose(true);
  onlyOne.onclick = () => choose(false);
  inputs.oninput = event => {
    if (event.target !== ai.consent) ai.consent.checked = false;
    refresh();
  };
  const makePlan = element('button', 'Составить план', 'primary');
  const command = flowBox('Задача', task, element('p', 'Локально оставьте поле пустым, чтобы выполнить все отмеченные операции. Команда уточняет выбор среди разрешённых инструментов. Проверки используют сохранённые данные и не публикуют сайты.', 'flow-subtle'));
  task.setAttribute('aria-label', 'Задание агенту');
  inputs.append(flowBox('Проекты · до 10 за запуск', switches, projects), command,
    flowBox('Разрешённые проверки', checks),
    flowBox('Разрешения на подготовку изменений', edits, filters, newText, designBox,
      element('small', 'При включённом копировании изменения попадут только в новые проекты. Для правки текста выберите один проект.')),
    ai.box, makePlan);
  let closed = false;
  let busy = false;
  function listHistory(rows) {
    history.replaceChildren(new Option('Новый план', ''));
    for (const item of rows) history.add(new Option(item.label + ' · ' + config.states[item.state] + ' · ' +
      new Date(item.updated).toLocaleString('ru'), item.id));
  }
  listHistory(config.history);
  async function run(callback) {
    if (busy) return;
    busy = true;
    const controls = [...flow.querySelectorAll('input,select,textarea,button')].filter(item => !item.disabled);
    controls.forEach(item => { item.disabled = true; });
    info.textContent = 'Обработка…';
    try {
      await callback();
      info.textContent = '';
    } catch (error) { info.textContent = error.message; }
    finally {
      busy = false;
      controls.forEach(item => { item.disabled = false; });
    }
  }
  function download(blob, name) {
    const link = element('a');
    link.href = URL.createObjectURL(blob);
    link.download = name;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 3000);
  }
  async function stage(method, payload) {
    const entry = await api('agent/' + method, payload);
    if (closed) return;
    listHistory((await api('agent')).history);
    history.value = entry.id;
    if (method === 'apply') {
      catalog = await api('library');
      refreshProjects(catalog);
      if (!closed && current.id === state.project?.id && !state.dirty) {
        const changed = entry.report.saved.find(item => item.id === current.id);
        if (changed) open(await api('project/' + current.id), state.slug, true);
        else displayProjects();
      }
    }
    if (!closed) show(entry);
  }
  function show(entry) {
    inputs.hidden = true;
    const {plan, report, id} = entry;
    const buttons = element('div', undefined, 'segments');
    function button(title, callback, primary = false) {
      const action = element('button', title, primary ? 'primary' : undefined);
      action.onclick = () => run(callback);
      buttons.append(action);
    }
    const scope = plan.projects.map(p => p.name + ' · версия ' + p.revision).join(', ');
    const operations = element('ol');
    for (const key of plan.tools) operations.append(element('li', toolNames[key]));
    if (plan.dataset) operations.append(element('li', 'Исследование · ' + plan.dataset.name));
    if (plan.template) operations.append(element('li', 'Шаблон · ' + plan.template.name));
    result.replaceChildren(flowBox(config.states[entry.state], element('p', scope), operations));
    if (plan.tools.includes('duplicate')) result.append(element('p', 'Предложенные изменения применяются к копиям. Оригиналы сохранятся без изменений.', 'flow-note'));
    if (report.error) result.append(element('p', report.error, 'flow-alert'));
    function list(title, lines) {
      const items = element('ul');
      for (const line of lines) items.append(element('li', line));
      const box = flowBox(title, items);
      box.classList.add('flow-report');
      result.append(box);
    }
    if (report.research) list(toolNames.research, agentResultLines('research', report.research));
    for (const item of report.projects || []) {
      result.append(element('h3', item.name));
      for (const [key, value] of Object.entries(item.results)) list(toolNames[key], agentResultLines(key, value));
      if (item.changes.length) {
        list('Список изменений', item.changes);
        if (entry.state === 'review') {
          const details = element('details');
          details.append(element('summary', 'Предпросмотр главной страницы'));
          details.ontoggle = () => {
            if (!details.open || details.querySelector('iframe')) return;
            const frame = element('iframe', undefined, 'template-preview');
            frame.title = 'Предложение для ' + item.name;
            frame.onload = () => frame.contentDocument?.addEventListener('click', event => {
              if (event.target.closest?.('a[href]')) event.preventDefault();
            });
            frame.src = '/api/agent/view?' + new URLSearchParams({id, project: item.id});
            details.append(frame);
          };
          result.append(details);
        }
      }
    }
    if (report.changes?.length) list('Шаблоны', report.changes);
    for (const saved of report.saved || []) button('Открыть ' + saved.name, async () => {
      const project = await api('project/' + saved.id);
      if (!closed) {
        $('dialog').close();
        open(project);
      }
    });
    if (report.saved_template) result.append(element('p', 'Сохранён шаблон «' + report.saved_template + '».'));
    if (entry.state === 'planned') button('Выполнить план', () => stage('run', {id}), true);
    if (entry.state === 'review') {
      const box = element('div', undefined, 'flow-checks');
      const confirm = flowCheck(box, 'Я проверил изменения и подтверждаю применение');
      result.append(box);
      button('Применить изменения', () => {
        if (!confirm.checked) throw Error('Подтвердите применение после проверки списка.');
        return stage('apply', {id, confirmed: true});
      }, true);
    }
    if (['planned','review'].includes(entry.state)) button('Отклонить план', () => stage('reject', {id}));
    if (report.bytes && entry.state !== 'rejected' &&
        (entry.state !== 'applied' || !report.saved?.length || plan.tools.includes('duplicate'))) {
      result.append(element('p', 'Сборка исходных версий · ' + report.bytes.toLocaleString('ru') + ' байт. Если проекты изменились, составьте новый план.'));
      button('Скачать сборку ZIP', async () => download(await api('agent/build', {id}), 'agent-sites.zip'));
    }
    if (entry.state !== 'planned') button('Скачать отчёт JSON', () =>
      download(new Blob([JSON.stringify(entry, null, 2)], {type: 'application/json'}), 'studio-report.json'));
    button('Новый план', () => {
      result.replaceChildren();
      history.value = '';
      inputs.hidden = false;
    });
    result.append(buttons);
    $('dialog').scrollTop = 0;
  }
  makePlan.onclick = () => run(() => {
    const selected = projectOptions.filter(row => row.box.checked).map(({item}) => ({id: item.id, revision: item.revision}));
    const allowed = Object.keys(allow).filter(key => allow[key].checked);
    const fields = Object.fromEntries(Object.entries(content).filter(([,input]) => input.value.trim()).map(([key,input]) => [key,input.value]));
    return stage('plan', {projects: selected, allowed, command: task.value, dataset: dataset.value,
      template: template.value, design: design.value, content: fields, ...ai.read()});
  });
  history.onchange = () => run(async () => {
    ai.clear();
    if (history.value) show(await api('agent/status', {id: history.value}));
    else { inputs.hidden = false; result.replaceChildren(); }
  });
  flow.append(controls, inputs, result, info);
  flowDialog('AI-агент', flow, () => { closed = true; ai.clear(); result.replaceChildren(); });
});
