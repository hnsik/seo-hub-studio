'use strict';

$('design-assistant').onclick = action(async () => {
  await save();
  const project = state.project;
  if (!project) return;
  const root = $('dialog');
  const target = {id: project.id, revision: project.revision, page: state.slug};
  const form = element('div');
  const changes = element('ul');
  const info = element('p');
  info.setAttribute('role', 'status');
  const settings = element('div', undefined, 'geo-fields');
  const remote = element('div', undefined, 'geo-fields');
  const review = element('div');
  const actions = element('div', undefined, 'segments');
  const provider = element('select');
  for (const [value, name] of Object.entries({local: 'Локальные команды', openai: 'OpenAI',
    gemini: 'Google Gemini', anthropic: 'Anthropic Claude'})) provider.add(new Option(name, value));
  function field(title, input) {
    const label = element('label', title);
    input.setAttribute('aria-label', title);
    label.append(input);
    return label;
  }
  const goal = element('textarea');
  goal.rows = 4;
  goal.maxLength = 2000;
  goal.placeholder = 'Сделай фон темнее';
  const model = element('input');
  const key = element('input');
  key.type = 'password';
  key.autocomplete = 'off';
  const consent = element('input');
  consent.type = 'checkbox';
  const cost = apiSpendQuote(project, provider, model, () => 'text', consent);
  remote.append(field('Модель', model), field('Ключ API', key), cost.panel,
    field('Разрешаю отправить задание, фон, акцент, шрифт и количество блоков по типам. Согласен с возможной оплатой одного запроса.', consent));
  const examples = element('div', undefined, 'segments');
  for (const example of ['Сделай фон темнее', 'Измени основной цвет на изумрудный', 'Увеличь главный баннер',
    'Добавь таблицу характеристик', 'Перемести FAQ', 'Перемести FAQ вниз', 'Сделай мобильную версию компактнее',
    'Измени шрифт', 'Добавь страницу Контакты', 'Переработай дизайн в авиационной тематике']) {
    const button = element('button', example);
    button.onclick = () => {
      consent.checked = false;
      goal.value = [goal.value.trim(), example].filter(Boolean).join('\n');
    };
    examples.append(button);
  }
  const hint = element('small', 'Добавляйте по одной команде на строку, до 12 команд. Можно указать свои значения, например «Фон #142340», «Акцент #155090», «Текст #f9fbff», «Шрифт mono», «Добавь страницу Контакты».');
  const generate = element('button', 'Подготовить изменения', 'primary');
  function reset() {
    key.value = '';
    consent.checked = false;
    remote.hidden = provider.value === 'local';
    hint.hidden = !remote.hidden;
    cost.reset();
  }
  provider.onchange = reset;
  for (const item of [goal, model, key]) item.oninput = () => { consent.checked = false; };
  reset();
  settings.append(field('Режим', provider), field('Команды дизайна', goal));
  form.append(settings, hint, examples, remote, generate);
  const screens = element('div', undefined, 'mobile-plan-screens');
  const width = element('select');
  for (const value of [390, 768, 1366]) width.add(new Option(value + ' px', value));
  const location = element('select');
  const original = element('section', undefined, 'mobile-plan-screen');
  const proposed = element('section', undefined, 'mobile-plan-screen');
  screens.append(original, proposed);
  const reject = element('button', 'Отклонить изменения');
  const accept = element('button', 'Применить с сохранением версии', 'primary');
  actions.append(reject, accept);
  const choices = element('div', undefined, 'geo-fields');
  choices.append(field('Страница предпросмотра', location), field('Ширина макета', width));
  review.append(element('h3', 'Изменения в версии ' + target.revision), changes, choices, screens, actions);
  review.hidden = true;
  let token;
  let closed = false;
  let version = 0;
  function requestView() {
    const slug = location.value;
    const current = ++version;
    accept.disabled = true;
    info.textContent = 'Подготовка предпросмотра…';
    function addFrame(section, title, url) {
      const frame = element('iframe');
      frame.title = title;
      frame.style.width = width.value + 'px';
      frame.onload = () => {
        if (current !== version || closed) return;
        const doc = frame.contentDocument;
        if (!doc?.querySelector('body.site')) {
          info.textContent = 'Не удалось открыть предпросмотр. Подготовьте изменения повторно.';
          return;
        }
        doc.addEventListener('click', event => {
          if (event.target.closest?.('a[href]')) event.preventDefault();
        });
        if (section === proposed) {
          accept.disabled = false;
          info.textContent = 'При применении исходная версия сохранится в истории проекта.';
        }
      };
      frame.src = url;
      section.replaceChildren(element('h3', title), frame);
    }
    original.hidden = slug !== target.page;
    if (!original.hidden) addFrame(original, 'До изменений', '/preview/' + project.id + '?' +
      new URLSearchParams({page: slug, version: target.revision}));
    addFrame(proposed, 'Предложенный дизайн', '/api/design-assistant/view?' + new URLSearchParams({draft: token, page: slug}));
  }
  width.onchange = location.onchange = requestView;
  async function discard() {
    const draft = token;
    token = null;
    ++version;
    original.replaceChildren();
    proposed.replaceChildren();
    if (draft) await api('design-assistant/discard', {draft}).catch(() => {});
  }
  reject.onclick = () => {
    discard();
    review.hidden = true;
    location.disabled = width.disabled = false;
    form.hidden = false;
    info.textContent = 'Предложение отклонено. Проект сохранён без изменений.';
  };
  generate.onclick = async () => {
    if (!goal.value.trim()) {
      info.textContent = 'Введите команду или выберите пример.';
      return;
    }
    const controls = [...form.querySelectorAll('button, input, select, textarea')].filter(item => !item.disabled);
    controls.forEach(item => { item.disabled = true; });
    info.textContent = 'Подготовка плана…';
    try {
      const payload = {...target, goal: goal.value, provider: provider.value};
      if (provider.value !== 'local') Object.assign(payload, {model: model.value, key: key.value,
        confirmed: consent.checked, budget_quote: cost.confirmation()});
      key.value = '';
      consent.checked = false;
      const plan = await api('design-assistant/prepare', payload);
      token = plan.draft;
      if (closed) return discard();
      changes.replaceChildren(...plan.changes.map(text => element('li', text)));
      location.replaceChildren(...plan.pages.map(slug => new Option(slug ? slug + '.html' : 'Главная', slug)));
      form.hidden = true;
      review.hidden = false;
      requestView();
    } catch (error) { info.textContent = error.message; }
    finally {
      controls.forEach(item => { item.disabled = false; });
      cost.reset();
    }
  };
  accept.onclick = async () => {
    reject.disabled = accept.disabled = location.disabled = width.disabled = true;
    const slug = location.value;
    try {
      const saved = await api('design-assistant/apply', {...target, draft: token, confirmed: true});
      token = null;
      if (!closed) root.close();
      if (state.project === project && !state.dirty) open(saved, slug, true);
    } catch (error) {
      info.textContent = error.message;
      reject.disabled = false;
    }
  };
  dialog('Помощник по дизайну', [form, review, info]);
  root.classList.add('geo-dialog');
  root.addEventListener('close', () => {
    closed = true;
    key.value = '';
    root.classList.remove('geo-dialog');
    discard();
  }, {once: true});
});
