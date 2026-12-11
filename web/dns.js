'use strict';

const dnsTypes = ['A', 'AAAA', 'CNAME', 'TXT', 'MX'];
const dnsPlanActions = {create: 'Создать', edit: 'Изменить', delete: 'Удалить'};
const dnsPlanStates = {
  prepared: 'Ожидает подтверждения', checking: 'Сверка записей', sending: 'Отправка',
  applied: 'Применено', failed: 'Ошибка', unknown: 'Нужна сверка с Cloudflare',
  conflict: 'Данные изменились', expired: 'Срок истёк'
};

function dnsTable(rows, caption) {
  const container = element('div', undefined, 'geo-table');
  const table = element('table');
  table.createCaption().textContent = caption;
  const header = table.createTHead().insertRow();
  for (const title of ['Тип', 'Имя', 'Значение', 'TTL']) {
    const cell = element('th', title);
    cell.scope = 'col';
    header.append(cell);
  }
  const body = table.createTBody();
  for (const {type, name, priority, content, proxied, ttl} of rows) {
    const row = body.insertRow();
    const value = [priority, content, proxied ? '(прокси)' : null].filter((part) => part != null).join(' ');
    for (const text of [type, name, value, ttl ?? '—']) row.insertCell().textContent = text;
  }
  container.append(table);
  return container;
}

function dnsBackup(plan) {
  const save = element('button', 'Скачать снимок DNS');
  save.onclick = () => {
    const {zone, zone_id, name, created, before} = plan;
    const file = new Blob([JSON.stringify({zone, zone_id, name, created, records: before}, null, 2)],
      {type: 'application/json'});
    const url = URL.createObjectURL(file);
    const link = element('a');
    link.href = url;
    link.download = 'dns-' + plan.id + '.json';
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  };
  return save;
}

