'use strict';

function studyCSV(caption, filename, rows) {
  const button = element('button', caption);
  button.onclick = () => {
    const quote = value => {
      const text = String(value ?? '');
      const safe = /^[=+@-]/.test(text.trimStart()) ? "'" + text : text;
      return '"' + safe.replaceAll('"', '""') + '"';
    };
    const lines = rows.map(row => row.map(quote).join(','));
    const link = element('a');
    link.href = URL.createObjectURL(new Blob(['\uFEFF', lines.join('\r\n')], {type: 'text/csv;charset=utf-8'}));
    link.download = filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  };
  return button;
}

$('competitors').onclick = action(() => competitorPanel());

async function competitorPanel(fromSerp = null) {
  await save();
  const project = state.project;
  const slug = state.slug;
  if (!project) return;
  const input = element('input');
  input.type = 'url';
  input.placeholder = 'https://example.com/article';
  const inputLabel = element('label', 'Публичный URL для сравнения');
  inputLabel.append(input);
  const scan = element('button', 'Сравнить', 'primary');
  const history = element('button', 'История URL');
  const file = element('input');
  file.type = 'file';
  file.accept = '.html,.htm,text/html';
  const fileLabel = element('label', 'Сохранённый HTML в UTF-8');
  fileLabel.append(file);
  const compareFile = element('button', 'Сравнить файл');
  const controls = element('div', undefined, 'segments');
  const references = element('button', 'Сводка референсов');
  const analyze = element('button', 'Анализ референсов');
  analyze.onclick = () => patterns('url', current?.id || null).catch(fail);
  controls.append(scan, compareFile, history, references, analyze);
  const summary = element('p');
  summary.setAttribute('role', 'status');
  const display = element('div', undefined, 'geo-table');

  const options = element('details', undefined, 'study-options');
  const siteFiles = element('input'), rdap = element('input'), width = element('select');
  const styles = element('input');
  siteFiles.type = rdap.type = styles.type = 'checkbox';
  for (const size of [0, 390, 768, 1366]) width.add(new Option(size ? size + ' px' : 'Без изображения', size));
  function field(title, control) {
    const label = element('label', title);
    label.append(control);
    return label;
  }
  function settings() {
    return {site_files: siteFiles.checked, rdap: rdap.checked, width: Number(width.value),
      styles: Number(width.value) > 0 && styles.checked};
  }
  const selectOptions = element('div', undefined, 'geo-fields');
  selectOptions.append(field('Снимок первого экрана', width), field('robots.txt и sitemap.xml', siteFiles),
    field('Регистрация домена через RDAP', rdap), field('Загрузить CSS этого сайта', styles));
  options.append(element('summary', 'Снимок экрана и дополнительные проверки'), selectOptions,
    element('small', 'При выборе ширины измеряются три макета без скриптов и сетевых изображений. CSS по ссылкам загружается только при включённой опции с того же сайта. Для URL можно отдельно запросить два файла на конечном сайте и передать имя хоста службе RDAP. Для HTML-файла сеть отключена.'));

  const frameIssues = {
    busy: 'Другой захват ещё выполняется. Дождитесь его завершения.',
    browser: 'Не найден браузер. Установите Edge или Chrome.',
    document: 'Не удалось подготовить безопасную копию HTML.',
    startup: 'Не удалось запустить изолированный браузер.',
    capture: 'Браузер прервал захват документа.',
    format: 'Браузер вернул неполный PNG.',
    measurement: 'Не удалось измерить вёрстку.',
    timeout: 'Браузер не ответил вовремя.'
  };

  function tableOf(headers, values) {
    const table = element('table');
    const header = table.createTHead().insertRow();
    for (const label of headers) header.append(element('th', label));
    const body = table.createTBody();
    for (const line of values) {
      const tr = body.insertRow();
      for (const cell of line) tr.insertCell().textContent = metric(cell);
    }
    return table;
  }

  function responsiveReport(item) {
    const image = item.image;
    if (image?.measurement_error) display.append(element('p', frameIssues[image.measurement_error]));
    if (!image?.profiles?.length) return;
    const box = element('details', undefined, 'study-options');
    box.append(element('summary', 'Проверка вёрстки · 3 ширины'));
    const labels = ['Ширина', 'Переполнение, px', 'Тексты < 14 px', 'Цели < 44 px', 'Перекрыты', 'Широкие изображения',
      'Заголовки', 'Скрытые заголовки', 'H1, px'];
    const values = image.profiles.map(row => [row.width, row.overflow, row.small, row.small_targets,
      row.covered, row.wide_images, row.visible_headings, row.hidden_headings, row.title_size]);
    const reasons = {text: 'Мелкий текст', target: 'Небольшая цель', covered: 'Закрыт центр элемента', image: 'Широкое изображение'};
    const lines = element('ul');
    for (const row of image.profiles) {
      for (const item of row.examples) {
        lines.append(element('li', row.width + ' px · ' + reasons[item.kind] + ' · ' + item.tag +
          (item.kind === 'covered' ? '' : ' · ' + item.value + ' px') + ' · x ' + item.x + ', y ' + item.y));
      }
      if (row.truncated) lines.append(element('li', row.width + ' px · проверены первые 1 600 элементов.'));
    }
    const csv = [labels, ...values].map(line => [item.public.address, item.created, ...line]);
    csv[0][0] = 'URL';
    csv[0][1] = 'Снимок UTC';
    box.append(tableOf(labels, values),
      element('p', 'Загружено таблиц CSS с сайта · ' + image.loaded + '. Пропущено стилей · ' + image.skipped +
        '. Попыток захвата · ' + image.attempts + '.'),
      element('small', 'Проверка статической копии. Цели измерены по короткой стороне, перекрытия — по центру на первом экране. Пороги помогают отобрать элементы для ручной проверки. До 12 примеров на ширину.'),
      lines, studyCSV('Скачать замеры CSV', 'layout.csv', csv));
    display.append(box);
  }

  function pathChecks(data) {
    const details = element('details', undefined, 'study-options');
    const picker = element('select');
    for (const path of data.pages.removed) picker.add(new Option(path, path));
    const button = element('button', 'Проверить выбранный путь');
    const output = element('div');
    const states = {available: 'Доступна', missing: 'Страница не найдена', restricted: 'Доступ ограничен',
      redirected: 'Переадресация', unknown: 'Статус не установлен'};
    const checks = new Map((data.checks || []).map(row => [row.path, row]));
    function render() {
      const rows = [...checks.values()].map(row => [row.path, states[row.state], row.codes.join(' → '), row.checked]);
      const headers = ['Путь', 'Результат', 'HTTP', 'Время UTC'];
      output.replaceChildren();
      if (rows.length) output.append(tableOf(headers, rows), studyCSV('Скачать проверки путей CSV', 'paths.csv',
        [['Сайт', ...headers], ...rows.map(line => [data.after.public.address, ...line])]));
    }
    render();
    button.onclick = async () => {
      const path = picker.value;
      if (!confirm('Проверить адрес ' + new URL(data.after.public.address).origin + path + ' по сети?')) return;
      button.disabled = true;
      try {
        const row = await call('check-path', {before: data.before.snapshot, after: data.after.snapshot, path, confirmed: true});
        checks.set(row.path, row);
        render();
      } catch (error) { fail(error); }
      finally { button.disabled = false; }
    };
    details.append(element('summary', 'Доступность исчезнувших путей'), field('Путь из предыдущей карты', picker), button,
      element('small', 'Проверяется текущий HTTP-ответ. Перенаправления на другой сайт не выполняются.'), output);
    display.append(details);
  }

  async function patterns(scope, study = null) {
    const response = await call('patterns', {source: scope, study});
    const {rows, summary: totals} = response;
    display.replaceChildren();
    const choose = element('div', undefined, 'segments');
    for (const [key, label] of [['url', 'Последние URL'], ['html', 'Файлы HTML'], ['study', 'Текущее исследование']]) {
      if (key === 'study' && !current) continue;
      const button = element('button', label);
      button.disabled = key === (study ? 'study' : scope);
      button.onclick = () => patterns(key === 'study' ? 'url' : key, key === 'study' ? current.id : null).catch(fail);
      choose.append(button);
    }
    display.append(choose);
    summary.textContent = 'Страниц в сравнении · ' + totals.total + ' · замеров на 390 px · ' + totals.measured +
      ' · переполнение · ' + totals.overflow + ' · медиана числа слов · ' + metric(totals.median_words);
    if (study) display.append(element('p', 'Не завершено · ' + response.waiting.length + ' · ошибок · ' +
      response.failed.length + ' · подробные данные вне истории · ' + response.expired.length));
    if (!rows.length) {
      display.append(element('p', 'Для выбранного источника нет снимков. Сохраните сравнение или откройте другое исследование.'));
      return;
    }
    const summaryRows = element('div', undefined, 'reference-groups');
    for (const [key, label] of [['blocks', 'Повторяющиеся элементы'], ['fonts', 'Шрифты'], ['backgrounds', 'Фон страницы'], ['hosting', 'Платформа по домену']]) {
      const list = element('section');
      list.append(element('strong', label));
      const entries = Object.entries(totals[key]).filter(([, total]) => key !== 'blocks' || total > 1)
        .sort((a,b) => b[1] - a[1]);
      if (!entries.length) list.append(element('p', 'Нет данных для сравнения'));
      for (const [value, number] of entries) {
        const row = element('div');
        row.append(element('span', value), element('b', number));
        list.append(row);
      }
      summaryRows.append(list);
    }
    display.append(summaryRows, element('small', 'Числа показывают количество страниц. Хостинг предполагается по домену. Признаки разметки не подтверждают позиции в выдаче. Прочерк означает отсутствие данных.'));
    const common = [['requested','Исходный URL'], ['created','Дата UTC']];
    const groups = {
      'Структура': [['order','Порядок блоков'],['paths','Другие пути'],['fragments','Якоря'],['internal','Внутренние ссылки'],
        ['external','Внешние ссылки'],['scripts','Скрипты'],['technology','Технологии'],['platform','Платформа']],
      'Оформление': [['font','Шрифт'],['color','Текст'],['background','Фон'],['title_size','H1 · 1366 px'],
        ['phone_title_size','H1 · 390 px'],['loaded','Загружено CSS'],['skipped','Пропущено CSS']],
      'Мобильная версия': [['viewport','Viewport'],['phone_overflow','Переполнение, px'],['phone_small','Мелкий текст'],
        ['phone_targets','Малые цели'],['phone_covered','Перекрытия'],['mobile_headings','Заголовки · 390 px'],
        ['desktop_headings','Заголовки · 1366 px']],
      'Содержание и SEO': [['address','Конечный URL'],['title','Title'],['description','Description'],['canonical','Canonical'],
        ['status','HTTP'],['language','Язык'],['alternates','Hreflang'],['structured','JSON-LD'],['h1','H1'],['h2','H2'],
        ['words','Слов'],['images','Изображения'],['missing_alt','Без alt'],['topics','Тем'],['missing','Тем нет у нас'],
        ['page','Наша страница'],['revision','Ревизия']]
    };
    const tabs = element('div', undefined, 'segments');
    const matrix = element('div');
    const lines = columns => rows.map(row => columns.map(([key]) => metric(key === 'order' ? row.order.join(' → ') : row[key])));
    function show(key) {
      const fields = [...common, ...groups[key]];
      const table = tableOf(fields.map(([,label]) => label), lines(fields));
      for (const [index,row] of rows.entries()) {
        const button = element('button', 'Открыть');
        button.onclick = () => { input.value = row.requested; openReport(row.snapshot); };
        table.tBodies[0].rows[index].cells[0].append(element('br'), button);
      }
      for (const tab of tabs.children) tab.disabled = tab.textContent === key;
      matrix.replaceChildren(table);
    }
    for (const key of Object.keys(groups)) {
      const tab = element('button', key);
      tab.onclick = () => show(key);
      tabs.append(tab);
    }
    const fields = [['source','Источник'], ...common, ...Object.values(groups).flat()];
    const csv = [fields.map(([,label]) => label), ...lines(fields)];
    display.append(tabs, matrix, studyCSV('Скачать сравнение референсов CSV', 'reference-analysis.csv', csv));
    show('Структура');
    display.scrollTop = 0;
  }

  function picture(item, caption) {
    const figure = element('figure');
    if (!item.image?.width) {
      if (item.image?.unavailable) figure.append(element('small', 'Снимок недоступен. ' +
        (frameIssues[item.image.reason] || 'Проверьте браузер и повторите попытку.') + ' Попыток · ' + metric(item.image.attempts)));
      return figure;
    }
    const img = element('img');
    img.src = '/api/competitors/image/' + item.snapshot + '?id=' + encodeURIComponent(project.id);
    img.alt = caption;
    const link = element('a', 'Скачать PNG');
    link.href = img.src;
    link.download = 'competitor-' + item.snapshot + '.png';
    figure.append(element('figcaption', caption + ' · ' + item.image.width + ' px · пропущено стилей ' + item.image.skipped), img, link);
    return figure;
  }

  function metric(value) {
    if (value === true) return 'Да';
    if (value === false) return 'Нет';
    return String(value ?? '') || '—';
  }

  function detailsOf(data) {
    const info = data.public;
    responsiveReport(data);
    if (data.image) display.append(picture(data, 'Статический HTML'));
    const details = element('details');
    details.append(element('summary', 'Проверки сайта, ссылки и изображения'));
    const list = element('ul');
    const add = text => list.append(element('li', text));
    if (info.download_ms != null) add('HTTP ' + metric(info.status) + ' · заголовки за ' + metric(info.headers_ms) +
      ' мс · HTML за ' + info.download_ms + ' мс · X-Robots-Tag ' + metric(info.x_robots));
    if (info.robots_file) add('robots.txt · HTTP ' + metric(info.robots_file.status) + ' · доступ для * — ' + metric(info.robots_file.allowed));
    if (info.sitemap) add('sitemap.xml · HTTP ' + metric(info.sitemap.status) + ' · ' + metric(info.sitemap.kind) + ' · записей ' + metric(info.sitemap.total));
    if ('age_days' in info) add('RDAP · регистрация ' + metric(info.registered) + ' · дней на дату снимка ' + metric(info.age_days) + ' · ' + metric(info.registry));
    if (info.backlinks) add('Обратных ссылок на этот URL по выгрузке ' + info.backlink_provider + ' за ' + info.backlink_day + ' — ' + info.backlinks + ' · доменов ' + info.referring_domains);
    for (const [lang, url] of Object.entries(info.alternate_urls || {})) add(lang + ' · ' + url);
    for (const url of info.internal_urls || []) add('Внутренняя · ' + url);
    for (const url of info.external_urls || []) add('Внешняя · ' + url);
    for (const item of info.media || []) add(metric(item.src) + ' · ' + (item.alt == null ? 'нет alt' : 'alt «' + item.alt + '»'));
    details.append(element('small', 'До 100 адресов каждого типа и 50 изображений. Параметры и фрагменты ссылок скрыты.'), list);
    display.append(details);
  }

  function delta(data) {
    const {before, after, pages, pixels} = data;
    summary.textContent = 'Изменения · ' + (data.changed.join(', ') || 'в отслеживаемых полях нет отличий');
    const table = element('table');
    const head = table.createTHead().insertRow();
    for (const name of ['Показатель', 'Было · ' + before.created, 'Стало · ' + after.created]) head.append(element('th', name));
    const body = table.createTBody();
    const rows = [
      ['Адрес', p => p.address], ['Title', p => p.title], ['Description', p => p.description], ['HTTP', p => p.status],
      ['Время загрузки HTML, мс', p => p.download_ms], ['Canonical', p => p.canonical], ['Robots', p => p.robots],
      ['H1–H6', p => p.headings?.map(h => h.level + ' ' + h.text).join('\n')],
      ['Слов', p => p.words], ['Частые слова', p => Object.keys(p.terms || {}).slice(0, 12).join(', ')],
      ['Структура', p => ['h1','h2','nav','details','table'].map(k => k + ' ' + metric(p[k])).join(' · ')],
      ['Изображений', p => p.images], ['Без alt', p => p.missing_alt], ['Внутренние URL', p => p.internal_urls?.join('\n')],
      ['Внешние URL', p => p.external_urls?.join('\n')], ['Hreflang', p => p.alternates],
      ['Оформление HTML и CSS', p => p.design?.slice(0, 12)], ['Путей в карте', p => p.sitemap?.paths?.length]
    ];
    for (const [label, read] of rows) {
      const tr = body.insertRow();
      const a = metric(read(before.public)), b = metric(read(after.public));
      for (const value of [label, a, b]) tr.insertCell().textContent = value;
      if (a !== b) tr.className = 'study-change';
    }
    for (const pair of data.sections || []) {
      const tr = body.insertRow();
      tr.className = 'study-change';
      tr.insertCell().textContent = 'Раздел · ' + ((pair.before || pair.after).title || 'До первого заголовка');
      for (const section of [pair.before, pair.after]) tr.insertCell().textContent = section ?
        [section.words + ' слов', ...section.facts].join('\n') : 'Нет в выборке';
    }
    display.replaceChildren(table, studyCSV('Скачать различия CSV', 'changes.csv',
      Array.from(table.rows, row => Array.from(row.cells, cell => cell.textContent))));
    if (data.sections?.length) display.append(element('p', 'Изменений в разделах · ' + data.sections.length +
      '. Сверьте выделенные строки и фрагменты с числами. Сопоставлены первые 80 разделов по заголовку и порядку повтора.'));
    if (pages) {
      display.append(element('p', 'Появились в sitemap.xml · ' + (pages.added.join(', ') || 'нет')),
        element('p', 'Исчезли из sitemap.xml · ' + (pages.removed.join(', ') || 'нет')),
        element('small', 'Изменение списка в карте не подтверждает создание или удаление страницы.'));
      if (pages.removed.length) pathChecks(data);
    } else display.append(element('small', 'Для сравнения путей нужны две полные карты одного сайта до 250 уникальных путей.'));
    if (pixels) display.append(element('p', 'Различаются ' + (100 * pixels.above16 / pixels.total).toFixed(2) + '% пикселей при пороге 16 из 255.'));
    if (before.image || after.image) {
      const images = element('div', undefined, 'study-images');
      images.append(picture(before, 'Было'), picture(after, 'Стало'));
      display.append(images);
    }
    display.scrollTop = 0;
  }

  const call = (name, params = {}) => api('competitors/' + name, {id: project.id, ...params});
  const fail = error => { summary.textContent = error.message; };
  const openReport = id => call('detail', {snapshot: id}).then(report).catch(fail);

  function timeline(items) {
    const snapshots = items.filter(item => item.id);
    const line = item => [new Date(item.created).toLocaleString(), item.input === 'html' ? 'Файл' : 'URL',
      item.status ? 'HTTP ' + item.status : '', item.id ? item.title : 'Сравнение недоступно'].filter(Boolean).join(' · ');
    for (const item of items) {
      const row = element(item.id ? 'button' : 'p', line(item));
      if (item.id) row.onclick = () => openReport(item.id);
      display.append(row);
    }
    summary.textContent = snapshots.length ? 'Выберите сохранённый отчёт' : 'Снимков для URL пока нет.';
    const latest = snapshots.filter(item => snapshots.some(other => item.id !== other.id && item.input === other.input));
    if (!latest.length) return;
    const first = element('select'), second = element('select');
    for (const row of latest) second.add(new Option(line(row), row.id));
    second.onchange = () => {
      const selected = latest.find(row => row.id === second.value);
      first.replaceChildren(...latest.filter(item => item.id !== selected.id && item.input === selected.input)
        .map(item => new Option(line(item), item.id)));
    };
    second.onchange();
    const button = element('button', 'Показать различия');
    button.onclick = () => call('compare', {first: first.value, second: second.value}).then(delta).catch(fail);
    const fields = element('div', undefined, 'geo-fields');
    fields.append(field('Первый снимок', first), field('Второй снимок', second), button);
    display.append(fields, element('small', 'Выберите две даты. Снимки одного типа будут расположены по времени.'));
  }

  const queue = element('details', undefined, 'study-options');
  const urls = element('textarea');
  urls.rows = 4;
  urls.maxLength = 100050;
  urls.placeholder = 'https://example.org/guide';
  const picker = element('select');
  const create = element('button', 'Сохранить очередь');
  const reopen = element('button', 'Открыть исследование');
  const start = element('button', 'Запустить проверку', 'primary');
  const pause = element('button', 'Пауза');
  const queueControls = element('div', undefined, 'segments');
  queueControls.append(create, reopen, start, pause);
  start.disabled = pause.disabled = true;
  const context = element('p');
  let current, running = false, stopped = false, source = fromSerp;
  const describe = record => record ? [record.query, record.engine, record.geo, record.language, record.device, record.day, record.source].join(' · ') : 'Список URL';
  if (source) {
    urls.value = [...new Set(source.results.filter(item => item.kind === 'organic').map(item => item.url))].join('\n');
    context.textContent = describe(source);
    queue.open = true;
  }
  const detach = element('button', 'Новый список без привязки к выдаче');
  detach.onclick = () => { source = null; context.textContent = 'Список URL'; urls.value = ''; current = null; start.disabled = true; display.replaceChildren(); summary.textContent = ''; };
  const examples = element('button', 'Добавить 17 адресов из ТЗ');
  examples.onclick = async () => {
    if (urls.value.trim() && !confirm('Заменить список адресов в поле? Сохранённые исследования останутся без изменений.')) return;
    try {
      const references = await call('reference-list');
      detach.click();
      urls.value = references.join('\n');
      summary.textContent = 'Добавлено 17 адресов. Проверьте список и сохраните очередь. Запросов к сайтам ещё не было.';
    } catch (error) { fail(error); }
  };
  queue.append(element('summary', 'Исследования · до 50 URL'), examples, context, field('По одному URL на строку', urls),
    field('Сохранённые исследования', picker), queueControls, detach,
    element('small', 'Сохранение списка не отправляет запросы. Запуск обращается к каждому адресу по очереди. Пауза и закрытие окна останавливают очередь после текущего URL. Хранится 100 подробных снимков на проект.'));
  const pending = row => row.state === 'pending' || row.state === 'running';
  function controlsState() {
    for (const el of [scan, compareFile, history, references, analyze, examples, create, reopen, detach, picker, urls, width, siteFiles, rdap]) el.disabled = running;
    styles.disabled = running || Number(width.value) === 0;
    pause.disabled = !running || stopped;
    start.disabled = running || !current?.rows.some(pending) || current.revision !== project.revision ||
      urls.value !== current.rows.map(row => row.url).join('\n') ||
      Object.entries(settings()).some(([key, value]) => (current.options[key] ?? false) !== value);
  }
  urls.oninput = controlsState;
  width.onchange = siteFiles.onchange = rdap.onchange = styles.onchange = controlsState;
  controlsState();
  async function studies(selected) {
    const rows = await call('studies');
    picker.replaceChildren(...rows.map(row => new Option([new Date(row.created).toLocaleString(),
      row.query || 'Список URL', row.page || 'index', row.total + ' URL'].join(' · '), row.id)));
    if (!rows.length) picker.add(new Option('Пока нет исследований', ''));
    if (selected) picker.value = selected;
  }

  function renderStudy(study) {
    current = study;
    source = study.serp;
    urls.value = study.rows.map(row => row.url).join('\n');
    width.value = String(study.options.width);
    styles.checked = Boolean(study.options.styles);
    rdap.checked = study.options.rdap;
    siteFiles.checked = study.options.site_files;
    context.textContent = describe(source) + ' · ' + (study.page || 'index') + '.html · ревизия ' + study.revision;
    const ok = study.rows.filter(row => row.state === 'ok');
    const errors = study.rows.filter(row => row.state === 'error');
    summary.textContent = 'Проверено ' + (ok.length + errors.length) + ' из ' + study.rows.length + ' · ошибок ' + errors.length;
    if (current.revision !== project.revision) summary.textContent += ' · версия изменилась, сохраните новую очередь';
    const labels = {pending: 'В очереди', running: 'В работе', error: 'Ошибка', ok: 'Готово'};
    const columns = [['position', 'Место'], ['url', 'URL'], ['state', 'Статус'], ['status', 'HTTP'], ['title', 'Title'],
      ['words', 'Слов'], ['local_words', 'Слов у нас'], ['headings_total', 'H1–H6'], ['internal', 'Внутренние'],
      ['external', 'Внешние'], ['images', 'Фото'], ['missing_alt', 'Без alt'], ['viewport', 'Viewport'], ['structured', 'JSON-LD'],
      ['language', 'Язык'], ['technology', 'Технологии'], ['download_ms', 'HTML, мс'], ['attempts', 'Попыток PNG'], ['image_error', 'Причина сбоя PNG'],
      ['phone_overflow', '390 px · переполнение'], ['phone_small', 'Мелкий текст'], ['phone_targets', 'Цели < 44 px'],
      ['phone_covered', 'Перекрытия'], ['age_days', 'Возраст, дней'],
      ['backlinks', 'Обратные ссылки'], ['backlink_day', 'Дата ссылок'], ['address', 'Конечный URL'], ['created', 'Дата UTC']];
    const table = element('table');
    const head = table.createTHead().insertRow();
    const header = columns.map(([key, title]) => title);
    for (const title of header) head.append(element('th', title));
    const csv = [['Исследование', ...header, 'Изменения']];
    const body = table.createTBody();
    for (const item of study.rows) {
      const row = body.insertRow();
      const values = columns.map(([key]) => key === 'state' ? labels[item.state] : metric(key === 'image_error' ? frameIssues[item[key]] : item[key]));
      csv.push([context.textContent, ...values, item.changed?.join(', ') || '']);
      for (const value of values) row.insertCell().textContent = value;
      if (item.snapshot && !running) {
        const button = element('button', 'Отчёт');
        button.onclick = () => { input.value = item.url; openReport(item.snapshot); };
        row.cells[2].replaceChildren(button);
      }
    }
    const download = studyCSV('Скачать исследование CSV', 'study.csv', csv);
    display.replaceChildren(download, table);
    if (ok.length && !running) {
      const report = element('button', 'Анализ этого исследования');
      report.onclick = () => patterns('url', study.id).catch(fail);
      display.prepend(report);
    }
    if (errors.length && !running) {
      const retry = element('button', 'Новая очередь из ошибок');
      retry.onclick = () => { urls.value = errors.map(item => item.url).join('\n'); create.click(); };
      display.prepend(retry);
    }
    controlsState();
  }

  create.onclick = async () => {
    create.disabled = true;
    try {
      const result = await call('create', {page: slug, revision: project.revision, serp: source?.id,
        urls: urls.value.split('\n').map(s => s.trim()).filter(Boolean), ...settings()});
      renderStudy(result);
      await studies(result.id);
    } catch (error) { fail(error); }
    finally { create.disabled = running; }
  };
  reopen.onclick = () => call('load', {study: picker.value}).then(renderStudy).catch(fail);
  pause.onclick = () => { stopped = true; controlsState(); summary.textContent = 'Пауза после текущего запроса…'; };
  start.onclick = async () => {
    if (!current || running) return;
    const config = current.options;
    const extras = [config.site_files && 'robots.txt и sitemap.xml', config.rdap && 'RDAP', config.styles && 'таблицы CSS с того же сайта',
      config.width && 'снимок ' + config.width + ' px'].filter(Boolean);
    if (!confirm('Запросить оставшиеся адреса из сохранённой очереди (' + current.rows.filter(pending).length + ')? ' + extras.join(', '))) return;
    stopped = false;
    running = true;
    controlsState();
    let failure;
    try {
      while (!stopped && queue.isConnected && $('dialog').open) {
        const item = current.rows.find(pending);
        if (!item) break;
        summary.textContent = 'Загрузка · ' + item.url;
        renderStudy(await call('step', {study: current.id, url: item.url}));
      }
    } catch (error) { failure = error; }
    finally {
      running = false;
      renderStudy(current);
      if (failure) fail(failure);
    }
  };

  function report(data) {
    display.replaceChildren();
    const table = element('table');
    const tr = table.createTHead().insertRow();
    for (const label of ['Параметр', 'Текущая страница', 'Публичная страница']) tr.append(element('th', label));
    const body = table.createTBody();
    for (const [key, label] of [
      ['title', 'Title'], ['description', 'Description'], ['canonical', 'Canonical'], ['robots', 'Robots'],
      ['headings_total', 'Заголовки'], ['words', 'Слова в распознанных блоках'], ['links', 'Ссылки'],
      ['images', 'Изображения'], ['missing_alt', 'Изображения без атрибута alt'], ['viewport', 'Viewport'],
      ['internal', 'Внутренние HTTP(S)'], ['external', 'Внешние HTTP(S)'], ['language', 'Язык'],
      ['alternates', 'Hreflang'], ['structured', 'JSON-LD'], ['technology', 'Признаки технологий']
    ]) {
      const row = body.insertRow();
      for (const value of [label, data.local?.[key], data.public[key]]) {
        row.insertCell().textContent = typeof value === 'boolean' ? (value ? 'Есть' : 'Нет') : (String(value ?? '') || '—');
      }
    }
    display.append(table);
    detailsOf(data);
    display.scrollTop = 0;
    for (const [name, values] of [['Заголовки публичной страницы', (data.public.headings || []).map(row => row.level + ' · ' + row.text)],
      ['Повторяющиеся слова для ручной проверки', (data.missing_terms || []).map(row => `${row.term} · ${row.count}`)]]) {
      const details = element('details');
      details.append(element('summary', name));
      const list = element('ul');
      for (const value of values) list.append(element('li', value));
      if (!values.length) list.append(element('li', 'Нет результатов.'));
      details.append(list);
      display.append(details);
    }
    if (data.coverage) {
      display.append(element('h3', 'Тематическое покрытие'));
      if (data.coverage.status === 'different_languages') {
        display.append(element('p', 'Языки страниц различаются. Сравнение тем требует общего языка.'));
      } else {
        const labels = {missing: 'Добавить раздел', brief: 'Расширить ответ', mentioned: 'Проверить упоминание', covered: 'Раздел есть'};
        const list = element('ul');
        for (const item of data.coverage.rows) {
          const match = item.local_heading ? ' · ' + item.local_heading : '';
          const words = item.local_words == null ? '' : ' · слов в разделе: ' + item.local_words;
          list.append(element('li', labels[item.state] + ' · ' + item.topic + match + words));
        }
        if (!list.childElementCount) list.append(element('li', 'В источнике нет заголовков или вопросов с распознаваемой темой.'));
        display.append(list);
        if (data.coverage.omitted) display.append(element('p', 'Тем за пределами отчёта: ' + data.coverage.omitted));
        if (data.coverage.rows.some(item => item.state !== 'covered')) {
          const plan = element('button', 'Скачать контент-план CSV');
          plan.onclick = action(async () => {
            const blob = await api('competitors/plan', {id: project.id, snapshot: data.snapshot});
            const link = element('a');
            link.href = URL.createObjectURL(blob);
            link.download = 'content-plan.csv';
            link.click();
            setTimeout(() => URL.revokeObjectURL(link.href), 30000);
          });
          display.append(plan);
        }
        display.append(element('small', 'Сопоставляются слова заголовков, вопросов и текста. Короткие ответы отмечаются по числу слов. Проверьте смысл перед редактированием.'));
      }
      display.append(element('p', data.page + ' · ревизия ' + data.revision + ' · ' +
        (data.input === 'html' ? 'HTML из файла' : 'Загружено по URL')));
    }
    const change = data.has_previous ? (data.changed.join(', ') || 'изменений не обнаружено') : 'первый снимок';
    summary.textContent = `${data.public.address} · ${new Date(data.created).toLocaleString()} · ${change}`;
  }

  function compareReferences(rows) {
    if (!rows.length) {
      summary.textContent = 'Сначала сравните публичную страницу или HTML-файл.';
      return;
    }
    const columns = [
      ['requested', 'Исходный URL'], ['source', 'Источник'], ['created', 'Дата UTC'], ['address', 'Конечный URL'],
      ['title', 'Title'], ['language', 'Язык'], ['alternates', 'Hreflang'], ['h1', 'H1'], ['h2', 'H2'],
      ['nav', 'Меню nav'], ['details', 'Секции details'], ['table', 'Таблицы'], ['paths', 'Другие пути сайта'],
      ['fragments', 'Якоря'], ['words', 'Слова в блоках'], ['images', 'Изображения'], ['missing_alt', 'Без alt'],
      ['viewport', 'Viewport'], ['description', 'Description'], ['canonical', 'Canonical'],
      ['structured', 'JSON-LD'], ['technology', 'Признаки технологий']
    ];
    const table = element('table');
    const header = table.createTHead().insertRow();
    for (const [, title] of columns) header.append(element('th', title));
    const body = table.createTBody();
    for (const item of rows) {
      const row = body.insertRow();
      for (const [field] of columns) {
        const value = item[field];
        row.insertCell().textContent = typeof value === 'boolean' ? (value ? 'Да' : 'Нет') : (String(value ?? '') || '—');
      }
    }
    const download = studyCSV('Скачать сводку CSV', 'references.csv',
      Array.from(table.rows, row => Array.from(row.cells, cell => cell.textContent)));
    summary.textContent = 'Последние снимки по каждому URL и типу источника: ' + rows.length +
      '. Прочерк означает отсутствие данных. Пути и якоря подсчитаны по ссылкам в HTML.';
    display.append(download, table);
  }

  async function request(endpoint, data, upload) {
    analyze.disabled = scan.disabled = compareFile.disabled = references.disabled = history.disabled = true;
    display.replaceChildren();
    summary.textContent = 'Обработка…';
    try {
      const params = {id: project.id, url: input.value.trim(), ...data};
      const result = upload ? await api(endpoint + '?' + new URLSearchParams(params), upload, true) : await api(endpoint, params);
      if (endpoint === 'competitors/references') compareReferences(result);
      else if (!Array.isArray(result)) report(result);
      else timeline(result);
    } catch (error) { summary.textContent = error.message; }
    finally { controlsState(); }
  }

  scan.onclick = () => request('competitors/scan', {page: slug, ...settings()});
  compareFile.onclick = () => {
    if (!file.files[0]) { summary.textContent = 'Выберите файл HTML.'; return; }
    request('competitors/file', {page: slug, width: Number(width.value)}, file.files[0]);
  };
  references.onclick = () => request('competitors/references', {});
  history.onclick = () => request('competitors/timeline', {});
  dialog('Сравнение страниц и история', [
    element('small', 'Сравнивается статический HTML. Слова для проверки не являются оценкой позиций, спроса или рекомендацией к публикации.'),
    inputLabel, fileLabel, controls, options, queue, summary, display
  ]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => $('dialog').classList.remove('geo-dialog'), { once: true });
  $('dialog').addEventListener('close', () => { stopped = true; }, {once: true});
  await studies();
}
