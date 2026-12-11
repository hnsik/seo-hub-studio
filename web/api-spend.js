'use strict';

function apiMoney(amount, precision) {
  return (amount / precision).toLocaleString('ru', {minimumFractionDigits: 2, maximumFractionDigits: 6});
}

function apiSpendQuote(project, provider, model, operation, consent) {
  const panel = element('div');
  const check = element('button', 'Проверить стоимость запроса');
  const result = element('small');
  let cached;
  function reset() {
    cached = undefined;
    result.textContent = '';
  }
  provider.addEventListener('change', reset);
  model.addEventListener('input', reset);
  const key = () => ({id: project?.id, provider: provider.value, model: model.value.trim(), operation: operation()});
  check.disabled = !project;
  check.onclick = async () => {
    const selected = key();
    check.disabled = true;
    cached = undefined;
    consent.checked = false;
    try {
      if (!selected.model) throw Error('Укажите точную модель для оценки.');
      const {estimate} = await api('spend/quote', selected);
      if (JSON.stringify(selected) !== JSON.stringify(key())) return;
      cached = {selected, estimate};
      result.textContent = estimate ? `Резерв ${apiMoney(estimate.micros, 1000000)} ${estimate.currency}`
        : 'Локальная оценка для этой операции не настроена.';
    } catch (error) {
      result.textContent = error.message;
    } finally { check.disabled = false; }
  };
  panel.append(check, result);
  return {panel, reset, confirmation() {
    return cached && JSON.stringify(cached.selected) === JSON.stringify(key()) ? cached.estimate?.confirmation : undefined;
  }};
}

