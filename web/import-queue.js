'use strict';

function openImportQueue() {
  const urls = element('textarea');
  urls.rows = 3;
  const file = element('input');
  file.type = 'file';
  file.accept = '.html,.htm,text/html';
  const field = (label, input) => {
    const wrapper = element('label', label);
    wrapper.append(input);
    return wrapper;
  };
  const option = label => {
    const input = element('input');
    input.type = 'checkbox';
    return {input, field: field(label, input)};
  };
  const measure = option('Измерить оформление в Chromium');
  const dynamic = option('Выполнить скрипты в изолированном браузере');
  const favicon = option('Скачать PNG-значок сайта');
  const media = comparisonSelect('Разрешённые изображения URL', [
    ['Пропустить', 'none'], ['Главное', 'hero'], ['Главное и галерея', 'gallery']
  ]);
  const enqueueUrls = element('button', 'Добавить URL');
  const enqueueFile = element('button', 'Добавить HTML-файл');
  const feedback = element('p');
  feedback.setAttribute('role', 'status');
  const list = element('div');
  const modal = $('dialog');
  let closed = false;
  let timer;
  let busy = false;
  let displayed = '';
  let request = 0;

  function labels(job) {
    const states = {queued: 'Ожидает', paused: 'Приостановлен', running: 'Выполняется',
      cancelling: 'Отмена после текущего этапа', completed: 'Готов', cancelled: 'Отменён', failed: 'Ошибка'};
    const stages = {load: 'Загрузка HTML', snapshot: 'Подготовка макета', measure: 'Замер трёх размеров',
      convert: 'Преобразование в блоки'};
    return [states[job.state], stages[job.stage]].filter(Boolean).join(' · ');
  }

  function display(jobs) {
    const current = JSON.stringify(jobs);
    if (current === displayed) return;
    displayed = current;
    const focus = document.activeElement?.dataset.importAction;
    const expanded = new Set([...list.querySelectorAll('details[open]')].map(details => details.dataset.job));
    const rows = jobs.map(job => {
      const row = element('section', undefined, 'history-entry');
      const info = element('div');
      const stamp = new Date(job.finished || job.started || job.created).toLocaleString('ru-RU');
      info.append(element('strong', job.label), element('p', [labels(job), stamp,
        job.attempts ? 'Попыток: ' + job.attempts : ''].filter(Boolean).join(' · ')));
      if (job.message) info.append(element('p', job.message));
      if (job.report) {
        const report = element('details');
        report.dataset.job = job.id;
        report.open = expanded.has(job.id);
        report.append(element('summary', 'Блоков: ' + job.report.blocks + ' · Предупреждений: ' + job.report.warnings.length));
        for (const warning of job.report.warnings) report.append(element('p', warning));
        info.append(report);
      }
      const actions = element('div', undefined, 'segments');
      function addButton(label, key, operation) {
        const button = element('button', label);
        button.dataset.importAction = job.id + key;
        button.onclick = () => run(operation);
        actions.append(button);
      }
      function control(label, action) {
        addButton(label, action, () => api('import-queue/control', {id: job.id, action}));
      }
      if (job.state === 'queued') control('Приостановить', 'pause');
      if (['queued', 'running', 'paused'].includes(job.state)) control('Отменить', 'cancel');
      if (['paused', 'failed', 'cancelled'].includes(job.state)) {
        control(job.state === 'paused' ? 'Возобновить' : 'Повторить', 'retry');
      }
      if (job.project) addButton('Открыть проект', 'open', async () => {
        await save();
        const [project, updated] = await Promise.all([api('project/' + job.project), api('library')]);
        if (closed) return;
        catalog = updated;
        open(project);
        modal.close();
      });
      row.append(info, actions);
      return row;
    });
    list.replaceChildren(...(rows.length ? rows : [element('p', 'Очередь пуста.')]));
    if (focus) [...list.querySelectorAll('button')].find(button => button.dataset.importAction === focus)?.focus();
  }

  async function load() {
    const sequence = ++request;
    const jobs = await api('import-queue');
    if (!closed && sequence === request) display(jobs);
  }

  async function poll() {
    if (closed) return;
    try {
      if (!busy) await load();
    } catch (error) {
      if (!closed) feedback.textContent = error.message;
    } finally {
      if (!closed) timer = setTimeout(poll, 1500);
    }
  }

  async function run(operation) {
    if (busy || closed) return;
    busy = true;
    enqueueUrls.disabled = enqueueFile.disabled = true;
    feedback.textContent = '';
    try {
      await operation();
      if (!closed) await load();
    } catch (error) {
      if (!closed) feedback.textContent = error.message;
    } finally {
      enqueueUrls.disabled = enqueueFile.disabled = false;
      busy = false;
    }
  }

  enqueueUrls.onclick = () => run(async () => {
    const result = await api('import-queue/urls', {urls: urls.value.split(/\r?\n/).map(url => url.trim()).filter(Boolean),
      capture_styles: measure.input.checked, render_dynamic: dynamic.input.checked,
      include_favicon: favicon.input.checked, include_image: media.input.value === 'hero',
      include_gallery: media.input.value === 'gallery'});
    urls.value = '';
    feedback.textContent = 'Добавлено задач: ' + result.length;
  });
  enqueueFile.onclick = () => run(async () => {
    const html = file.files[0];
    if (!html) throw Error('Выберите HTML-файл.');
    const query = new URLSearchParams({name: html.name, capture_styles: Number(measure.input.checked),
      render_dynamic: Number(dynamic.input.checked)});
    await api('import-queue/file?' + query, html, true);
    file.value = '';
    feedback.textContent = 'HTML-файл добавлен в очередь.';
  });
  modal.addEventListener('close', () => {
    closed = true;
    clearTimeout(timer);
  }, {once: true});
  dialog('Очередь импорта', [field('Публичные URL, по одному на строку', urls), media.field, favicon.field,
    field('Локальный HTML-файл', file), measure.field, dynamic.field, enqueueUrls, enqueueFile, feedback, list]);
  poll();
}

$('import-queue').onclick = () => openImportQueue();
