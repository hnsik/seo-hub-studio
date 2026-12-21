"""Compare Studio's offline file checks with a complete decode of a five-minute export."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import make_server
from backup import MEDIA_LIMIT, make_backup, restore_backup
from link_checks import run
from presets import block, project
from render import export
from resource_integrity import restore_original, verify_format
from video_processing import commands


def require(condition, message):
    if not condition:
        raise ValueError(message)


def exercise(root):
    ffmpeg, ffprobe = commands()
    require(ffmpeg and ffprobe, 'FFmpeg with libx264 and AAC and FFprobe are required')
    source = root / 'long.mp4'
    subprocess.run([
        ffmpeg, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'color=c=navy:s=1280x720:r=25',
        '-f', 'lavfi', '-i', 'color=c=yellow:s=96x96:r=25', '-f', 'lavfi', '-i', 'sine=frequency=440',
        '-filter_complex', '[0:v][1:v]overlay=x=abs(mod(t*160\\,2368)-1184):y=312[video]',
        '-map', '[video]', '-map', '2:a', '-t', '300', '-c:v', 'libx264', '-pix_fmt', 'yuv420p',
        '-preset', 'ultrafast', '-crf', '29', '-threads', '2', '-c:a', 'aac', '-b:a', '48k',
        '-movflags', '+faststart', str(source)
    ], check=True, timeout=240)
    data = source.read_bytes()
    require(len(data) <= MEDIA_LIMIT, 'Source exceeds media limit')
    name = sha256(data).hexdigest() + '.mp4'
    with make_server(root / 'origin') as source_app, make_server(root / 'restored') as copy_app:
        store = source_app.store
        path = store.assets / name
        path.write_bytes(data)
        site = store.create(project('Five minutes', '', '#112233', '#223344',
                                    [block('video', 'Moving square', image=name)]))

        def inspect():
            return run(store, dict(projects=[site]))['projects'][0]

        require(not inspect()['finding_count'], 'Valid long clip rejected')
        # A change inside an encoded sample leaves all MP4 box sizes intact.
        packet = subprocess.check_output([
            ffprobe, '-v', 'error', '-select_streams', 'v:0', '-read_intervals', '%+#30',
            '-show_entries', 'packet=pos,size', '-of', 'json', str(source)
        ], timeout=30)
        first = json.loads(packet)['packets'][0]
        pos = int(first['pos']) + int(first['size']) // 2
        damaged = data[:pos] + bytes([data[pos] ^ 1]) + data[pos+1:]
        verify_format(name, damaged)
        path.write_bytes(damaged)
        finding, = inspect()['findings']
        require(finding['problem'] == 'checksum' and finding['repairable'], 'Missed changed bytes')
        restore_original(store, site['id'], site['revision'], name, True, data)
        require(not inspect()['finding_count'] and store.get(site['id']) == site, 'Repair changed project')
        saved = restore_backup(make_backup(site, store.assets), copy_app.store)
        with ZipFile(BytesIO(export(saved, copy_app.store.assets))) as archive:
            restored = archive.read('assets/' + name)
            require(restored == data and name in archive.read('index.html').decode(), 'Wrong exported clip')
            clip = root / 'from-zip.mp4'
            clip.write_bytes(restored)
    start = monotonic()
    result = subprocess.check_output([
        ffmpeg, '-nostdin', '-v', 'error', '-xerror', '-progress', 'pipe:1', '-nostats',
        '-i', str(clip), '-map', '0:v:0', '-map', '0:a:0', '-f', 'null', '-'
    ], timeout=240, text=True)
    progress = dict(row.split('=', 1) for row in result.splitlines() if '=' in row)
    require(progress.get('progress') == 'end' and int(progress['frame']) == 7500, 'Incomplete video')
    print(f'Passed 300 s, 1280x720, 7500 frames, AAC audio, {len(data)} bytes. '
          f'Byte change, repair, profile transfer, export and full decode ({monotonic() - start:.2f}s).')


if __name__ == '__main__':
    with TemporaryDirectory() as folder:
        exercise(Path(folder))
