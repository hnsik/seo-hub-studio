"""Exercise resource reports, shared repairs, backups and site ZIPs on synthetic files."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]

from backup import make_backup, restore_backup
import link_checks
from presets import block, project
from render import export, project_assets
from resource_integrity import restore_original
from storage import Store
from svg_media import canonical_svg
from test_site_fonts import example_font
from video_processing import commands


def require(condition, message):
    if not condition:
        raise ValueError(message)


def samples(directory, ffmpeg):
    for suffix, fmt in [('png', 'PNG'), ('jpg', 'JPEG'), ('webp', 'WEBP'), ('avif', 'AVIF')]:
        stream = BytesIO()
        Image.new('RGB', (160, 90), '#377073').save(stream, format=fmt)
        yield suffix, stream.getvalue()
    yield 'svg', canonical_svg(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 8 8">'
                               b'<circle cx="4" cy="4" r="3" fill="#377073"/></svg>')
    video = directory / 'sample.mp4'
    subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=12',
                    '-t', '1', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(video)], check=True, timeout=20)
    yield 'mp4', video.read_bytes()
    for suffix in ('ttf', 'otf', 'woff', 'woff2'):
        yield suffix, example_font(suffix)


def reports(store, sites, files, problem):
    request = {'projects': [dict(id=s['id'], revision=s['revision']) for s in sites]}
    result = link_checks.run(store, request)
    require(len(result['projects']) == len(sites) and not result['external_checked'], 'Unexpected batch')
    for report in result['projects']:
        require(report['kinds']['media'] == len(files), 'Media omitted from report')
        if problem:
            findings = report['findings']
            require(report['finding_count'] == len(files) and {row['target'] for row in findings} == files.keys(),
                    'Unexpected set of affected files')
            for row in findings:
                require(row.get('repairable') and row['problem'] == problem and row['status'] == 'broken',
                        f'Wrong diagnosis for {row["target"]}')
        else:
            require(report['finding_count'] == 0 and report['counts']['ok'] >= len(files), 'Repair incomplete')


def verify(directory):
    ffmpeg, _ = commands()
    require(ffmpeg, 'Use FFmpeg with libx264 for the offline MP4 fixture')
    store = Store(directory / 'editor')
    with store.connect() as db:
        link_checks.create_tables(db)
    data = {}
    faces = []
    blocks = [block('hero', 'A Б')]
    for extension, raw in samples(directory, ffmpeg):
        name = sha256(raw).hexdigest() + '.' + extension
        data[name] = raw
        if extension in ('ttf', 'otf', 'woff', 'woff2'):
            faces.append(dict(file=name, family='Studio Test', license='Original test fixture', approved=True,
                              weight=100 * (1 + len(faces)), style='normal'))
        else:
            blocks.append(block('video' if extension == 'mp4' else 'image', extension, image=name))
    template = project('Shared media', '', '#062233', '#70ffca', blocks)
    template['custom_fonts'] = dict(fallback='system', faces=faces)
    sites = [store.create(dict(template, name=f'Site {i}')) for i in range(10)]
    require(project_assets(sites[0]) == data.keys(), 'Project references changed')
    for problem in ('missing', 'checksum'):
        if problem == 'checksum':
            for filename, raw in data.items():
                (store.assets / filename).write_bytes(raw[:16])
        reports(store, sites, data, problem)
        for filename, raw in data.items():
            result = restore_original(store, sites[0]['id'], sites[0]['revision'], filename, True, raw)
            require(result['restored'] and (store.assets / filename).read_bytes() == raw, 'Original changed')
            if problem == 'checksum':
                require((store.root / result['preserved']).read_bytes() == raw[:16], 'Damaged copy changed')
            else:
                require(not result['preserved'], 'Unexpected backup for missing file')
        reports(store, sites, data, None)
    with store.connect() as db:
        for site in sites:
            require(store.get(site['id']) == site, 'Shared repair changed project')
            history = link_checks.history(db, site['id'])
            require([r['finding_count'] for r in history] == [0, len(data), 0, len(data)], 'History mismatch')
    restored = Store(directory / 'restored')
    copy = restore_backup(make_backup(sites[-1], store.assets), restored)
    with ZipFile(BytesIO(export(copy, restored.assets))) as archive:
        require(archive.testzip() is None, 'Damaged ZIP')
        for filename, raw in data.items():
            require(archive.read('assets/' + filename) == raw, 'ZIP content changed')
            if filename.endswith('.mp4'):
                subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-xerror', '-i', str(restored.assets / filename),
                                '-map', '0:v:0', '-f', 'null', '-'], check=True, timeout=20)
    print(f'{len(sites)} projects, {len(data)} formats, {4*len(sites)} saved reports. '
          'Missing files, truncation, shared repair, prior bytes, ZIP and restored video verified.')


if __name__ == '__main__':
    with TemporaryDirectory() as root:
        verify(Path(root))