$('api-spend').onclick = action(async () => {
  const project = state.project;
  if (!project) return;
  let offset = 0;
  let report = await api('spend/report', {id: project.id, offset});
  const status = element('p');
  status.setAttribute('role', 'status');
  const totals = element('ul');
  const prices = element('ul');
  const limits = element('ul');
  const operations = element('div', undefined, 'deployments');
  const nav = element('div', undefined, 'segments');
  const states = {reserved: 'Зарезервировано', estimated: 'Ответ получен, расход по оценке',
    uncertain: 'Ответ не подтверждён', settled: 'Сверено'};

  function label(caption, control) {
    const row = element('label', caption);
    row.append(control);
    return row;
  }
  function select(entries) {
    const control = element('select');
    for (const [value, name] of entries) control.add(new Option(name, value));
    return control;
  }
  function amountField() {
    const field = element('input');
    field.inputMode = 'decimal';
    return field;
  }
  function currencyField() {
    const field = element('input');
    field.value = 'USD';
    field.maxLength = 3;
    return field;
  }

  const rateProvider = select(Object.entries(report.providers));
  const rateModel = element('input');
  rateModel.maxLength = 150;
  const rateOperation = select(Object.entries(report.operations));
  const rateCurrency = currencyField();
  const rateAmount = amountField();
  const saveRate = element('button', 'Сохранить оценку');
  const rate = () => report.rates.find((row) => row.provider === rateProvider.value && row.model === rateModel.value.trim()
    && row.operation === rateOperation.value);
  function loadRate() {
    const found = rate();
    rateCurrency.value = found?.currency || 'USD';
    rateAmount.value = found?.micros == null ? '' : String(found.micros / 1000000);
  }
  rateProvider.onchange = rateModel.onchange = rateOperation.onchange = loadRate;
  const pricing = element('section');
  pricing.append(element('h3', 'Оценка одного запроса'), label('Провайдер оценки', rateProvider),
    label('Модель оценки', rateModel), label('Тип операции', rateOperation), label('Валюта оценки', rateCurrency),
    label('Оценка стоимости', rateAmount), saveRate, prices);

  const scope = select([['project', 'Выбранный проект'], ['provider', 'Провайдер во всей рабочей области']]);
  const capProvider = select(Object.entries(report.providers));
  const capProviderLabel = label('Провайдер лимита', capProvider);
  const period = select(Object.entries(report.periods));
  const capCurrency = currencyField();
  const capAmount = amountField();
  const saveCap = element('button', 'Сохранить лимит API');
  const subject = () => scope.value === 'project' ? project.id : capProvider.value;
  const cap = () => report.limits.find((row) => row.scope === scope.value && row.subject === subject()
    && row.period === period.value && row.currency === capCurrency.value.trim().toUpperCase());
  function loadCap() {
    capProviderLabel.hidden = scope.value !== 'provider';
    const found = cap();
    capAmount.value = found?.cents == null ? '' : String(found.cents / 100);
  }
  scope.onchange = capCurrency.onchange = capProvider.onchange = period.onchange = loadCap;
  const budgets = element('section');
  budgets.append(element('h3', 'Лимиты расходов'), label('Область лимита', scope), capProviderLabel,
    label('Период лимита', period), label('Валюта лимита', capCurrency), label('Сумма лимита', capAmount),
    saveCap, limits);

  async function submit(button, route, data, success) {
    button.disabled = true;
    try {
      await api('spend/' + route, {id: project.id, ...data});
      await refresh();
      status.textContent = success;
    } catch (error) {
      status.textContent = error.message;
    } finally { button.disabled = false; }
  }
  saveRate.onclick = () => submit(saveRate, 'rate', {provider: rateProvider.value, model: rateModel.value.trim(),
    operation: rateOperation.value, currency: rateCurrency.value.trim().toUpperCase(),
    amount: rateAmount.value.trim(), revision: rate()?.revision ?? 0}, 'Оценка сохранена.');
  saveCap.onclick = () => submit(saveCap, 'limit', {scope: scope.value, provider: capProvider.value, period: period.value,
    currency: capCurrency.value.trim().toUpperCase(), amount: capAmount.value.trim(), revision: cap()?.revision ?? 0},
  'Лимит сохранён.');

  function render() {
    prices.replaceChildren(...report.rates.filter((row) => row.micros !== null).map((row) => {
      const item = element('li');
      const selectRate = element('button', `${report.providers[row.provider]} · ${row.model} · ${report.operations[row.operation]} · ${apiMoney(row.micros, 1000000)} ${row.currency}`);
      selectRate.onclick = () => {
        rateProvider.value = row.provider;
        rateModel.value = row.model;
        rateOperation.value = row.operation;
        loadRate();
      };
      item.append(selectRate);
      return item;
    }));
    totals.replaceChildren(...report.totals.map((row) => element('li',
      `${report.providers[row.provider]} · ${row.currency} · факт сегодня ${apiMoney(row.actual_today_cents, 100)} · факт за месяц ${apiMoney(row.actual_month_cents, 100)} · ожидают сверки ${apiMoney(row.pending_micros, 1000000)}`)));
    limits.replaceChildren(...report.limits.filter((row) => row.cents !== null).map((row) => {
      const name = row.scope === 'project' ? 'Проект' : report.providers[row.subject];
      return element('li', `${name} · ${report.periods[row.period]} · ${row.currency} · остаток ${apiMoney(row.remaining_micros, 1000000)} из ${apiMoney(row.cents, 100)}`);
    }));
    operations.replaceChildren();
    for (const row of report.events) {
      const card = element('details');
      card.append(element('summary', `${row.day} · ${report.providers[row.provider]} · ${report.operations[row.operation]} · ${states[row.state]}`),
        element('p', `${row.model} · оценка ${apiMoney(row.estimate, 1000000)} ${row.currency}`));
      if (row.actual !== null) card.append(element('p', `Фактически ${apiMoney(row.actual, 100)} ${row.currency}`));
      if (row.settle_allowed) {
        const actual = amountField();
        const confirm = element('input');
        confirm.type = 'checkbox';
        const finish = element('button', 'Записать фактический расход');
        finish.disabled = true;
        confirm.onchange = () => { finish.disabled = !confirm.checked; };
        finish.onclick = () => submit(finish, 'settle', {event: row.id, actual: actual.value.trim(), confirmed: confirm.checked},
          'Фактический расход записан.');
        card.append(label('Сумма из отчёта провайдера', actual), label('Подтверждаю сумму по отчёту', confirm), finish);
      }
      operations.append(card);
    }
    if (!report.events.length) operations.append(element('p', 'Операций с оценкой пока нет.'));
    nav.replaceChildren();
    for (const [text, move, disabled] of [['Назад', -40, offset === 0], ['Далее', 40, offset + 40 >= report.total]]) {
      const button = element('button', text);
      button.disabled = disabled;
      button.onclick = () => { offset += move; refresh().catch((error) => { status.textContent = error.message; }); };
      nav.append(button);
    }
    loadRate();
    loadCap();
  }
  async function refresh() {
    report = await api('spend/report', {id: project.id, offset});
    render();
  }
  render();
  dialog('Лимиты API', [element('p', project.name + ' · ' + report.utc_day + ' UTC'),
    pricing, budgets, element('small', 'Пустая сумма снимает настройку. Лимит 0 блокирует расходы.'),
    status, element('h3', 'Расходы по провайдерам'), totals, element('h3', 'Операции проекта'), operations, nav]);
});
