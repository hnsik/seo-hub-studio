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
        ? {names: listed, account: account.value.trim(), token: token.value.trim()} : {names: listed};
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
  historicalName.oninput = () => {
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
      const result = await api('domain-archive/history', {name});
      if (historicalName.value !== name) return;
      savedArchive = result;
      dates.replaceChildren(...result.captures.map((row) => new Option(new Date(row.at).toLocaleDateString('ru'), row.timestamp)));
      dates.disabled = analyze.disabled = result.captures.length === 0;
      const states = {found: 'Снимков: ' + result.captures.length, empty: 'Подходящих снимков нет', unavailable: 'Архив недоступен'};
      archiveStatus.textContent = states[result.status];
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
