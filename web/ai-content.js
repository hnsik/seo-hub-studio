'use strict';

$('ai-content').onclick = action(async () => {
  await save();
  if (!state.project) return;
  const project = state.project;
  const slug = state.slug;
  const currentPage = activePage();
  const chosen = currentPage.blocks.find((item) => item.id === state.selected);
  const provider = selectFrom({openai: 'OpenAI', gemini: 'Google Gemini', anthropic: 'Anthropic Claude'});
  const operation = selectFrom({rewrite: 'Переписать', translate: 'Перевести', summarize: 'Сократить',
    expand: 'Расширить', generate: 'Написать новый текст'});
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
  const information = element('p');
  information.setAttribute('role', 'status');
  const compare = element('div', undefined, 'geo-fields');
  const history = element('select');
  const apply = element('button', 'Применить выбранный черновик', 'primary');
  const submit = element('button', 'Сгенерировать черновик');
  let entries = await api('ai/drafts/' + project.id);
  const game = element('select');
  game.add(new Option('Без карточки игры', ''));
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
    wrapper.append(input);
    return wrapper;
  }

  function renderDraft() {
    active = entries.find((draft) => draft.id === history.value) ?? null;
    compare.replaceChildren();
    apply.disabled = !active;
    if (!active) return;
    for (const [name, value] of [['Исходный текст', active.original], ['Черновик', active.candidate]]) {
      const view = element('textarea');
      view.readOnly = true;
      view.value = value;
      compare.append(label(name, view));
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
        provider: provider.value, operation: operation.value, field: field.value,
        key: key.value, model: model.value, language: language.value, goal: goal.value,
        game: game.value, max_tokens: Number(tokens.value), confirmed: consent.checked });
      entries = [draft, ...entries].slice(0, 50);
      listDrafts(draft.id);
    } catch (error) {
      information.textContent = error.message;
    } finally {
      consent.checked = false;
      key.value = '';
      submit.disabled = false;
      apply.disabled = !active;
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
  dialog('AI-редактор', [element('small', 'Передаётся текст выбранного поля и дополнительное задание. Перед применением проверьте черновик и факты.'),
    settings, label('Карточка игры для контекста (будет отправлена AI)', game), label('Дополнительное задание и материалы', goal),
    label('Разрешаю отправку текста и возможную оплату одного запроса провайдеру', consent),
    submit, label('История черновиков', history), information, compare, apply]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => { key.value = ''; $('dialog').classList.remove('geo-dialog'); }, { once: true });
  listDrafts('');
});
