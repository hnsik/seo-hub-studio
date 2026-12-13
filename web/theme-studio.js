'use strict';

$('theme-studio').onclick = action(async () => {
  await save();
  const current = state.project;
  if (!current) return;
  const [library, presets] = await Promise.all([api('library'), api('themes/presets')]);
  const projects = library.projects.filter(item => item.id === current.id || !item.archived);
  const reference = item => ({id: item.id, revision: item.revision});
  const root = $('dialog');
  const info = element('p');
  info.setAttribute('role', 'status');
  const content = element('div');
  const description = element('div', undefined, 'geo-fields');
  const remote = element('div', undefined, 'geo-fields');
  const generate = element('button', 'Создать тему', 'primary');
  const result = element('section');
  const saved = element('select');
  const provider = element('select');
  for (const [id, name] of Object.entries({local: 'Локально по цветам и тексту', openai: 'OpenAI',
    gemini: 'Google Gemini', anthropic: 'Anthropic Claude'})) provider.add(new Option(name, id));
  function field(box, title, input = element('input')) {
    const label = element('label', title);
    input.setAttribute('aria-label', title);
    label.append(input);
    box.append(label);
    return input;
  }
  field(description, 'Сохранённая тема', saved);
  saved.add(new Option('Новая тема', ''));
  for (const item of presets) saved.add(new Option(item.name, item.id));
  field(description, 'Способ создания', provider);
  const game = field(description, 'Название игры');
  game.maxLength = 140;
  const topic = field(description, 'Описание тематики');
  topic.maxLength = 700;
  const goal = field(description, 'Пожелания к теме', element('textarea'));
  goal.maxLength = 2000;
  const palette = field(description, 'Палитра до трёх цветов');
  palette.placeholder = '#126452 #3db899 #457ddd';
  const image = field(description, 'Изображение или снимок экрана');
  image.type = 'file';
  image.accept = 'image/png,image/jpeg,image/webp';
  const model = field(remote, 'Модель');
  const key = field(remote, 'Ключ API');
  key.type = 'password';
  key.autocomplete = 'off';
  const consent = field(remote, 'Разрешаю отправить текст и палитру. Согласен с возможной оплатой одного запроса.');
  consent.type = 'checkbox';
  const cost = apiSpendQuote(current, provider, model, () => 'text', consent);
  remote.append(cost.panel);
  const explanation = element('small');
  const adjustMode = () => {
    remote.hidden = provider.value === 'local';
    explanation.textContent = remote.hidden
      ? 'Локально текст задаёт повторяемую комбинацию стилей. Для интерпретации задания выберите AI-провайдера.'
      : 'Из изображения извлекаются цвета на компьютере. Сам файл не передаётся провайдеру.';
    key.value = '';
    consent.checked = false;
    cost.reset();
  };
  adjustMode();
  provider.onchange = adjustMode;
  content.append(description, explanation, remote, generate, result);
  let revision = 0;
  function clearResult() {
    ++revision;
    result.replaceChildren();
    consent.checked = false;
    info.textContent = '';
  }
  for (const input of [game, topic, goal, palette, image, provider]) input.addEventListener('input', () => {
    saved.value = '';
    clearResult();
  });
  for (const input of [model, key]) input.oninput = () => { consent.checked = false; };
  function display({theme, ratios, palette: colors = []}) {
    clearResult();
    const swatches = element('div', undefined, 'segments');
    for (const [field, title] of Object.entries({background: 'Фон', gradient: 'Градиент', card: 'Карточки',
      accent: 'Кнопки', text: 'Текст', paragraph: 'Абзацы'})) {
      const sample = element('input');
      sample.type = 'color';
      sample.disabled = true;
      sample.value = theme[field];
      const label = element('label', title + ' ' + sample.value);
      label.prepend(sample);
      swatches.append(label);
    }
    const ratiosLine = element('p', 'Контраст текста ' + ratios.text + ' к 1, абзацев ' + ratios.paragraph +
      ' к 1, надписи на кнопке ' + ratios.button + ' к 1.');
    const effects = {fade: 'появление', slide: 'сдвиг', scale: 'масштаб', none: 'нет'};
    const shadows = {soft: 'мягкая', strong: 'выраженная', none: 'нет'};
    const fonts = {system: 'системный', serif: 'с засечками', mono: 'моноширинный'};
    const details = element('p', 'Шрифт ' + fonts[theme.font] + ' · тень ' + shadows[theme.shadow] +
      ' · скругление ' + theme.radius + ' px · анимация ' + effects[theme.effect]);
    const saveTools = element('div', undefined, 'geo-fields');
    const name = field(saveTools, 'Название пресета темы');
    name.maxLength = 80;
    const saveButton = element('button', 'Сохранить пресет темы');
    saveTools.append(saveButton);
    saveButton.onclick = async () => {
      saveButton.disabled = true;
      try {
        const item = await api('themes/save', {name: name.value, theme});
        presets.push(item);
        saved.add(new Option(item.name, item.id));
        if (!saveButton.isConnected) return;
        saved.value = item.id;
        info.textContent = 'Тема сохранена.';
      } catch (error) { info.textContent = error.message; }
      finally { saveButton.disabled = false; }
    };
    const selector = element('div', undefined, 'geo-fields');
    const page = field(selector, 'Предпросмотр проекта', element('select'));
    const list = element('div', undefined, 'geo-fields');
    const checks = projects.map(item => {
      page.add(new Option(item.name, item.id));
      const box = field(list, item.name + ' · версия ' + item.revision);
      box.type = 'checkbox';
      box.checked = item.id === current.id;
      return {box, item};
    });
    page.value = current.id;
    const frameBox = element('div');
    const confirm = field(selector, 'Подтверждаю применение темы к отмеченным проектам');
    confirm.type = 'checkbox';
    list.onchange = () => { confirm.checked = false; };
    const apply = element('button', 'Применить тему', 'primary');
    function showPage() {
      const token = ++revision;
      apply.disabled = true;
      const frame = element('iframe', undefined, 'template-preview');
      frame.title = 'Предпросмотр темы';
      frame.onload = () => {
        if (revision !== token) return;
        if (!frame.contentDocument?.querySelector('body.site')) {
          info.textContent = 'Не удалось показать тему. Обновите список проектов.';
          return;
        }
        frame.contentDocument.addEventListener('click', e => {
          if (e.target.closest?.('a[href]')) e.preventDefault();
        });
        apply.disabled = false;
      };
      const item = projects.find(project => project.id === page.value);
      frame.src = '/api/themes/view?' + new URLSearchParams({...reference(item), theme: JSON.stringify(theme)});
      frameBox.replaceChildren(frame);
    }
    page.onchange = showPage;
    apply.onclick = async () => {
      const selected = checks.filter(row => row.box.checked).map(row => reference(row.item));
      if (!confirm.checked || !selected.length || selected.length > 10) {
        info.textContent = 'Выберите от 1 до 10 проектов и подтвердите применение.';
        return;
      }
      const inputs = [...content.querySelectorAll('input,button,select,textarea')].filter(item => !item.disabled);
      inputs.forEach(item => { item.disabled = true; });
      try {
        const updates = await api('themes/apply', {projects: selected, theme, confirmed: true});
        catalog = await api('library');
        if (!content.isConnected || !root.open) return;
        if (selected.some(item => item.id === current.id)) {
          const project = await api('project/' + current.id);
          if (state.project === current && !state.dirty) open(project, state.slug, true);
        } else displayProjects();
        if (content.isConnected && root.open) root.close();
        status('Обновлено проектов — ' + updates.length + '. Копии доступны в разделе «Массовое оформление».');
      } catch (error) { info.textContent = error.message; }
      finally { inputs.forEach(item => { item.disabled = false; }); }
    };
    if (colors.length) result.append(element('p', 'Исходные цвета · ' + colors.join(' · ')));
    result.append(swatches, details, ratiosLine, element('small', 'Контраст рассчитан для базовых поверхностей темы. Индивидуальные стили блоков, цвета устройств и режим движения сохраняются. Проверьте страницы перед публикацией.'),
      saveTools, element('h3', 'Проекты для применения'), list, selector, frameBox, apply);
    showPage();
  }
  saved.onchange = () => {
    const preset = presets.find(item => item.id === saved.value);
    key.value = '';
    if (preset) display(preset);
    else clearResult();
  };
  generate.onclick = async () => {
    const controls = [...content.querySelectorAll('button, input, textarea, select')].filter(item => !item.disabled);
    controls.forEach(item => { item.disabled = true; });
    try {
      const data = {project: reference(current), game: game.value, description: topic.value,
        goal: goal.value, palette: palette.value, provider: provider.value};
      if (provider.value !== 'local') Object.assign(data, {model: model.value, key: key.value,
        confirmed: consent.checked, budget_quote: cost.confirmation()});
      key.value = '';
      clearResult();
      saved.value = '';
      info.textContent = 'Подготовка темы…';
      if (image.files[0]) data.image = await reconstructionImage(image.files[0]);
      if (!root.open || !content.isConnected) return;
      const proposal = await api('themes/generate', data);
      if (root.open && content.isConnected) display(proposal);
    } catch (error) { info.textContent = error.message; }
    finally {
      controls.forEach(item => { item.disabled = false; });
      cost.reset();
    }
  };
  dialog('Генератор тем', [content, info]);
  root.classList.add('geo-dialog');
  root.addEventListener('close', () => {
    key.value = '';
    image.value = '';
    clearResult();
    root.classList.remove('geo-dialog');
  }, {once: true});
});