$('dns-manager').onclick = action(async () => {
  await save();
  const project = state.project;
  if (!project) return;
  const domain = project.base ? new URL(project.base).hostname : '';
  const input = (value = '') => Object.assign(element('input'), {value});
  const select = (entries) => {
    const control = element('select');
    control.replaceChildren(...entries.map(([value, label]) => new Option(label, value)));
    return control;
  };
  const field = (text, control) => {
    const label = element('label', text);
    label.append(control);
    control.setAttribute('aria-label', text);
    return label;
  };
  const checkField = (text, control) => {
    const label = field(text, control);
    label.className = 'link-selection';
    label.replaceChildren(control, element('span', text));
    return label;
  };
  const fields = (...children) => {
    const group = element('div', undefined, 'geo-fields');
    group.append(...children);
    return group;
  };

  const name = input(domain);
  const expectedType = select([['', 'Только просмотр'], ...dnsTypes.slice(0, 3).map((type) => [type, type])]);
  const expected = input();
  const lookup = element('button', 'Проверить публичный DNS', 'primary');
  const status = element('p');
  status.setAttribute('role', 'status');
  const results = element('div');
  const checked = element('details');
  checked.open = true;
  checked.append(element('summary', 'Публичные записи'), fields(field('Имя для проверки', name),
    field('Тип ожидаемой записи', expectedType), field('Ожидаемый IP или CNAME', expected), lookup), status, results);
  expected.disabled = true;
  expectedType.onchange = () => { expected.disabled = !expectedType.value; };
  lookup.onclick = async () => {
    lookup.disabled = true;
    results.replaceChildren();
    status.textContent = 'Запрашиваем DNS через Cloudflare 1.1.1.1…';
    try {
      const report = await api('dns/inspect', {id: project.id, name: name.value, expected_type: expectedType.value,
        expected: expected.value});
      const connections = {address: 'Найден публичный ответ A или AAAA.', no_address: 'Ответы A и AAAA отсутствуют.',
        unknown: 'Доступность адреса через DNS не подтверждена.'};
      const verdicts = {match: 'Ожидаемая запись найдена.', different: 'DNS отличается от заданного значения.',
        unknown: 'Нельзя сравнить значение по полученному ответу.'};
      const states = {not_found: 'Имя отсутствует (NXDOMAIN)', unavailable: 'Резолвер недоступен',
        truncated: 'Ответ усечён', dns_error: 'Ошибка DNS'};
      status.textContent = report.name + ' · ' + connections[report.connection];
      if (report.comparison) results.append(element('p', report.comparison.type + ' · ' + report.comparison.expected
        + ' · ' + verdicts[report.comparison.state]));
      for (const check of report.checks) {
        const card = element('details');
        card.open = check.records.length > 0;
        const detail = check.state === 'ok' ? check.records.length + ' записей' : states[check.state];
        card.append(element('summary', [check.type, detail,
          ...(check.authenticated ? ['DNSSEC подтверждён'] : [])].join(' · ')));
        if (check.records.length) card.append(dnsTable(check.records, 'Ответ для ' + check.type));
        if (check.state === 'dns_error') card.append(element('p', 'Код DNS: ' + check.code));
        results.append(card);
      }
    } catch (error) { status.textContent = error.message; }
    finally { lookup.disabled = false; }
  };

  const zone = input();
  const zoneId = input();
  zoneId.maxLength = 32;
  const owner = input(domain);
  const token = input();
  token.type = 'password';
  token.autocomplete = 'off';
  const load = element('button', 'Загрузить записи Cloudflare');
  const cloudStatus = element('p');
  cloudStatus.setAttribute('role', 'status');
  const cloudRecords = element('div');
  const changes = element('div');
  const planPanel = element('div');
  const history = element('div', undefined, 'deployments');
  const journal = element('details');
  let editGeneration = 0;
  journal.append(element('summary', 'История изменений DNS'), history);
  const scope = () => ({id: project.id, zone: zone.value, zone_id: zoneId.value.trim(),
    name: owner.value, token: token.value.trim()});

  async function refreshHistory() {
    const entries = await api('dns/history/' + project.id);
    history.replaceChildren(...entries.map((entry) => {
      const row = element('details');
      row.append(element('summary', [entry.name, dnsPlanActions[entry.operation], dnsPlanStates[entry.state],
        new Date(entry.created).toLocaleString('ru')].join(' · ')));
      if (entry.detail) row.append(element('p', entry.detail));
      row.append(dnsBackup(entry));
      return row;
    }));
    if (!entries.length) history.append(element('p', 'Изменений DNS пока нет.'));
  }

  function showPlan(plan) {
    const approve = element('input');
    approve.type = 'checkbox';
    const label = checkField('Подтверждаю изменение DNS для ' + plan.name, approve);
    const submit = element('button', 'Применить изменение DNS', 'primary');
    submit.disabled = true;
    approve.onchange = () => { submit.disabled = !approve.checked; };
    const change = Object.keys(plan.proposal).length
      ? element('pre', JSON.stringify(plan.proposal, null, 2), 'dns-proposal')
      : element('p', 'Запись будет удалена.');
    const before = plan.before.find((row) => row.id === plan.record_id);
    planPanel.replaceChildren(element('h3', [dnsPlanActions[plan.operation], plan.name, plan.zone].join(' · ')),
      before ? dnsTable([before], 'Предыдущая запись') : element('p', 'Новая запись.'),
      change, dnsBackup(plan), label, submit);
    submit.onclick = async () => {
      submit.disabled = approve.disabled = true;
      cloudStatus.textContent = 'Повторно сверяем записи и применяем подтверждённое изменение…';
      try {
        const result = await api('dns/apply', {id: project.id, plan: plan.id, confirmed: true, token: token.value.trim()});
        planPanel.replaceChildren();
        cloudStatus.textContent = result.detail || dnsPlanStates[result.state];
        await refreshHistory();
        if (result.state === 'applied') {
          changes.replaceChildren();
          cloudRecords.replaceChildren(element('p', 'Загрузите записи Cloudflare для сверки состояния.'));
        }
      } catch (error) { cloudStatus.textContent = error.message; }
    };
  }

  function editRecords(rows) {
    const available = rows.filter((row) => dnsTypes.includes(row.type));
    const operation = select(Object.entries(dnsPlanActions));
    const record = select(available.map((row) => [row.id, row.type + ' · ' + row.content]));
    const type = select(dnsTypes.map((kind) => [kind, kind]));
    const content = input();
    content.maxLength = 4096;
    const ttl = input('1');
    ttl.type = 'number';
    const proxied = input();
    proxied.type = 'checkbox';
    const priority = input('10');
    priority.type = 'number';
    const prepare = element('button', 'Подготовить изменение DNS');
    const recordField = field('Существующая запись', record);
    const contentField = field('Значение записи', content);
    const ttlField = field('TTL записи, 1 для авто', ttl);
    const proxyField = checkField('Проксировать запись', proxied);
    const priorityField = field('Приоритет MX', priority);
    function format() {
      const selected = available.find((row) => row.id === record.value);
      const create = operation.value === 'create';
      const remove = operation.value === 'delete';
      if (!create && selected) type.value = selected.type;
      type.disabled = !create;
      recordField.hidden = create;
      contentField.hidden = ttlField.hidden = remove;
      proxyField.hidden = remove || !dnsTypes.slice(0, 3).includes(type.value);
      priorityField.hidden = remove || type.value !== 'MX';
      prepare.disabled = !create && !selected;
    }
    function selectRecord() {
      const selected = operation.value === 'create' ? undefined : available.find((row) => row.id === record.value);
      content.value = selected?.content || '';
      ttl.value = selected?.ttl ?? '1';
      priority.value = selected?.priority ?? '10';
      proxied.checked = selected?.proxied === true;
      format();
    }
    operation.onchange = record.onchange = selectRecord;
    type.onchange = format;
    proxied.onchange = () => { if (proxied.checked) ttl.value = '1'; };
    changes.replaceChildren(fields(field('Действие DNS', operation), recordField, field('Тип записи Cloudflare', type),
      contentField, ttlField, proxyField, priorityField, prepare));
    selectRecord();
    changes.oninput = () => { editGeneration++; planPanel.replaceChildren(); };
    prepare.onclick = async () => {
      prepare.disabled = true;
      planPanel.replaceChildren();
      cloudStatus.textContent = 'Сохраняем снимок записей перед подтверждением…';
      const generation = ++editGeneration;
      try {
        const plan = await api('dns/prepare', {...scope(), revision: project.revision, operation: operation.value,
          record_id: record.value, type: type.value, content: content.value, ttl: ttl.valueAsNumber,
          proxied: !proxyField.hidden && proxied.checked, priority: priority.valueAsNumber});
        await refreshHistory();
        if (generation !== editGeneration || !prepare.isConnected) return;
        showPlan(plan);
        cloudStatus.textContent = 'Проверьте план изменения.';
      } catch (error) { cloudStatus.textContent = error.message; }
      finally { format(); }
    };
  }

  const cloud = element('details');
  cloud.append(element('summary', 'Зона Cloudflare'), element('p', 'Укажите существующую зону и нужное имя. Для просмотра нужны Zone Read и DNS Read, для изменений нужны Zone Read и DNS Write.'),
    fields(field('Имя зоны Cloudflare', zone), field('Zone ID Cloudflare', zoneId), field('Имя записи в зоне', owner),
      field('API Token для DNS', token), load), cloudStatus, cloudRecords, changes, planPanel);
  for (const control of [zone, zoneId, owner, token]) {
    control.oninput = () => {
      editGeneration++;
      cloudRecords.replaceChildren();
      changes.replaceChildren();
      planPanel.replaceChildren();
    };
  }
  load.onclick = async () => {
    load.disabled = true;
    cloudRecords.replaceChildren();
    changes.replaceChildren();
    planPanel.replaceChildren();
    cloudStatus.textContent = 'Читаем выбранную зону Cloudflare…';
    const request = scope();
    try {
      const result = await api('dns/cloudflare', request);
      if (JSON.stringify(request) !== JSON.stringify(scope())) return;
      cloudRecords.replaceChildren(result.records.length ? dnsTable(result.records, 'Записи в зоне Cloudflare')
        : element('p', 'Для этого имени нет записей.'));
      editRecords(result.records);
      cloudStatus.textContent = result.name;
    } catch (error) { cloudStatus.textContent = error.message; }
    finally { load.disabled = false; }
  };
  dialog('DNS домена', [checked, cloud, journal]);
  const root = $('dialog');
  root.classList.add('geo-dialog');
  root.addEventListener('close', () => root.classList.remove('geo-dialog'), {once: true});
  await refreshHistory();
});
