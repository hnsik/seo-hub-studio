"""Offline acceptance of MP4 playback, media inventory and the 256 MiB report limit."""
import csv
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backup import MEDIA_LIMIT, make_backup, restore_backup
import link_checks
import media_library
from presets import block, project
from resource_integrity import BATCH_LIMIT
from storage import Store
from validation.check_exports import offline_page
from video_processing import commands, optimize


def require(condition, message):
    if not condition:
        raise ValueError(message)


def save_file(folder, data):
    name = sha256(data).hexdigest() + '.mp4'
    (folder / name).write_bytes(data)
    return name


def playback(root, store, ffmpeg, ffprobe):
    source = root / 'source.mp4'
    subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=960x540:rate=12',
                    '-t', '1', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-crf', '16', str(source)],
                   check=True, timeout=30)
    original = source.read_bytes()
    desktop = save_file(store.assets, original)
    encoded, initial_size = optimize(dict(source=desktop, profile='light', mute=True), store.assets)
    require(len(encoded) < initial_size == len(original), 'Incorrect mobile size')
    mobile = save_file(store.assets, encoded)
    clip = dict(block('video', 'Adaptive video', image=desktop), mobile_video=mobile)
    site = store.create(project('Video test', '', '#112233', '#117766', [clip]))
    with store.connect() as db:
        report = media_library.project_csv(db, site, store.assets).decode('utf-8-sig')
        rows = list(csv.DictReader(StringIO(report)))
        require(len(rows) == 2 and {row['Файл'] for row in rows} == {desktop, mobile}, 'CSV omits a source')
        require(all(row['Расположение в этом проекте'] == 'index.html · блок 1' for row in rows),
                'CSV points at the wrong block')
    restored = Store(root / 'restored')
    saved = restore_backup(make_backup(site, store.assets), restored)
    with sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=os.environ.get('STUDIO_CHROMIUM'))
        try:
            for width, name, frame_width in ((390, mobile, 480), (1366, desktop, 960)):
                path = restored.assets / name
                probe = subprocess.check_output([ffprobe, '-v', 'error', '-count_frames', '-select_streams', 'v:0',
                                                 '-show_entries', 'stream=codec_name,width,nb_read_frames',
                                                 '-of', 'json', str(path)], timeout=15)
                stream = json.loads(probe)['streams'][0]
                require(stream['codec_name'] == 'h264' and stream['width'] == frame_width
                        and int(stream['nb_read_frames']) == 12, 'Unexpected restored stream')
                with offline_page(browser, saved, restored.assets, viewport={'width': width, 'height': 844}) as page:
                    video = page.locator('video')
                    require(not page.evaluate("performance.getEntriesByType('resource').some(r=>r.name.endsWith('.mp4'))"),
                            'MP4 downloaded before playback')
                    video.evaluate('''async v => {
                        v.muted = true;
                        await Promise.race([v.play(), new Promise((_, reject) =>
                            setTimeout(() => reject(new Error("Playback did not start")), 5000))])
                    }''')
                    page.wait_for_function('document.querySelector("video").ended || document.querySelector("video").error',
                                           timeout=10000)
                    state = video.evaluate('v => [v.currentSrc, v.videoWidth, v.ended, v.error?.code]')
                    require(state == ['https://offline.example/assets/' + name, frame_width, True, None],
                            f'Playback failed at {width} px: {state}')
        finally:
            browser.close()
    print('Mobile and desktop MP4 verified in CSV, backup, FFprobe and full ZIP playback.')
    return original


def padded_sample(directory, source, index):
    # A valid ISO BMFF free-space box provides padding without a long encode.
    prefix = source + (MEDIA_LIMIT - len(source)).to_bytes(4, 'big') + b'free' + bytes([index])
    require(len(prefix) < MEDIA_LIMIT, 'Fixture too large')
    digest = sha256(prefix)
    digest.update(bytes(MEDIA_LIMIT - len(prefix)))
    name = digest.hexdigest() + '.mp4'
    with (directory / name).open('wb') as stream:
        stream.write(prefix)
        stream.truncate(MEDIA_LIMIT)
    return name


def budget(store, source):
    capacity = BATCH_LIMIT // MEDIA_LIMIT
    names = sorted(padded_sample(store.assets, source, i) for i in range(capacity + 2))
    damaged, missing = names[0], sha256(b'missing').hexdigest() + '.mp4'
    with (store.assets / damaged).open('r+b') as stream:
        stream.write(b'X')
    sites = []
    for title, files in [('Full inventory', names + [missing]), ('Shared files', [names[1], *names[capacity:]])]:
        blocks = [block('video', 'Test', image=name) for name in files]
        sites.append(store.create(project(title, '', '#112233', '#117766', blocks)))

    def check(selected, resume=None):
        refs = [{'id': s['id'], 'revision': s['revision']} for s in selected]
        return link_checks.run(store, dict(projects=refs, resume=resume))['projects']

    full, shared = check(sites)
    for report in (full, shared):
        unknown = [item for item in report['findings'] if item['status'] == 'unknown']
        require({item['target'] for item in unknown} == set(names[capacity:]) and
                all('256 МиБ' in item['message'] and not item.get('repairable') for item in unknown),
                'Files outside the budget must stay unverified')
    broken = {item['target']: item['problem'] for item in full['findings'] if item['status'] == 'broken'}
    require(broken == {damaged: 'checksum', missing: 'missing'}, 'Incorrect corruption report')
    require(full['finding_count'] == 4 and shared['finding_count'] == 2, 'Shared check changed the results')
    resumed, common = check(sites, full['resources']['resume'])
    require(resumed['finding_count'] == 2 and not resumed['resources']['remaining'] and
            {item['target'] for item in resumed['findings']} == {damaged, missing}, 'Resumed report incorrect')
    require(common['finding_count'] == 0 and common['resources']['resume'] is None, 'Shared resume incomplete')
    retry, = check(sites[1:])
    require(retry['kinds']['media'] == 3 and retry['finding_count'] == 0, 'Independent retry failed')
    with store.connect() as db:
        history = link_checks.history(db, sites[1]['id'])
        require(len(history) == 3 and history[:2] == [retry, common] and not history[2]['resources']['resume']
                and history[2]['finding_count'] == 2, 'Report history lost')
    print(f'{len(names) * MEDIA_LIMIT // 2**20} MiB inventory. Two unverified, one missing, one corrupt. '
          'Resume on original selection, independent retry and history verified.')


if __name__ == '__main__':
    ffmpeg, ffprobe = commands()
    require(ffmpeg and ffprobe, 'Install FFmpeg with libx264 and FFprobe')
    with TemporaryDirectory() as folder:
        base = Path(folder)
        editor = Store(base / 'profile')
        with editor.connect() as conn:
            link_checks.create_tables(conn)
            media_library.create_tables(conn)
        budget(editor, playback(base, editor, ffmpeg, ffprobe))
