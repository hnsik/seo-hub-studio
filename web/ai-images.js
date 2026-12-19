'use strict';

function aiImageComposer(project, {logo = false, initialPurpose = 'illustration', useImage}) {
  const options = catalog.aiImages;
  const panel = element('details', undefined, 'ai-image-composer');
  const controls = element('div', undefined, 'geo-fields');
  const review = element('div', undefined, 'ai-image-review');
  const summary = element('summary', logo ? 'Сгенерировать логотип с ИИ' : 'Сгенерировать изображение с ИИ');
  const status = element('p');
  status.setAttribute('role', 'status');

  function field(caption, control) {
    const label = element('label', caption);
    control.setAttribute('aria-label', caption);
    label.append(control);
    return label;
  }
  function select(entries) {
    const control = element('select');
    for (const [code, caption] of entries) control.add(new Option(caption, code));
    return control;
  }

  const provider = select(Object.entries(options.providers));
  const purpose = select(Object.entries(options.purposes));
  purpose.value = logo ? 'logo' : initialPurpose;
  purpose.disabled = logo;
  const ratio = select(options.ratios.map(value => [value, value]));
  const model = element('input');
  model.maxLength = 150;
  const key = element('input');
  Object.assign(key, {type: 'password', autocomplete: 'off', maxLength: 512});
  const prompt = element('textarea');
  prompt.maxLength = 3000;
  const consent = element('input');
  consent.type = 'checkbox';
  const cost = apiSpendQuote(project, provider, model, () => 'image', consent);
  const generate = element('button', 'Сгенерировать');
  generate.type = 'button';
  const image = element('img', undefined, 'ai-image-preview');
  image.alt = 'Предпросмотр сгенерированного изображения';
  const title = element('input');
  title.maxLength = 180;
  const rights = element('input');
  rights.maxLength = 500;
  const keep = element('button', logo ? 'Сохранить и выбрать для логотипа' : 'Сохранить в медиатеку');
  keep.type = 'button';
  let candidate;
  const active = () => panel.isConnected && $('dialog').open && state.project === project;
  image.onload = () => { if (candidate) keep.disabled = false; };
  image.onerror = () => {
    keep.disabled = true;
    status.textContent = 'Предпросмотр недоступен. Сгенерируйте изображение заново.';
  };

  generate.onclick = async () => {
    if (!consent.checked) {
      status.textContent = 'Подтвердите отправку описания и возможную оплату запроса.';
      return;
    }
    if (!model.value.trim() || !key.value.trim() || !prompt.value.trim()) {
      status.textContent = 'Заполните модель, ключ и описание изображения.';
      return;
    }
    const request = {id: project.id, provider: provider.value, model: model.value, key: key.value,
      purpose: purpose.value, ratio: ratio.value, prompt: prompt.value, confirmed: true, budget_quote: cost.confirmation()};
    candidate = undefined;
    keep.disabled = true;
    review.hidden = true;
    image.removeAttribute('src');
    generate.disabled = true;
    key.value = '';
    consent.checked = false;
    status.textContent = 'Провайдер создаёт изображение…';
    try {
      const draft = await api('ai/images/generate', request);
      if (!active()) return;
      candidate = draft.draft;
      const query = new URLSearchParams({project: project.id, draft: candidate});
      image.src = '/api/ai/images/preview?' + query;
      review.hidden = false;
      status.textContent = `${draft.width} × ${draft.height} px · ${Math.ceil(draft.size / 1024)} КиБ`;
    } catch (error) { status.textContent = error.message; }
    finally { generate.disabled = false; }
  };

  keep.onclick = async () => {
    if (!candidate || !active()) return;
    keep.disabled = generate.disabled = true;
    try {
      const saved = await api('ai/images/keep', {id: project.id, draft: candidate, title: title.value, rights: rights.value});
      if (!active()) return;
      await useImage(saved.filename);
      if (!active()) return;
      candidate = undefined;
      review.hidden = true;
      panel.open = false;
      status.textContent = '';
    } catch (error) { status.textContent = error.message; }
    finally { keep.disabled = !candidate; generate.disabled = false; }
  };

  controls.append(field('Провайдер изображений', provider), field('Модель изображения', model), field('Ключ API изображений', key),
    field('Назначение изображения', purpose), field('Пропорции изображения', ratio));
  review.append(image, field('Название копии', title), field('Права на использование копии', rights), keep);
  review.hidden = true;
  panel.append(summary, controls, field('Описание для генерации', prompt), cost.panel,
    field('Разрешаю отправку описания и возможную оплату одного запроса', consent), generate, status, review);
  $('dialog').addEventListener('close', () => { key.value = ''; }, {once: true});
  return panel;
}
