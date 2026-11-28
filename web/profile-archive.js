'use strict';

$('profile-archive').onclick = action(async () => {
  await save();
  const download = element('button', 'Скачать ZIP профиля', 'primary');
  const upload = element('input');
  upload.type = 'file';
  upload.accept = '.zip,application/zip';
  const uploadLabel = element('label', 'ZIP профиля для восстановления');
  uploadLabel.append(upload);
  const restore = element('button', 'Восстановить в отдельный профиль');
  restore.disabled = true;
  const controls = element('div', undefined, 'geo-fields');
  controls.append(download, uploadLabel, restore);
  const status = element('p');
  status.setAttribute('role', 'status');
  const result = element('div', undefined, 'geo-fields');
  const scheduleStatus = element('p');
  const copies = element('div', undefined, 'deployments');
  const settings = element('div', undefined, 'geo-fields');
  const interval = element('select');
  interval.setAttribute('aria-label', 'Период копирования');
  interval.add(new Option('Вручную', 0));
  interval.add(new Option('Каждый день', 1));
  interval.add(new Option('Каждую неделю', 7));
  const keep = element('select');
  keep.setAttribute('aria-label', 'Хранить последних копий');
  for (const count of [3, 5, 10]) keep.add(new Option(count, count));
  const update = element('button', 'Сохранить расписание копий');
  const reload = element('button', 'Обновить список копий');
  for (const [title, select] of [['Период копирования', interval], ['Хранить последних копий', keep]]) {
    const label = element('label', title);
    label.append(select);
    settings.append(label);
  }
  settings.append(update, reload);
  let busy = false;
  let revision = null;
  let lastCopies = '';

  function syncControls() {
    download.disabled = upload.disabled = busy;
    restore.disabled = busy || !upload.files.length;
    update.disabled = interval.disabled = keep.disabled = busy || revision === null;
    reload.disabled = busy;
  }

  async function run(message, callback) {
    if (busy) return;
    busy = true;
    syncControls();
    status.textContent = message;
    try { await callback(); }
    catch (error) { status.textContent = error.message; }
    finally { busy = false; syncControls(); }
  }

  function downloadZip(blob, name) {
    const url = URL.createObjectURL(blob);
    const anchor = element('a');
    anchor.href = url;
    anchor.download = name;
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    status.textContent = 'ZIP профиля подготовлен.';
  }
  download.onclick = () => run('Подготавливаем ZIP профиля…', async () =>
    downloadZip(await api('profile/backup', {}), 'SEOHubStudio-profile.zip'));
  upload.onchange = syncControls;
  restore.onclick = () => run('Проверяем архив и восстанавливаем данные…', async () => {
    const data = await api('profile/restore', upload.files[0], true);
    upload.value = '';
    showRestored(data);
  });

  function showRestored(data) {
    const path = element('input');
    path.readOnly = true;
    path.value = data.path;
    const label = element('label', 'Путь к восстановленному профилю');
    label.append(path);
    result.replaceChildren(label);
    status.textContent = 'Восстановленный профиль готов.';
    if (data.can_open) {
      const open = element('button', 'Открыть в новом окне');
      open.onclick = async () => {
        open.disabled = true;
        try {
          await api('profile/open', { profile: data.id });
          status.textContent = 'Запущено новое окно Studio.';
        } catch (error) { status.textContent = error.message; }
        finally { open.disabled = false; }
      };
      result.append(open);
    } else {
      result.append(element('p', 'При запуске Studio укажите этот каталог в параметре --data.'));
    }
  }

  function renderSchedule(data, loadSettings) {
    if (!settings.isConnected) return;
    const saved = data.settings;
    if (loadSettings) {
      revision = saved.revision;
      interval.value = saved.interval_days;
      keep.value = saved.keep;
      syncControls();
    }
    const time = (value) => new Date(value * 1000).toLocaleString('ru');
    const notices = [];
    if (saved.running) notices.push('Создаётся автоматическая копия.');
    else if (saved.next_at) notices.push(`Следующая копия · ${time(saved.next_at)}`);
    else notices.push('Автоматические копии выключены.');
    if (saved.last_error) notices.push(saved.last_error);
    scheduleStatus.textContent = notices.join(' ');
    const signature = JSON.stringify(data.copies);
    if (signature === lastCopies) return;
    lastCopies = signature;
    copies.replaceChildren();
    if (!data.copies.length) copies.append(element('p', 'Сохранённых копий пока нет.'));
    for (const copy of data.copies) {
      const item = element('div', undefined, 'geo-fields');
      const get = element('button', 'Скачать сохранённую копию');
      const use = element('button', 'Восстановить сохранённую копию');
      get.onclick = () => run('Подготавливаем ZIP профиля…', async () =>
        downloadZip(await api('profile/schedule/download', { name: copy.name }), copy.name));
      use.onclick = () => run('Проверяем архив и восстанавливаем данные…', async () =>
        showRestored(await api('profile/schedule/restore', { name: copy.name })));
      const size = (Math.max(0.1, copy.size / 1048576)).toLocaleString('ru', { maximumFractionDigits: 1 });
      item.append(element('span', `${time(copy.created)} · ${size} МиБ`), get, use);
      copies.append(item);
    }
  }

  async function refresh(loadSettings) {
    renderSchedule(await api('profile/schedule'), loadSettings);
  }

  update.onclick = () => run('Сохраняем настройки…', async () => {
    const data = await api('profile/schedule', { revision, interval_days: Number(interval.value), keep: Number(keep.value) });
    renderSchedule(data, true);
    status.textContent = 'Расписание сохранено.';
  });
  reload.onclick = () => run('Обновляем список копий…', async () => {
    await refresh(true);
    status.textContent = '';
  });
  dialog('Резервная копия профиля', [
    element('p', 'ZIP содержит проекты, историю, локальные медиа и данные рабочей области. После переноса подключите Telegram и заново запланируйте ожидающие публикации.'),
    controls, status, result,
    element('h3', 'Автоматические копии'), settings, scheduleStatus, copies,
  ]);
  $('dialog').classList.add('geo-dialog');
  const timer = setInterval(() => { if (!busy && revision !== null) refresh(false).catch(() => {}); }, 3000);
  $('dialog').addEventListener('close', () => {
    clearInterval(timer);
    $('dialog').classList.remove('geo-dialog');
  }, { once: true });
  syncControls();
  await refresh(true).catch((error) => { status.textContent = error.message; });
});
