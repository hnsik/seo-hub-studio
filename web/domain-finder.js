'use strict';

$('domain-finder').onclick = () => {
  const phrase = element('input');
  phrase.maxLength = 100;
  phrase.placeholder = 'Название сайта';
  const endings = ['.com', '.net', '.org', '.co', '.io', '.de', '.ru', '.рф', '.co.uk', '.vercel.app', '.pages.dev'];
  const zones = element('fieldset', undefined, 'finder-zones');
  zones.append(element('legend', 'Доменные зоны и адреса площадок'));
  const choices = endings.map((ending, index) => {
    const input = element('input');
    input.type = 'checkbox';
    input.checked = index < 3;
    const label = element('label');
    label.append(input, element('span', ending));
    zones.append(label);
    return [ending, input];
  });
  const names = element('textarea');
  names.rows = 6;
  names.maxLength = 5200;
  names.placeholder = 'example.org';
  const generate = element('button', 'Сформировать варианты');
  const publicCheck = element('button', 'Проверить RDAP и адреса площадок', 'primary');
  const variants = element('p');
  const status = element('p');
  status.setAttribute('role', 'status');
  const output = element('div', undefined, 'geo-table');
  const account = element('input');
  account.maxLength = 32;
  const token = element('input');
  token.type = 'password';
  token.autocomplete = 'off';
  const registrarCheck = element('button', 'Проверить доступность у регистратора');
  const registrar = element('details');
  const states = {
    registered: 'Регистрация найдена в RDAP', not_found: 'Запись RDAP не найдена. Требуется ответ регистратора',
    unsupported: 'Зона без HTTPS RDAP в списке IANA', responding: 'Площадка вернула ответ страницы',
    protected: 'Площадка запросила авторизацию', page_missing: 'Страница не найдена. Доступность имени неизвестна',
    available: 'Доступен по ответу регистратора', domain_unavailable: 'Недоступен у регистратора',
    domain_premium: 'Премиальное имя', extension_not_supported: 'Зона не поддерживается регистратором',
    extension_not_supported_via_api: 'Зона доступна через панель регистратора', extension_disallows_registration: 'Регистрация в зоне закрыта',
    not_registrable: 'Регистратор не подтвердил доступность', unavailable: 'Проверяемый ответ не получен'
  };

  function field(title, control) {
    const label = element('label', title);
    control.setAttribute('aria-label', title);
    label.append(control);
    return label;
  }

  function render(report) {
    const table = element('table');
    table.createCaption().textContent = 'Результаты проверки доменов';
    const header = table.createTHead().insertRow();
    for (const title of ['Имя', 'Источник', 'Результат', 'Сведения']) {
      const cell = element('th', title);
      cell.scope = 'col';
      header.append(cell);
    }
    const body = table.createTBody();
    for (const row of report.rows) {
      const line = body.insertRow();
      line.insertCell().textContent = row.name;
      const source = line.insertCell();
      if (row.source) {
        const link = element('a', row.provider);
        link.href = row.source;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        source.append(link);
      } else source.textContent = row.provider;
      line.insertCell().textContent = states[row.state];
      const details = [row.http ? 'HTTP ' + row.http : '', row.registrar,
        row.registered ? 'Зарегистрирован ' + new Date(row.registered).toLocaleDateString('ru') : '',
        row.expiration ? 'Срок до ' + new Date(row.expiration).toLocaleDateString('ru') : ''];
      if (row.price?.registration_cost) details.push('Регистрация ' + row.price.registration_cost + ' ' + row.price.currency);
      if (row.price?.renewal_cost) details.push('Продление ' + row.price.renewal_cost + ' ' + row.price.currency);
      line.insertCell().textContent = details.filter(Boolean).join(' · ') || '—';
    }
    output.replaceChildren(table);
  }

  generate.onclick = async () => {
    generate.disabled = publicCheck.disabled = registrarCheck.disabled = true;
    try {
      const options = choices.filter(([, input]) => input.checked).map(([ending]) => ending);
      const result = await api('domain-finder/generate', {phrase: phrase.value, endings: options});
      names.value = result.map((row) => row.label).join('\n');
      variants.textContent = 'Вариантов: ' + result.length;
      output.replaceChildren();
    } catch (error) { status.textContent = error.message; }
    finally { generate.disabled = publicCheck.disabled = registrarCheck.disabled = false; }
  };
  async function check(withRegistrar) {
    publicCheck.disabled = registrarCheck.disabled = generate.disabled = true;
    output.replaceChildren();
    status.textContent = 'Запрашиваем сведения…';
    try {
      const listed = names.value.split(/\r?\n/).map((value) => value.trim()).filter(Boolean);
      const request = withRegistrar
        ? {names: listed, account: account.value.trim(), token: token.value.trim()} : {names: listed, id: projectId};
      const report = await api('domain-finder/' + (withRegistrar ? 'registrar' : 'check'), request);
      render(report);
      status.textContent = 'Проверено ' + new Date(report.checked).toLocaleString('ru');
    } catch (error) { status.textContent = error.message; }
    finally { publicCheck.disabled = registrarCheck.disabled = generate.disabled = false; }
  }
  publicCheck.onclick = () => check(false);
  registrarCheck.onclick = () => check(true);
  const credentials = element('div', undefined, 'geo-fields');
  credentials.append(field('Account ID регистратора', account), field('API Token Registrar Write', token), registrarCheck);
  registrar.append(element('summary', 'Cloudflare Registrar'),
    element('p', 'Проверка доступности и цен у регистратора для собственных доменных имён.'), credentials);
  const archive = element('details');
  const historicalName = element('input');
  historicalName.placeholder = 'example.org';
  historicalName.maxLength = 254;
  const loadArchive = element('button', 'Получить историю Wayback');
  const archiveStatus = element('p');
  archiveStatus.setAttribute('role', 'status');
  const dates = element('select');
  const analyze = element('button', 'Изучить снимок');
  const snapshot = element('div');
  const trademark = element('a', 'Поиск по базе товарных знаков WIPO');
  trademark.href = 'https://www.wipo.int/en/web/global-brand-database/index';
  trademark.target = '_blank';
  trademark.rel = 'noopener noreferrer';
  let savedArchive;
  const projectId = state.project?.id;
  dates.disabled = analyze.disabled = true;
  archive.append(element('summary', 'История домена'), field('Домен для истории', historicalName),
    loadArchive, archiveStatus, field('Снимок от', dates), analyze, snapshot, trademark);
  const timeline = element('details', undefined, 'study-options');
  const known = element('select');
  const brands = element('textarea');
  brands.rows = 3;
  brands.maxLength = 10000;
  brands.placeholder = 'По одному названию на строку';
  const review = element('button', 'Собрать отчёт по домену');
  const collect = element('button', 'Изучить следующие снимки');
  const stop = element('button', 'Остановить');
  const controls = element('div', undefined, 'segments');
  const results = element('div');
  const progress = element('p');
  progress.setAttribute('aria-live', 'polite');
  controls.append(review, collect, stop);
  let sequence = 0, paused = false, running = false, pending = [];
  stop.disabled = collect.disabled = true;
  timeline.append(element('summary', 'Сравнение по годам'), field('Домены в этом проекте', known),
    field('Названия для сверки с доменом', brands),
    element('small', 'Список сопоставляется локально и не сохраняется. Совпадения частей имени требуют проверки в реестрах товарных знаков.'),
    controls, progress, results);
  if (projectId) archive.append(timeline);
  async function refreshNames() {
    if (!projectId) return;
    const rows = await api('domain-archive/names', {id: projectId});
    const previous = known.value;
    known.replaceChildren(new Option('Указать домен выше', ''), ...rows.map(name => new Option(name, name)));
    if (rows.includes(previous)) known.value = previous;
  }
  timeline.ontoggle = () => {
    if (!timeline.open) return;
    refreshNames().catch(error => { progress.textContent = error.message; });
    if (historicalName.value.trim()) review.click();
  };
  function resetTimeline() {
    sequence++;
    paused = true;
    results.replaceChildren();
    progress.textContent = '';
    pending = [];
    collect.disabled = true;
    known.value = '';
  }
  known.onchange = () => {
    if (!known.value) return;
    const name = known.value;
    historicalName.value = name;
    historicalName.oninput();
    known.value = name;
    review.click();
  };
  function comparison(data) {
    const content = element('div', undefined, 'serp-detail');
    const registration = data.registration;
    content.append(element('h3', data.name));
    if (registration) {
      const item = registration.value;
      content.append(element('p', 'Последняя проверка · ' + registration.attempted + ' · ' + (states[registration.status] || registration.status)));
      if (item) content.append(element('p', [item.provider, registration.observed, item.registrar,
        item.registered && 'Регистрация ' + item.registered, item.expiration && 'Срок до ' + item.expiration,
        item.http && 'HTTP ' + item.http, item.source].filter(Boolean).join(' · ')));
    } else content.append(element('p', 'Для данных регистрации проверьте этот домен на панели RDAP выше.'));
    if (data.index) content.append(element('p', 'Индекс Wayback · ' + data.index.attempted + ' · ' +
      ({found:'получен', empty:'нет записей', unavailable:'недоступен'}[data.index.status] || 'нет данных')));
    if (data.index?.status === 'unavailable' && data.index.observed) {
      content.append(element('p', 'Показаны прошлые данные индекса от ' + data.index.observed));
    }
    if (data.gaps.length) content.append(element('p', 'Промежутки без сведений · ' +
      data.gaps.map(g => g.start === g.end ? g.start : g.start + '–' + g.end).join(', ')));
    content.append(element('small', 'Показаны только доступные записи. Пробел в архиве не подтверждает отсутствие сайта. Истечение регистрации не гарантирует доступность домена.'));
    if (data.backlinks.count) {
      content.append(element('p', 'Входящие ссылки · ' + data.backlinks.count));
      for (const row of data.backlinks.sources) {
        content.append(element('small', [row.day, row.provider, row.scope, row.count].join(' · ')));
      }
    }
    for (const item of data.matches) content.append(element('p',
      (item.kind === 'exact' ? 'Совпало имя' : 'Совпала часть имени') + ' · ' + item.mark + ' · ' + item.label, 'warn'));
    if (brands.value.trim() && !data.matches.length) content.append(element('p', 'Совпадений по списку нет. Проверьте сходные обозначения и права в выбранных странах.'));
    const headers = ['Снимок UTC', 'Получено UTC', 'Статус', 'Заголовок', 'Тематика', 'Исходящих ссылок',
      'Домены ссылок', 'Изменения', 'Наблюдения', 'Источник'];
    const lines = [['Домен', ...headers]];
    const table = element('table');
    const head = table.createTHead().insertRow();
    for (const title of headers.slice(0, -1)) head.append(element('th', title));
    const body = table.createTBody();
    for (const row of data.rows) {
      const {entry, change} = row;
      const value = entry?.value;
      const observations = [...(value?.observations || [])];
      const updates = [];
      if (change) {
        updates.push('С ' + change.previous.slice(0,10));
        if (change.title_changed) updates.push('Изменён Title');
        if (change.changed_topic) observations.push('Списки тематических слов не пересекаются. Проверьте смену тематики.');
        for (const [key, label] of [['new_terms','Новые слова'],['absent_terms','Слова вне списка'],
          ['new_hosts','Новые домены'],['absent_hosts','Домены вне списка']]) {
          if (change[key].length) updates.push(label + ' · ' + change[key].join(', '));
        }
        if (change.link_change) updates.push('Изменение числа ссылок · ' + change.link_change);
      }
      const state = !entry ? 'Не изучен' : entry.status === 'found' ? 'Изучен' :
        (value ? 'Сохранён предыдущий результат' : 'Недоступен');
      const line = [row.at, entry?.observed, state, value?.title, value?.terms.join(', '), value?.outbound,
        value?.link_hosts.map(item => item.host + ' (' + item.count + ')').join(', '),
        updates.join(' · '), observations.join(' · '), value?.source || row.capture?.url];
      lines.push([data.name, ...line]);
      const tr = body.insertRow();
      const link = element('a', row.at.slice(0,10));
      link.href = line.at(-1);
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      tr.insertCell().append(link);
      for (const cell of line.slice(1,-1)) tr.insertCell().textContent = cell === '' ? '—' : (cell ?? '—');
    }
    if (data.rows.length) {
      const area = element('div', undefined, 'geo-table');
      area.append(table);
      content.append(studyCSV('Скачать историю домена CSV', 'domain-history.csv', lines), area,
        element('small', 'Сравниваются соседние доступные снимки. Для тем и доменов используются списки до 12 позиций. Наблюдения требуют ручной проверки.'));
    }
    results.replaceChildren(content);
    pending = data.rows.filter(row => row.capture && !row.entry?.value).reverse()
      .sort((a, b) => (a.entry?.attempted || '').localeCompare(b.entry?.attempted || '')).slice(0, 10).map(row => row.capture);
    progress.textContent = 'Дат в истории · ' + data.rows.length + ' · изучено · ' +
      data.rows.filter(row => row.entry?.value).length + ' · в следующей группе · ' + pending.length;
    collect.disabled = running || !pending.length;
  }
  async function loadTimeline() {
    const turn = ++sequence;
    const data = await api('domain-archive/timeline', {id: projectId, name: historicalName.value, marks: brands.value});
    if (turn === sequence) comparison(data);
  }
  review.onclick = () => loadTimeline().catch(error => { progress.textContent = error.message; });
  function toggleBatch(value) {
    running = value;
    for (const field of [known, review, historicalName, brands, loadArchive]) field.disabled = value;
    dates.disabled = analyze.disabled = value || !savedArchive?.captures.length;
    collect.disabled = value || !pending.length;
    stop.disabled = !value;
  }
  stop.onclick = () => { paused = true; stop.disabled = true; };
  collect.onclick = async () => {
    if (running || !pending.length || !confirm('Запросить из Wayback снимки для ' + historicalName.value + ' · ' + pending.length + '?')) return;
    paused = false;
    toggleBatch(true);
    try {
      for (const row of pending) {
        if (paused || !timeline.isConnected || !$('dialog').open) break;
        progress.textContent = 'Проверяем снимок от ' + row.at.slice(0,10);
        await api('domain-archive/analyze', {id: projectId, name: historicalName.value,
          original: row.original, timestamp: row.timestamp});
      }
      await loadTimeline();
    } catch (error) { progress.textContent = error.message; }
    finally { toggleBatch(false); }
  };
  $('dialog').addEventListener('close', () => { paused = true; sequence++; }, {once: true});
  historicalName.oninput = () => {
    resetTimeline();
    savedArchive = null;
    dates.replaceChildren();
    dates.disabled = analyze.disabled = true;
    snapshot.replaceChildren();
  };
  loadArchive.onclick = async () => {
    const name = historicalName.value;
    historicalName.oninput();
    loadArchive.disabled = true;
    archiveStatus.textContent = 'Запрашиваем архивные записи…';
    try {
      const result = await api('domain-archive/history', {name, id: projectId});
      if (historicalName.value !== name) return;
      savedArchive = result;
      dates.replaceChildren(...result.captures.map((row) => new Option(new Date(row.at).toLocaleDateString('ru'), row.timestamp)));
      dates.disabled = analyze.disabled = result.captures.length === 0;
      const states = {found: 'Снимков: ' + result.captures.length, empty: 'Подходящих снимков нет', unavailable: 'Архив недоступен'};
      archiveStatus.textContent = states[result.status];
      if (timeline.open) await loadTimeline();
    } catch (error) { archiveStatus.textContent = error.message; }
    finally { loadArchive.disabled = false; }
  };
  analyze.onclick = async () => {
    const source = savedArchive;
    const entry = source?.captures.find((row) => row.timestamp === dates.value);
    if (!entry) return;
    dates.disabled = analyze.disabled = true;
    snapshot.replaceChildren();
    archiveStatus.textContent = 'Читаем историческую главную страницу…';
    try {
      const report = await api('domain-archive/analyze', {id: projectId, name: source.name,
        original: entry.original, timestamp: entry.timestamp});
      if (savedArchive !== source) return;
      if (timeline.open) await loadTimeline();
      if (savedArchive !== source) return;
      const link = element('a', 'Открыть снимок Wayback');
      link.href = report.source;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      snapshot.append(link);
      if (report.backlinks?.count) {
        snapshot.append(element('p', 'Входящие ссылки из отчётов проекта · ' + report.backlinks.count));
        for (const row of report.backlinks.sources) {
          snapshot.append(element('p', [row.provider, row.scope, row.day, row.count].join(' · ')));
        }
      }
      if (report.status !== 'found') {
        archiveStatus.textContent = 'Содержимое снимка недоступно.';
        return;
      }
      if (report.title) snapshot.append(element('h3', report.title));
      if (report.description) snapshot.append(element('p', report.description));
      if (report.headings.length) snapshot.append(element('p', 'Заголовки · ' + report.headings.map((row) => row.text).join(' · ')));
      if (report.terms.length) snapshot.append(element('p', 'Тематические слова · ' + report.terms.join(', ')));
      snapshot.append(element('p', 'Исходящие ссылки в HTML · ' + report.outbound));
      if (report.link_hosts.length) snapshot.append(element('p', report.link_hosts.map((row) => row.host + ' (' + row.count + ')').join(' · ')));
      for (const observation of report.observations) snapshot.append(element('p', observation, 'warn'));
      archiveStatus.textContent = 'Снимок обработан.';
    } catch (error) { archiveStatus.textContent = error.message; }
    finally { if (savedArchive === source) dates.disabled = analyze.disabled = false; }
  };
  dialog('Поиск домена', [field('Название для вариантов', phrase), zones, generate, variants,
    field('Доменные имена, по одному на строку', names), publicCheck, registrar, status, output, archive]);
  const root = $('dialog');
  root.classList.add('geo-dialog');
  root.addEventListener('close', () => root.classList.remove('geo-dialog'), {once: true});
};
