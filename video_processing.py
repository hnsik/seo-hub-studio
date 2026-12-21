"""Offline MP4 conversion through locally installed FFmpeg tools."""
import json
import math
import os
from pathlib import Path
from shutil import which
import subprocess
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

from backup import MEDIA_LIMIT, media_type
from render import ASSET, asset_path

PROFILES = {'balanced': (720, 25, '1500k', '80k'), 'light': (480, 29, '800k', '64k')}
DURATION_LIMIT = 120
PIXEL_LIMIT = 8_400_000
WORKER = BoundedSemaphore(1)


def commands():
    folders = [folder for folder in os.get_exec_path() if os.path.isabs(folder)]

    def find(name):
        if os.name == 'nt':
            name += '.exe'
        for folder in folders:
            if executable := which(os.path.join(folder, name)):
                return executable
        return None

    return find('ffmpeg'), find('ffprobe')


def catalog():
    return {
        'available': all(commands()),
        'profiles': {name: limits[0] for name, limits in PROFILES.items()},
        'durationLimit': DURATION_LIMIT,
    }


def execute(command, timeout, capture=False):
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                stdout=subprocess.PIPE if capture else subprocess.DEVNULL, timeout=timeout,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError('Обработка видео не завершилась. Проверьте FFmpeg и попробуйте более короткий ролик.') from exc
    if result.returncode:
        raise ValueError('FFmpeg не обработал этот MP4. Проверьте файл и наличие кодека H.264 (libx264).')
    return result.stdout


def optimize(data, directory):
    name, profile, mute = (data.get(key) for key in ('source', 'profile', 'mute'))
    if not isinstance(name, str) or not name.endswith('.mp4') or not ASSET.fullmatch(name):
        raise ValueError('Выберите загруженный файл MP4.')
    if not isinstance(profile, str) or profile not in PROFILES or type(mute) is not bool:
        raise ValueError('Выберите профиль обработки видео.')
    source = asset_path(name, directory)
    if source is None:
        raise KeyError('Исходное видео отсутствует.')
    original_bytes = source.stat().st_size
    if not 0 < original_bytes <= MEDIA_LIMIT:
        raise ValueError('Выберите исходное видео размером до 15 МБ.')
    ffmpeg, ffprobe = commands()
    if not ffmpeg or not ffprobe:
        raise ValueError('Для создания копии установите FFmpeg и FFprobe и добавьте их в PATH.')
    if not WORKER.acquire(blocking=False):
        raise ValueError('Дождитесь завершения обработки другого видео.')
    try:
        return encode(ffmpeg, ffprobe, source, original_bytes, PROFILES[profile], mute), original_bytes
    finally:
        WORKER.release()


def encode(ffmpeg, ffprobe, source, original_bytes, profile, mute):
    # Force the MP4 demuxer, disable external references and allow only local I/O.
    input_options = ['-max_alloc', '67108864', '-protocol_whitelist', 'file',
                     '-f', 'mov', '-enable_drefs', '0']
    metadata = json.loads(execute([ffprobe, '-v', 'error', *input_options, '-select_streams', 'V:0',
                                   '-show_entries', 'format=duration:stream=width,height',
                                   '-of', 'json', str(source.resolve())], timeout=8, capture=True))
    try:
        duration = float(metadata['format']['duration'])
        frame = metadata['streams'][0]
        pixels = int(frame['width']) * int(frame['height'])
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        raise ValueError('Не удалось определить длительность и размер кадров видео.') from exc
    if not math.isfinite(duration) or not 0 < duration <= DURATION_LIMIT or not 0 < pixels <= PIXEL_LIMIT:
        raise ValueError('Выберите видео длительностью до 120 секунд и разрешением до 8,4 Мп.')
    edge, crf, rate, audio_rate = profile
    scale = (f'scale=min({edge}\\,iw):min({edge}\\,ih):force_original_aspect_ratio=decrease'
             ':force_divisible_by=2')
    audio = ['-an'] if mute else ['-map', '0:a:0?', '-c:a', 'aac', '-b:a', audio_rate, '-ac', '1']
    with TemporaryDirectory(prefix='seo-studio-video-') as folder:
        output = Path(folder) / 'mobile.mp4'
        execute([ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error', '-xerror',
                 *input_options, '-threads', '2', '-i', str(source.resolve()), '-map', '0:V:0',
                 *audio, '-sn', '-dn', '-map_metadata', '-1', '-map_chapters', '-1', '-vf', scale,
                 '-filter_threads', '1', '-fpsmax', '30', '-c:v', 'libx264', '-preset', 'fast', '-threads', '2',
                 '-pix_fmt', 'yuv420p', '-crf', str(crf), '-maxrate', rate, '-bufsize', rate,
                 '-movflags', '+faststart', '-fs', str(MEDIA_LIMIT), str(output)], timeout=65)
        if not output.is_file():
            raise ValueError('FFmpeg не создал мобильную копию.')
        size = output.stat().st_size
        if not 0 < size < original_bytes:
            raise ValueError('Мобильная копия не меньше исходника. Выберите более лёгкий профиль или сохраните исходное видео.')
        payload = output.read_bytes()
        if media_type(payload) != 'mp4':
            raise ValueError('Результат обработки не является MP4.')
    return payload
