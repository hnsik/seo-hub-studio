'use strict';

$('finance').onclick = action(async () => {
  const project = state.project;
  if (!project) return;
  const month = element('input');
  month.type = 'month';
  const today = new Date();
  const local = new Date(today - today.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
  month.value = local.slice(0, 7);
  const inputs = {};
  const editing = element('div', undefined, 'geo-fields');
  const results = element('div', undefined, 'deployments');
  const nav = element('div', undefined, 'segments');
  const statusLine = element('p');
  statusLine.setAttribute('role', 'status');
  const budgetCurrency = element('input');
  budgetCurrency.value = 'USD';
  budgetCurrency.maxLength = 3;
  const budgetAmount = element('input');
  budgetAmount.inputMode = 'decimal';
  const saveBudget = element('button', 'Сохранить месячный бюджет');
  const budgetResults = element('ul');
  const budgets = element('section');
  let savedBudgets = [];
  let budgetMonth = '';
  const kinds = {cost: 'Фактический расход', estimate: 'Оценка расходов', revenue: 'Доход'};
  const categories = {domain: 'Домен', hosting: 'Хостинг', seo: 'SEO API', ai: 'AI API',
    content: 'Контент', design: 'Дизайн', other: 'Прочее'};
  let offset = 0;
  let sequence = 0;

  function label(title, input) {
    const row = element('label', title);
    row.append(input);
    return row;
  }

  for (const [key, title, type, value, options] of [
    ['day', 'Дата', 'date', local], ['kind', 'Тип', '', 'cost', kinds], ['category', 'Категория', '', 'other', categories],
    ['currency', 'Валюта', 'text', 'USD'], ['amount', 'Сумма', 'text', ''], ['clicks', 'Клики', 'number', ''],
    ['conversions', 'Конверсии', 'number', ''], ['note', 'Примечание', 'text', '']
  ]) {
    const input = element(options ? 'select' : 'input');
    if (options) for (const [id, caption] of Object.entries(options)) input.add(new Option(caption, id));
    else input.type = type;
    input.value = value;
    inputs[key] = input;
    editing.append(label(title, input));
  }

  const money = (value) => (value / 100).toLocaleString('ru', {minimumFractionDigits: 2, maximumFractionDigits: 2});
  const selectedBudget = () => savedBudgets.find((row) => row.currency === budgetCurrency.value.trim().toUpperCase());
  function loadBudgetAmount() {
    const budget = selectedBudget();
    budgetAmount.value = budget?.amount ? (budget.amount / 100).toFixed(2) : '';
  }
  budgetCurrency.onchange = loadBudgetAmount;
  budgets.append(element('h3', 'Месячные бюджеты'), label('Валюта бюджета', budgetCurrency),
    label('Лимит расходов', budgetAmount), element('small', 'Пустое поле снимает лимит для выбранной валюты.'),
    saveBudget, budgetResults);
  saveBudget.disabled = true;
  saveBudget.onclick = async () => {
    if (budgetMonth !== month.value) return;
    const currency = budgetCurrency.value.trim().toUpperCase();
    saveBudget.disabled = true;
    try {
      await api('finance/budget', {id: project.id, month: budgetMonth, currency, amount: budgetAmount.value.trim(),
        revision: selectedBudget()?.revision ?? 0});
      await refresh();
      statusLine.textContent = 'Месячный бюджет сохранён.';
    } catch (error) { showError(error); }
    finally { saveBudget.disabled = budgetMonth !== month.value; }
  };
  async function refresh() {
    const generation = ++sequence;
    const viewedMonth = month.value;
    const data = await api('finance/report', {id: project.id, month: viewedMonth, offset});
    if (generation !== sequence) return;
    budgetMonth = viewedMonth;
    savedBudgets = data.budgets;
    loadBudgetAmount();
    saveBudget.disabled = false;
    budgetResults.replaceChildren(...savedBudgets.filter((row) => row.amount !== null).map((row) => {
      const balance = row.remaining < 0 ? 'перерасход ' + money(-row.remaining) : 'остаток ' + money(row.remaining);
      return element('li', `${row.currency} · лимит ${money(row.amount)} · расходы ${money(row.spent)} · ${balance}`);
    }));
    results.replaceChildren();
    nav.replaceChildren();
    for (const item of data.actual_costs) {
      results.append(element('p', `${item.currency} · расходы сегодня (UTC) ${money(item.today)} · расходы проекта за весь период ${money(item.lifetime)}`));
    }
    for (const item of data.totals) {
      const line = `${item.currency} · расходы ${money(item.cost)} · оценка ${money(item.estimate)} · доход ${money(item.revenue)} · чистая прибыль ${money(item.profit)}`;
      results.append(element('strong', line), element('small', `ROI: ${item.roi === null ? '—' : item.roi + '%'} · EPC: ${item.epc ?? '—'} · конверсии: ${item.conversions}`));
    }
    for (const item of data.entries) {
      results.append(element('p', `${item.day} · ${kinds[item.kind]} · ${categories[item.category]} · ${money(item.amount)} ${item.currency}${item.note ? ' · ' + item.note : ''}`));
    }
    if (!data.total) results.append(element('p', 'За этот месяц операций нет.'));
    for (const [caption, delta, disabled] of [['Назад', -40, offset === 0], ['Далее', 40, offset + 40 >= data.total]]) {
      const button = element('button', caption);
      button.disabled = disabled;
      button.onclick = () => { offset += delta; refresh().catch(showError); };
      nav.append(button);
    }
  }
  function showError(error) { statusLine.textContent = error.message; }
  const add = element('button', 'Записать операцию', 'primary');
  add.onclick = async () => {
    add.disabled = true;
    try {
      await api('finance/add', {id: project.id, ...Object.fromEntries(Object.entries(inputs).map(([key, node]) => [key, node.value]))});
      month.value = inputs.day.value.slice(0, 7);
      offset = 0;
      inputs.amount.value = inputs.note.value = inputs.clicks.value = inputs.conversions.value = '';
      statusLine.textContent = 'Операция записана.';
      await refresh();
    } catch (error) { showError(error); }
    finally { add.disabled = false; }
  };
  const exportButton = element('button', 'Скачать CSV');
  const excelButton = element('button', 'Скачать Excel');
  async function downloadReport(route, filename) {
    try {
      const blob = await api('finance/' + route, {id: project.id});
      const url = URL.createObjectURL(blob);
      const link = element('a');
      link.href = url;
      link.download = filename;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
    } catch (error) { showError(error); }
  }
  exportButton.onclick = () => downloadReport('export', 'finance.csv');
  excelButton.onclick = () => downloadReport('export-xlsx', 'finance.xlsx');
  const file = element('input');
  file.type = 'file';
  file.accept = '.csv,text/csv';
  const upload = element('button', 'Добавить операции из CSV');
  upload.onclick = async () => {
    if (!file.files.length) { showError(Error('Выберите CSV.')); return; }
    upload.disabled = true;
    try {
      const result = await api('finance/import?id=' + encodeURIComponent(project.id), file.files[0], true);
      file.value = '';
      offset = 0;
      await refresh();
      statusLine.textContent = 'Добавлено операций: ' + result.imported;
    } catch (error) { showError(error); }
    finally { upload.disabled = false; }
  };
  month.onchange = () => { offset = 0; saveBudget.disabled = true; refresh().catch(showError); };
  dialog('Финансы проекта', [element('small', 'Суммы вводятся вручную. Итоги считаются отдельно по каждой валюте.'), editing,
    add, label('Месяц отчёта', month), budgets, exportButton, excelButton, label('CSV с операциями', file), upload, statusLine, results, nav]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => $('dialog').classList.remove('geo-dialog'), { once: true });
  await refresh();
});
