'use strict';

$('telegram-notifications').onclick = action(async () => {
  let saved = await api('telegram/settings');
  const enabled = element('input');
  enabled.type = 'checkbox';
  const grouped = element('input');
  grouped.type = 'checkbox';
  const chat = element('input');
  chat.inputMode = 'numeric';
  chat.maxLength = 20;
  const token = element('input');
  token.type = 'password';
  token.autocomplete = 'off';
  token.maxLength = 149;
  const frequency = element('select');
  for (const minutes of saved.intervals) frequency.append(new Option(minutes + ' мин', minutes));
  const start = element('input');
  const end = element('input');
  start.type = end.type = 'time';
  const categories = element('fieldset', undefined, 'finder-zones');
  categories.append(element('legend', 'Категории уведомлений'));
  function label(name, control) {
    const field = element('label');
    field.append(control, element('span', name));
    return field;
  }
  const categoryInputs = Object.entries(saved.options).map(([key, name]) => {
    const checkbox = element('input');
    checkbox.type = 'checkbox';
    categories.append(label(name, checkbox));
    return { key, checkbox };
  });
  const status = element('p');
  status.setAttribute('role', 'status');
  const delivery = element('p');
  const history = element('ol');
  const save = element('button', 'Сохранить уведомления', 'primary');
  const test = element('button', 'Отправить тестовое сообщение');
  const refresh = element('button', 'Обновить журнал доставки');
  const states = {waiting: 'В очереди', sending: 'Отправляется', sent: 'Доставлено',
    rejected: 'Telegram отклонил отправку', unknown: 'Доставка не подтверждена',
    expired: 'Срок ожидания истёк', cancelled: 'Отменено настройками'};

  function showSettings() {
    enabled.checked = saved.enabled;
    grouped.checked = saved.grouped;
    chat.value = saved.chat;
    token.value = '';
    frequency.value = saved.interval_minutes;
    start.value = saved.quiet_start;
    end.value = saved.quiet_end;
    for (const { key, checkbox } of categoryInputs) checkbox.checked = saved.categories.includes(key);
    delivery.textContent = saved.token_ready ? 'Тест отправится в сохранённый чат ' + saved.chat + '.'
      : 'Сохраните токен и ID чата, чтобы проверить доставку.';
    test.disabled = !saved.token_ready;
  }

  async function updateHistory() {
    const rows = await api('telegram/history');
    history.replaceChildren(...rows.map((row) => element('li',
      [row.category === 'test' ? 'Тестовое сообщение' : saved.options[row.category], states[row.state],
        new Date(row.created * 1000).toLocaleString('ru'), row.project].filter(Boolean).join(' · '))));
    if (!rows.length) history.append(element('li', 'Записей пока нет.'));
  }

  async function run(task) {
    save.disabled = test.disabled = refresh.disabled = true;
    try {
      await task();
      await updateHistory();
    } catch (error) {
      status.textContent = error.message;
    } finally {
      save.disabled = refresh.disabled = false;
      test.disabled = !saved.token_ready;
    }
  }
  save.onclick = () => run(async () => {
    saved = await api('telegram/settings', {revision: saved.revision, enabled: enabled.checked,
      grouped: grouped.checked, chat: chat.value.trim(), token: token.value.trim(),
      interval_minutes: Number(frequency.value), quiet_start: start.value, quiet_end: end.value,
      categories: categoryInputs.filter(({ checkbox }) => checkbox.checked).map(({ key }) => key)});
    showSettings();
    status.textContent = 'Настройки уведомлений сохранены.';
  });
  test.onclick = () => run(async () => {
    const result = await api('telegram/test', {revision: saved.revision, confirmed: true});
    status.textContent = result.state === 'sent' ? 'Тестовое сообщение доставлено.' : states[result.state];
  });
  refresh.onclick = () => run(() => { status.textContent = ''; });

  showSettings();
  dialog('Уведомления Telegram', [
    element('p', 'Подключение действует для всей рабочей области. Автоматическая доставка работает, пока Studio запущена.'),
    label('Включить автоматические уведомления', enabled), label('ID чата Telegram', chat),
    label('Токен бота Telegram', token), label('Интервал отправки', frequency),
    label('Объединять события в одном сообщении', grouped),
    element('p', 'Тихие часы по местному времени. Чтобы отправлять круглосуточно, оставьте оба поля пустыми.'),
    label('Начало тихих часов', start), label('Конец тихих часов', end),
    categories, save, delivery, test, status, element('h3', 'Журнал доставки'), refresh, history
  ]);
  $('dialog').addEventListener('close', () => { token.value = ''; }, {once: true});
  await updateHistory();
});
