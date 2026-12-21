'use strict';

// Shared, single-dialog controls for reviewed workflows.
function flowField(parent, title, input = element('input')) {
  const label = element('label', title);
  input.setAttribute('aria-label', title);
  label.append(input);
  parent.append(label);
  return input;
}

function flowSelect(parent, title, entries) {
  const select = flowField(parent, title, element('select'));
  for (const [value, text] of Object.entries(entries)) select.add(new Option(text, value));
  return select;
}

function flowCheck(parent, title, checked = false) {
  const input = Object.assign(element('input'), {type: 'checkbox', checked});
  return flowField(parent, title, input);
}

function flowBox(title, ...children) {
  const box = element('section', undefined, 'flow-box');
  if (title) box.append(element('h3', title));
  box.append(...children);
  return box;
}

function flowProvider(billing, permission) {
  const grid = element('div', undefined, 'flow-grid');
  const provider = flowSelect(grid, 'Режим подготовки', {local: 'Локально, без запроса к AI',
    openai: 'OpenAI', gemini: 'Google Gemini', anthropic: 'Anthropic Claude'});
  const model = flowField(grid, 'Модель');
  const key = flowField(grid, 'Ключ API', Object.assign(element('input'), {type: 'password', autocomplete: 'off'}));
  const allow = element('div', undefined, 'flow-checks');
  const consent = flowCheck(allow, permission);
  const cost = apiSpendQuote(billing, provider, model, () => 'text', consent);
  const note = element('p', 'Проект учёта расходов — ' + billing.name, 'flow-subtle');
  function clear() {
    key.value = '';
    consent.checked = false;
    cost.reset();
  }
  provider.onchange = () => {
    clear();
    for (const item of [key.parentNode, model.parentNode, note, allow, cost.panel]) item.hidden = provider.value === 'local';
  };
  model.oninput = key.oninput = () => { consent.checked = false; };
  provider.onchange();
  return {box: flowBox('Подготовка', grid, note, cost.panel, allow), clear, consent, read() {
    const data = {provider: provider.value};
    if (provider.value !== 'local') Object.assign(data, {billing: billing.id, model: model.value,
      key: key.value, confirmed: consent.checked, budget_quote: cost.confirmation(), max_tokens: 1800});
    clear();
    return data;
  }};
}

function flowDialog(title, flow, cleanup) {
  const root = $('dialog');
  dialog(title, [flow]);
  root.classList.add('geo-dialog');
  root.addEventListener('close', () => {
    root.classList.remove('geo-dialog');
    cleanup();
  }, {once: true});
}

