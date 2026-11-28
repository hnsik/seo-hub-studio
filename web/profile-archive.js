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
  let busy = false;

  function syncControls() {
    download.disabled = upload.disabled = busy;
    restore.disabled = busy || !upload.files.length;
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

  download.onclick = () => run('Подготавливаем ZIP профиля…', async () => {
    const blob = await api('profile/backup', {});
    const url = URL.createObjectURL(blob);
    const anchor = element('a');
    anchor.href = url;
    anchor.download = 'SEOHubStudio-profile.zip';
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    status.textContent = 'ZIP профиля подготовлен.';
  });
  upload.onchange = syncControls;
  restore.onclick = () => run('Проверяем архив и восстанавливаем данные…', async () => {
    const data = await api('profile/restore', upload.files[0], true);
    upload.value = '';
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
  });
  dialog('Резервная копия профиля', [
    element('p', 'ZIP содержит проекты, историю, локальные медиа и данные рабочей области. После переноса подключите Telegram и заново запланируйте ожидающие публикации.'),
    controls, status, result,
  ]);
  $('dialog').classList.add('geo-dialog');
  $('dialog').addEventListener('close', () => $('dialog').classList.remove('geo-dialog'), { once: true });
});
