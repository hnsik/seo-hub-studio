'use strict';

async function openPerformanceAudit() {
  await save();
  const project = state.project;
  if (!project) return;
  const context = {id: project.id, revision: project.revision, page: state.slug};
  const title = 'Скорость и Core Web Vitals';
  const panel = element('div', undefined, 'traffic-panel');
  const note = element('p');
  note.setAttribute('role', 'status');
  const width = element('select');
  width.setAttribute('aria-label', 'Окно браузера');
  for (const [w, h] of [[390, 844], [768, 1024], [1366, 900]]) {
    width.add(new Option(w + ' × ' + h, w));
  }
  const measure = element('button', 'Измерить в браузере', 'primary');
  const local = element('div', undefined, 'segments');
  local.append(width, measure);
  const input = element('input');
  input.type = 'file';
  input.accept = '.json,application/json';
  input.setAttribute('aria-label', 'Ответ CrUX API');
  const upload = element('button', 'Импортировать CrUX');
  const field = element('div', undefined, 'segments');
  field.append(input, upload);
  const url = element('small');
  const history = element('div', undefined, 'deployments');
  const target = element('h3');
  const devices = {ALL_FORM_FACTORS: 'Все устройства', PHONE: 'Смартфон', DESKTOP: 'Компьютер', TABLET: 'Планшет'};
  const suggestions = {
    lcp: 'Проверьте размер главного изображения и загрузку шрифтов.',
    inp: 'Измерьте работу обработчиков нажатий и разбейте долгие операции.',
    cls: 'Задайте размеры изображений и зарезервируйте место для вставок.'
  };
  const formatter = new Intl.NumberFormat('ru', {maximumFractionDigits: 4});
  function present(report) {
    target.textContent = report.page + ' · версия ' + report.revision;
    url.textContent = report.url || 'Для импорта CrUX укажите публичный адрес сайта.';
    input.disabled = upload.disabled = !report.url;
    history.replaceChildren();
    for (const row of report.history) {
      const lab = row.source === 'lab';
      const item = element('details');
      item.open = !history.childElementCount;
      const source = lab ? 'Лаборатория · ' + row.width + ' × ' + row.height :
        'CrUX · ' + devices[row.device] + (row.connection ? ' · ' + row.connection : '') + ' · ' + row.start + ' — ' + row.end;
      const date = new Date(row.created).toLocaleString('ru');
      item.append(element('summary', source + ' · ' + date),
        element('small', 'Версия ' + row.revision + (row.url ? ' · ' + row.url : '')));
      if (row.url !== report.url) item.append(element('p', 'Сохранён для другого адреса.', 'warn'));
      const metrics = element('div', undefined, 'traffic-totals');
      const tips = [];
      for (const [key, good, poor] of [['lcp', 2500, 4000], ['inp', 200, 500], ['cls', 0.1, 0.25]]) {
        const value = row[key];
        const card = element('div');
        const units = key === 'cls' ? '' : ' мс';
        card.append(element('small', key.toUpperCase() + (lab ? '' : ' · p75')),
          element('strong', value == null ? '—' : formatter.format(value) + units));
        if (!lab && value != null) {
          card.append(element('small', value <= good ? 'Хорошо' : value > poor ? 'Плохо' : 'Требует улучшения',
            value <= good ? 'pass' : 'warn'));
          if (value > good) tips.push(suggestions[key]);
        } else if (value == null) {
          card.append(element('small', lab && key === 'inp' ? 'Без взаимодействий' : 'Нет данных'));
        }
        metrics.append(card);
      }
      item.append(metrics);
      if (lab) {
        const failures = row.exceptions + row.rejections + row.brokenScripts;
        item.append(element('p', 'FCP · ' + (row.fcp == null ? '—' : row.fcp + ' мс') +
          ' · Загрузка · ' + row.loaded + ' мс · Наблюдение · ' + row.duration + ' мс'),
          element('p', 'Ошибки JavaScript · ' + row.exceptions + ' · Необработанные отклонения Promise · ' +
            row.rejections + ' · Не загружены скрипты · ' + row.brokenScripts, failures ? 'warn' : 'pass'));
        if (failures) tips.push('Откройте экспорт в браузере и проверьте консоль и загрузку скриптов.');
        if (row.overflow > 1) tips.push('Содержимое выходит за край на ' + row.overflow + ' px. Проверьте ширину блоков.');
      }
      for (const tip of tips) item.append(element('p', tip));
      const remove = element('button', 'Удалить замер');
      remove.onclick = () => {
        if (confirm('Удалить этот замер из истории?')) run('delete', {sample: row.id, confirmed: true});
      };
      item.append(remove);
      history.append(item);
    }
    note.textContent = 'Замеров в истории · ' + report.history.length + ' из 30';
  }
  async function run(action, options = {}) {
    if (panel.getAttribute('aria-busy') === 'true') return;
    panel.setAttribute('aria-busy', 'true');
    panel.inert = true;
    note.textContent = action === 'lab' ? 'Измеряем страницу в локальном браузере…' : 'Обновляем историю…';
    try {
      if (action === 'crux') {
        const file = input.files[0];
        if (!file || file.size > 524288) throw Error('Выберите файл JSON CrUX до 512 КиБ.');
        options.content = await file.text();
      }
      present(await api('audit-performance', {...context, action, ...options}));
      if (action === 'crux') input.value = '';
    } catch (error) { note.textContent = error.message; }
    finally {
      panel.inert = false;
      panel.removeAttribute('aria-busy');
    }
  }
  measure.onclick = () => run('lab', {width: Number(width.value)});
  upload.onclick = () => run('crux');
  panel.append(target, element('strong', 'Локальный замер'),
    element('small', 'Chrome или Edge открывает экспорт на этом компьютере. Измеряем отрисовку и сдвиги при загрузке без кликов, видео и внешних вставок. Скорость сети и устройства посетителей может отличаться.'),
    local, element('strong', 'Данные посетителей из файла CrUX'),
    element('small', 'Выберите ответ records:queryRecord для точного URL. p75 означает, что у 75% наблюдений значение не выше указанного. Studio сохраняет показатели без исходного JSON. Источник файла проверяете вы.'),
    url, field, note, history);
  dialog(title, [panel]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => $('dialog').classList.remove('geo-dialog'), {once: true});
  await run('history');
}