$('site-wizard').onclick = action(async () => {
  await save();
  const billing = state.project;
  if (!billing) return;
  const [config, games] = await Promise.all([api('wizard'), api('games')]);
  const flow = element('div', undefined, 'studio-flow');
  const info = element('p', undefined, 'flow-alert');
  info.setAttribute('role', 'status');
  const menu = element('nav', undefined, 'flow-menu');
  const panels = ['1. Задание', '2. Материалы', '3. Макет', '4. Проверка'].map((caption, index) => {
    const step = element('button', caption);
    const panel = element('div', undefined, 'studio-flow');
    step.onclick = () => go(index);
    menu.append(step);
    return {step, panel};
  });
  const [brief, materials, layout, check] = panels.map(entry => entry.panel);
  const draftList = element('div', undefined, 'flow-grid');
  const history = flowSelect(draftList, 'История мастера', {'': 'Новый черновик'});
  function appendDraft(item) {
    history.add(new Option(item.name + ' · ' + new Date(item.created).toLocaleString('ru') +
      (item.project ? ' · проект создан' : ''), item.id));
  }
  config.drafts.forEach(appendDraft);
  const inputs = {};
  function field(box, id, title, max, placeholder = '', rows = 0) {
    const control = element(rows ? 'textarea' : 'input');
    control.maxLength = max;
    control.placeholder = placeholder;
    if (rows) control.rows = rows;
    inputs[id] = flowField(box, title, control);
    return control;
  }
  const general = element('div', undefined, 'flow-grid');
  const topic = field(general, 'topic', 'Тематика', 120, 'Например, правила игры');
  const name = field(general, 'name', 'Название сайта', 140);
  const game = inputs.game = flowSelect(general, 'Игра из каталога', {'': 'Без карточки игры'});
  const search = field(general, 'catalogSearch', 'Поиск в каталоге игр', 140);
  delete inputs.catalogSearch;
  function fillGames(items) {
    const chosen = game.selectedOptions[0];
    game.replaceChildren(new Option('Без карточки игры', ''));
    if (chosen?.value) game.add(new Option(chosen.text, chosen.value));
    for (const item of items) if (item.id !== chosen?.value) game.add(new Option(item.name, item.id));
    game.value = chosen?.value || '';
  }
  fillGames(games.items);
  search.onchange = action(async () => {
    const term = search.value;
    const found = await api('games?query=' + encodeURIComponent(term));
    if (search.value === term) fillGames(found.items);
  });
  game.onchange = () => { if (game.value && !name.value.trim()) name.value = game.selectedOptions[0].text; };
  const regions = new Intl.DisplayNames('ru', {type: 'region'});
  const geo = inputs.geo = flowSelect(general, 'GEO', Object.fromEntries(config.countries.map(code =>
    [code, code + ' · ' + regions.of(code)])));
  geo.value = 'RU';
  const lang = field(general, 'lang', 'Язык сайта', 24, 'ru, en, pt-BR');
  lang.value = 'ru';
  inputs.engine = flowSelect(general, 'Поисковая система', {google: 'Google', yandex: 'Яндекс', bing: 'Bing'});
  const kind = inputs.kind = flowSelect(general, 'Тип сайта', config.kinds);
  const template = inputs.template = flowSelect(general, 'Шаблон сайта', Object.fromEntries(config.templates.map((t, i) => [i, t.name])));
  field(general, 'base', 'Публичный адрес, если известен', 400, 'https://example.org/');
  const sections = field(brief, 'sections', 'Дополнительные страницы', 30000, '', 4);
  const format = element('p', undefined, 'flow-subtle');
  kind.onchange = () => {
    sections.parentNode.hidden = kind.value === 'one';
    format.textContent = kind.value === 'multi' ? 'Переводы по одному на строку. Формат «язык|название|текст». Укажите хотя бы один перевод.'
      : kind.value === 'one' ? 'Все материалы будут на главной странице.'
      : 'По одной странице на строку в формате «название|текст». ' +
      ({micro: 'Нужна хотя бы одна страница.', portal: 'Добавьте хотя бы два раздела.'}[kind.value] || 'Можно оставить пустым.');
    sections.placeholder = kind.value === 'multi' ? 'en|About us|Our story…' : 'Правила|Текст правил…';
  };
  kind.onchange();
  brief.prepend(flowBox('Сайт и аудитория', general));
  brief.append(format);
  const sources = element('div', undefined, 'flow-grid');
  field(sources, 'references', 'Референсы для сверки', 5000, 'URL с новой строки', 3);
  field(sources, 'sources', 'Источники для публикации', 5000, 'URL с новой строки', 3);
  field(sources, 'keywords', 'Ключевые запросы', 2500, 'Один запрос на строку', 3);
  const notes = field(materials, 'notes', 'Задание для AI', 1500, 'Пожелания к тексту и подтверждённые факты', 2);
  materials.prepend(flowBox('Материалы', sources, element('small', 'Референсы сохраняются в задании для сверки. Ссылки на источники попадут в сайт только при выборе блока «Источники».')));
  const copy = element('div', undefined, 'flow-grid');
  field(copy, 'summary', 'Краткое описание', 700, 'Текст главного баннера и метаописание', 4);
  field(copy, 'body', 'Основной текст', 10000, 'Содержание статьи', 4);
  field(copy, 'facts', 'Характеристики', 4500, 'Параметр|Значение', 3);
  field(copy, 'faq', 'Вопросы и ответы', 6000, 'Вопрос|Ответ', 3);
  field(copy, 'steps', 'Шаги', 3500, 'Один шаг на строку', 3);
  field(copy, 'notice', 'Предупреждение', 1200, '', 3);
  materials.append(copy);
  const blocks = element('div', undefined, 'flow-checks');
  const choices = Object.fromEntries(Object.entries(config.blocks).map(([id, title]) => [id, flowCheck(blocks, title)]));
  const defaults = () => {
    const selected = config.templates[Number(template.value)].blocks;
    for (const [id, box] of Object.entries(choices)) box.checked = selected.includes(id) || id === 'text';
  };
  template.onchange = defaults;
  defaults();
  const media = element('div', undefined, 'flow-grid');
  const image = flowField(media, 'Изображение баннера', Object.assign(element('input'),
    {type: 'file', accept: 'image/png,image/jpeg,image/webp,image/avif,image/svg+xml'}));
  const picture = element('img', undefined, 'ai-image-preview');
  picture.hidden = true;
  let filename = '';
  function setImage(value) {
    filename = value;
    picture.hidden = !value;
    if (value) picture.src = '/assets/' + encodeURIComponent(value);
    else picture.removeAttribute('src');
  }
  field(media, 'alt', 'Описание изображения', 240);
  const remove = element('button', 'Убрать изображение');
  remove.onclick = () => { image.value = ''; setImage(''); };
  const adaptBox = element('div', undefined, 'flow-checks');
  const adapt = flowCheck(adaptBox, 'Адаптировать для смартфона', true);
  const ai = flowProvider(billing, 'Разрешаю отправить текст задания, параметры аудитории, характеристики, запросы и выбранную карточку игры. Согласен с возможной оплатой одного запроса.');
  layout.append(flowBox('Блоки главной страницы', element('small', 'Главный баннер обязателен. Блоки без материалов будут пропущены.'), blocks),
    flowBox('Баннер', media, picture, remove, adaptBox), ai.box);
  const nav = element('div', undefined, 'segments');
  const back = element('button', 'Назад');
  const next = element('button', 'Далее', 'primary');
  nav.append(back, next);
  let active = 0;
  let busy = false;
  let closed = false;
  let reviewed = null;
  let previewVersion = 0;
  function go(index) {
    active = index;
    for (const [i, {panel, step}] of panels.entries()) {
      panel.hidden = i !== index;
      step.setAttribute('aria-current', i === index ? 'step' : 'false');
      step.disabled = i === 3 && !reviewed;
    }
    next.textContent = index === 2 ? 'Подготовить черновик' : 'Далее';
    next.hidden = index === 3;
    back.hidden = index === 0;
    info.textContent = '';
    $('dialog').scrollTop = 0;
  }
  function invalidate() {
    reviewed = null;
    check.replaceChildren();
    panels[3].step.disabled = true;
    ai.consent.checked = false;
  }
  for (const box of [brief, materials, blocks, media, adaptBox]) box.addEventListener('input', invalidate);
  remove.addEventListener('click', invalidate);
  back.onclick = () => go(active - 1);
  function getBrief() {
    const data = Object.fromEntries(Object.entries(inputs).map(([id, input]) => [id, input.value.trim()]));
    data.template = Number(template.value);
    data.blocks = Object.keys(choices).filter(key => choices[key].checked);
    data.adapt = adapt.checked;
    data.image = filename;
    if (data.kind === 'one') data.sections = '';
    return data;
  }
  function populate(data) {
    if (data.game && ![...game.options].some(opt => opt.value === data.game)) game.add(new Option(data.name, data.game));
    for (const [key, value] of Object.entries(inputs)) value.value = data[key] ?? '';
    for (const [id, box] of Object.entries(choices)) box.checked = data.blocks.includes(id);
    adapt.checked = data.adapt;
    image.value = '';
    setImage(data.image);
    kind.onchange();
  }
  async function run(callback) {
    if (busy) return;
    busy = true;
    const controls = [...flow.querySelectorAll('button,select,textarea,input')].filter(node => !node.disabled);
    controls.forEach(node => { node.disabled = true; });
    info.textContent = 'Подготовка…';
    try { await callback(); }
    catch (error) { info.textContent = error.message; }
    finally {
      controls.forEach(node => { node.disabled = false; });
      busy = false;
      panels[3].step.disabled = !reviewed;
    }
  }
  function review(data) {
    reviewed = data;
    populate(data.brief);
    const select = element('div', undefined, 'flow-grid');
    const page = flowSelect(select, 'Страница макета', Object.fromEntries(data.pages.map(p => [p.slug, p.name])));
    const width = flowSelect(select, 'Ширина экрана', {390: 'Смартфон · 390 px', 768: 'Планшет · 768 px', 1366: 'Компьютер · 1366 px'});
    const view = element('div', undefined, 'flow-preview');
    const findings = element('div', undefined, 'flow-report');
    function report(name, rows) {
      findings.append(element('h3', name + ' · ' + rows.length));
      const list = element('ul');
      for (const row of rows) list.append(element('li', row));
      findings.append(list);
    }
    const display = row => row.page + ' — ' + row.message;
    report('SEO-аудит', data.seo.findings.map(display));
    report('Мобильные проверки', data.mobile.map(display));
    report('Контент', [...data.content.warnings.map(display), ...data.content.duplicates.map(group =>
      'Повтор текста на страницах ' + group.map(item => item.page).join(', '))]);
    report('Запросы, не найденные дословно', data.absent);
    const approval = element('div', undefined, 'flow-checks');
    const confirm = flowCheck(approval, 'Проверил макет и подтверждаю создание проекта');
    const destination = flowSelect(select, 'Следующий шаг', {'': 'Открыть в редакторе', publish: 'Настроить Vercel',
      cloudflare: 'Настроить Cloudflare Pages', 'github-pages': 'Настроить GitHub Pages', 'sftp-publish': 'Настроить SFTP'});
    const createButton = element('button', data.project ? 'Открыть созданный проект' : 'Создать проект', 'primary');
    approval.hidden = Boolean(data.project);
    const metrics = element('p', undefined, 'flow-subtle');
    function show() {
      const version = ++previewVersion;
      const frame = element('iframe');
      frame.title = 'Предпросмотр черновика';
      frame.style.width = width.value + 'px';
      createButton.disabled = true;
      metrics.textContent = 'Загрузка страницы…';
      frame.onload = () => {
        if (closed || version !== previewVersion || reviewed !== data) return;
        if (!frame.contentDocument?.querySelector('body.site')) {
          metrics.textContent = 'Предпросмотр недоступен. Откройте черновик заново.';
          return;
        }
        frame.contentDocument.addEventListener('click', event => {
          if (event.target.closest?.('a[href]')) event.preventDefault();
        });
        const geometry = mobileGeometry(frame);
        metrics.textContent = 'Адаптаций во всём проекте — ' + data.adjustments + '. Выход за экран — ' +
          geometry.overflow + ' px. Перекрытий на странице — ' + geometry.overlaps + '.';
        createButton.disabled = false;
      };
      frame.src = '/api/wizard/view?' + new URLSearchParams({id: data.id, page: page.value});
      view.replaceChildren(frame);
    }
    page.onchange = width.onchange = show;
    createButton.onclick = () => run(async () => {
      if (!data.project && !confirm.checked) throw Error('Подтвердите создание проекта после проверки.');
      const project = data.project ? await api('project/' + data.project)
        : await api('wizard/create', {draft: data.id, confirmed: true});
      catalog = await api('library');
      if (closed) return;
      const route = destination.value;
      $('dialog').close();
      open(project);
      if (route) $(route).click();
    });
    check.replaceChildren(element('h3', data.name), select, view, metrics, findings,
      element('p', 'Публикацию нужно подтвердить отдельно в окне выбранной площадки. На этом шаге файлы никуда не отправляются.', 'flow-note'),
      approval, createButton);
    go(3);
    show();
  }
  const initial = getBrief();
  history.onchange = () => run(async () => {
    ai.clear();
    if (!history.value) {
      invalidate();
      populate(initial);
      go(0);
    } else review(await api('wizard/review', {draft: history.value}));
  });
  next.onclick = () => {
    if (active < 2) {
      if (!active && (!topic.value.trim() || !name.value.trim())) {
        info.textContent = 'Укажите тематику и название сайта.';
        return;
      }
      if (active === 1) {
        for (const key of ['text','facts','faq','steps','notice','links']) {
          if (inputs[key === 'links' ? 'sources' : key === 'text' ? 'body' : key].value.trim()) choices[key].checked = true;
        }
      }
      go(active + 1);
      return;
    }
    run(async () => {
      if (image.files[0]) {
        const uploaded = await api('media', image.files[0], true);
        setImage(uploaded.name);
        image.value = '';
      }
      if (closed) return;
      const data = await api('wizard/prepare', {brief: getBrief(), ...ai.read()});
      if (closed) return;
      appendDraft({...data, created: new Date()});
      history.value = data.id;
      review(data);
    });
  };
  flow.append(draftList, menu, ...panels.map(item => item.panel), nav, info);
  flowDialog('Мастер создания сайта', flow, () => { closed = true; ai.clear(); check.replaceChildren(); });
  go(0);
});
