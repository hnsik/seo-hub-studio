'use strict';

$('ai-content').onclick = action(() => openAiEditor());

async function openAiEditor(brief = null) {
  await save();
  if (!state.project) return;
  const project = state.project;
  const slug = state.slug;
  const currentPage = activePage();
  const chosen = currentPage.blocks.find((item) => item.id === state.selected);
  const visual = chosen?.image && Object.hasOwn(catalog.imageProcessing.formats, chosen.image.split('.').at(-1));
  const provider = selectFrom({openai: 'OpenAI', gemini: 'Google Gemini', anthropic: 'Anthropic Claude'});
  const datasets = await api('research');
  const dataset = selectFrom(Object.fromEntries(datasets.map((entry) => [entry.id, entry.name])));
  const datasetField = label('Семантическое ядро', dataset);
  dataset.onchange = () => { consent.checked = false; };
  const operation = selectFrom({rewrite: 'Переписать', translate: 'Перевести', summarize: 'Сократить', expand: 'Расширить',
    generate: 'Написать новый текст', ...(datasets.length ? {structure: 'Предложить структуру сайта по запросам'} : {}), ...(visual ? {describe_image: 'Описать изображение для ALT'} : {})});
  const field = selectFrom({
    ...(chosen ? {body: 'Текст выбранного блока', block_title: 'Заголовок выбранного блока',
      ...(chosen.image ? {alt: 'Alt изображения'} : {})} : {}),
    title: 'SEO-заголовок', description: 'Метаописание'
  });
  const model = element('input');
  model.placeholder = 'Идентификатор модели';
  const key = element('input');
  key.type = 'password';
  key.autocomplete = 'off';
  const language = element('input');
  language.value = currentPage.lang;
  language.maxLength = 32;
  const tokens = element('input');
  tokens.type = 'number';
  tokens.min = 64;
  tokens.max = 2000;
  tokens.value = 800;
  const goal = element('textarea');
  goal.maxLength = 2000;
  goal.placeholder = 'Тон, GEO, ключевые слова, подтверждённые факты и источники';
  const consent = element('input');
  consent.type = 'checkbox';
  const help = element('small');
  const picture = element('img', undefined, 'ai-image-preview');
  picture.alt = 'Изображение выбранного блока';
  const consentText = document.createTextNode('');
  const consentLabel = element('label');
  consentLabel.append(consentText, consent);
  const information = element('p');
  information.setAttribute('role', 'status');
  const compare = element('div', undefined, 'geo-fields');
  const history = element('select');
  const apply = element('button', 'Применить выбранный черновик', 'primary');
  const submit = element('button', 'Сгенерировать черновик');
  const cost = apiSpendQuote(project, provider, model, () => operation.value === 'describe_image' ? 'alt' : 'text', consent);
  let entries = await api('ai/drafts/' + project.id);
  const game = element('select');
  game.add(new Option('Без карточки игры', ''));
  const gameField = label('Карточка игры для контекста (будет отправлена AI)', game);
  const catalogGames = await api('games');
  for (const entry of catalogGames.items) game.add(new Option(entry.name, entry.id));
  let active = null;

  function selectFrom(values) {
    const select = element('select');
    for (const [code, name] of Object.entries(values)) select.add(new Option(name, code));
    return select;
  }

  function label(title, input) {
    const wrapper = element('label', title);
    input.setAttribute('aria-label', title);
    wrapper.append(input);
    return wrapper;
  }

  operation.onchange = () => {
    cost.reset();
    const describe = operation.value === 'describe_image';
    const structure = operation.value === 'structure';
    datasetField.hidden = !structure;
    if (describe) {
      field.value = 'alt';
      if (!picture.hasAttribute('src')) loadThumbnail(picture, chosen.image);
    }
    picture.hidden = !describe;
    game.disabled = gameField.hidden = field.disabled = describe || structure;
    consent.checked = false;
    consentText.data = describe
      ? 'Разрешаю отправку копии изображения, контекста и возможную оплату одного запроса провайдеру'
      : 'Разрешаю отправку текста и возможную оплату одного запроса провайдеру';
    help.textContent = describe
      ? 'Провайдер получит уменьшенную копию выбранного изображения. Перед применением проверьте описание.'
      : 'Передаётся текст выбранного поля и дополнительное задание. Перед применением проверьте черновик и факты.';
    if (structure) {
      help.textContent = 'Провайдер получит до 50 кластеров выбранного набора, до восьми запросов на кластер и ваше задание. План сохранится в истории.';
      consentText.data = 'Разрешаю отправку выбранного семантического ядра и возможную оплату запроса';
    }
    goal.placeholder = describe ? 'Необязательный контекст изображения на странице' : 'Тон, GEO, ключевые слова, подтверждённые факты и источники';
  };

  function renderDraft() {
    active = entries.find((draft) => draft.id === history.value) ?? null;
    compare.replaceChildren();
    apply.disabled = !active || active.field === 'structure';
    if (!active) return;
    for (const [name, value] of [['Исходный текст', active.original], ['Черновик', active.candidate]]) {
      const view = element('textarea');
      view.readOnly = true;
      view.value = value;
      compare.append(label(name, view));
    }
    if (active.field === 'structure') {
      information.textContent = `Структура сайта · кластеров ${active.included} из ${active.total} · ${active.model}`;
      return;
    }
    const current = (project.pages?.find((item) => item.slug === active.page) ?? project).blocks.find((item) => item.id === active.block);
    const caption = active.block ? (current?.title || 'Блок') : 'SEO';
    information.textContent = `${caption} · ${active.provider} / ${active.model}`;
  }

  function listDrafts(selected) {
    history.replaceChildren(new Option('Выберите черновик', ''));
    for (const draft of entries) {
      history.add(new Option(`${new Date(draft.created).toLocaleString('ru')} · ${draft.model} · ${draft.field}`, draft.id));
    }
    history.value = selected || '';
    renderDraft();
  }

  submit.onclick = async () => {
    submit.disabled = true;
    apply.disabled = true;
    information.textContent = 'Генерируем черновик…';
    try {
      const draft = await api('ai/generate', { id: project.id, revision: project.revision, block: chosen?.id, page: slug,
        provider: provider.value, operation: operation.value, dataset: dataset.value, field: field.value,
        key: key.value, model: model.value, language: language.value, goal: goal.value,
        game: game.disabled ? '' : game.value, max_tokens: Number(tokens.value), confirmed: consent.checked,
        budget_quote: cost.confirmation() });
      entries = [draft, ...entries].slice(0, 50);
      listDrafts(draft.id);
    } catch (error) {
      information.textContent = error.message;
    } finally {
      consent.checked = false;
      key.value = '';
      submit.disabled = false;
      apply.disabled = !active || active.field === 'structure';
    }
  };

  apply.onclick = async () => {
    if (!active) return;
    apply.disabled = true;
    try {
      const saved = await api('ai/apply', { id: project.id, revision: project.revision, draft: active.id });
      $('dialog').close();
      open(saved, active.page || '');
    } catch (error) {
      information.textContent = error.message;
      apply.disabled = false;
    }
  };
  history.onchange = renderDraft;
  const settings = element('div', undefined, 'geo-fields');
  settings.append(label('Провайдер', provider), label('Модель', model), label('Ключ API', key),
    label('Действие', operation), label('Поле', field), label('Язык', language), label('Макс. токенов ответа', tokens));
  if (brief) {
    if (brief.project !== project.id || brief.revision !== project.revision || brief.slug !== slug ||
        (brief.block && chosen?.id !== brief.block)) throw Error('Проверьте страницу и версию проекта.');
    operation.value = 'generate';
    field.value = brief.content_field;
    if (!field.value) throw Error('Поле недоступно для подготовки черновика.');
    goal.value = brief.candidate;
  }
  operation.onchange();
  dialog('AI-редактор', [help, settings, picture, gameField, datasetField, label('Дополнительное задание и материалы', goal), cost.panel, consentLabel,
    submit, label('История черновиков', history), information, compare, apply]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => { key.value = ''; $('dialog').classList.remove('geo-dialog'); }, { once: true });
  listDrafts('');
}
