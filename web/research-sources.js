'use strict';

const geoSourceNames = {google: 'Google Search Console', yandex: 'Яндекс Вебмастер'};

function researchSourcePanel(onImported) {
  const panel = element('details');
  const form = element('form', undefined, 'geo-fields');
  const feedback = element('p');
  feedback.setAttribute('role', 'status');

  function field(caption, control) {
    const label = element('label', caption);
    label.append(control);
    return label;
  }
  function input(type, maxLength) {
    const node = element('input');
    node.type = type;
    if (maxLength) node.maxLength = maxLength;
    return node;
  }

  const provider = element('select');
  for (const [key, name] of Object.entries(geoSourceNames)) provider.add(new Option(name, key));
  const name = input('text', 140);
  const target = input('text', 300);
  const token = input('password', 4096);
  token.autocomplete = 'off';
  const language = input('text', 30);
  language.value = 'ru';
  const query = input('text', 500);
  const country = input('text', 1000);
  country.placeholder = 'BR, MX';
  const countryLabel = field('Страны отчёта', country);
  const region = element('select');
  const regionLabel = field('Регион Яндекс Вебмастера', region);
  const device = element('select');
  for (const [key, text] of Object.entries({all: 'Все', desktop: 'Компьютер', mobile: 'Смартфон', tablet: 'Планшет'})) {
    device.add(new Option(text, key));
  }
  const start = input('date');
  const end = input('date');
  for (const mandatory of [name, target, token, language, start, end]) mandatory.required = true;

  const restore = element('button', 'Подставить параметры выбранного отчёта');
  restore.type = 'button';
  restore.hidden = true;
  const submit = element('button', 'Загрузить отчёт API');
  submit.type = 'submit';
  const note = element('small');
  let source = null;
  let regionOptions = null;

  async function selectProvider() {
    const yandex = provider.value === 'yandex';
    target.placeholder = yandex ? 'https:example.org:443' : 'sc-domain:example.org';
    countryLabel.hidden = country.disabled = yandex;
    regionLabel.hidden = region.disabled = !yandex;
    note.textContent = yandex
      ? 'Яндекс возвращает дневные наблюдения за доступные последние две недели. Спрос и статистика сайта выводятся отдельными полями.'
      : 'По каждой фразе, стране и устройству возвращается статистика сайта за выбранный период. Частотность здесь не заполняется.';
    if (yandex && !regionOptions) {
      regionOptions = api('research/source-options').then(options => {
        region.replaceChildren(...options.yandex_regions.map(item => new Option(item.name, item.id)));
      }).catch(error => {
        regionOptions = null;
        throw error;
      });
    }
    if (yandex) await regionOptions;
  }

  provider.onchange = () => selectProvider().catch(error => { feedback.textContent = error.message; });
  restore.onclick = async () => {
    if (!source) return;
    const current = source;
    try {
      provider.value = current.provider;
      await selectProvider();
      target.value = current.target;
      language.value = current.language;
      start.value = current.start;
      end.value = current.end;
      query.value = current.query || '';
      country.value = current.country || '';
      if (current.region_id) region.value = String(current.region_id);
      device.value = current.device;
      name.value = current.name;
      token.value = '';
      token.focus();
      feedback.textContent = 'Параметры восстановлены. Введите действующий токен для нового отчёта.';
    } catch (error) { feedback.textContent = error.message; }
  };

  form.onsubmit = async event => {
    event.preventDefault();
    submit.disabled = restore.disabled = true;
    feedback.textContent = 'Запрашиваем отчёт…';
    try {
      if (provider.value === 'yandex') await selectProvider();
      const report = await api('research/source', {
        provider: provider.value, target: target.value, token: token.value, name: name.value,
        language: language.value, query: query.value, country: country.value, device: device.value,
        start: start.value, end: end.value, region_id: Number(region.value)
      });
      await onImported(report.id);
      feedback.textContent = `Отчёт сохранён. Наблюдений: ${report.source.rows}.`;
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      token.value = '';
      submit.disabled = restore.disabled = false;
    }
  };

  form.append(field('Источник GEO', provider), field('Название отчёта API', name),
    field('Ресурс поисковой системы', target), field('OAuth Access Token', token),
    field('Язык исследования', language), field('Фраза в запросе', query), countryLabel, regionLabel,
    field('Устройство отчёта', device), field('Период API от', start), field('Период API до', end), submit, restore);
  panel.append(element('summary', 'Загрузить данные поисковой системы'), note, form, feedback);
  selectProvider().catch(error => { feedback.textContent = error.message; });
  return {panel, setSource(metadata) {
    source = metadata;
    restore.hidden = !source;
  }};
}
