"""Provider-backed image generation with in-memory previews and explicit saving."""
from base64 import b64decode
from binascii import Error as Base64Error
from collections import OrderedDict
from hashlib import sha256
from threading import Lock
from time import monotonic
from urllib.parse import quote
from uuid import uuid4

import ai_content
from backup import media_type, write_asset
from image_processing import inspect_still

PROVIDERS = {'openai': 'OpenAI', 'gemini': 'Google Gemini'}
PURPOSES = {
    'illustration': ('Иллюстрация', 'Create an original illustration for a website.'),
    'background': ('Фон', 'Create a website background. Leave uncluttered space for foreground text.'),
    'banner': ('Баннер', 'Create a website banner with a clear focal point and space for an HTML headline.'),
    'logo': ('Логотип', 'Create an original logo. Use simple shapes and keep it legible at small sizes.'),
}
SIZES = {'1:1': '1024x1024', '3:2': '1536x1024', '2:3': '1024x1536'}
MIME = {'png': 'image/png', 'jpg': 'image/jpeg', 'webp': 'image/webp'}
IMAGE_LIMIT = 8 * 1024 * 1024
BASE64_LIMIT = 4 * ((IMAGE_LIMIT + 2) // 3)
RESPONSE_LIMIT = BASE64_LIMIT + 128 * 1024
DRAFT_LIMIT = 6
DRAFT_TTL = 15 * 60


def catalog():
    return dict(providers=PROVIDERS, purposes={key: value[0] for key, value in PURPOSES.items()}, ratios=list(SIZES))


def provider_image(provider, model, key, prompt, purpose, ratio):
    if provider == 'openai':
        body = dict(model=model, prompt=prompt, n=1, size=SIZES[ratio], quality='medium', output_format='webp')
        if purpose == 'logo':
            body['background'] = 'transparent'
        answer = ai_content.request(provider, '/v1/images/generations', {'Authorization': 'Bearer ' + key}, body,
                                    response_limit=RESPONSE_LIMIT, timeout=120)
        images = ai_content.objects(answer.get('data'))
        return (images[0].get('b64_json'), '') if len(images) == 1 else (None, '')
    answer = ai_content.request(provider, '/v1beta/models/' + quote(model, safe='') + ':generateContent',
                                {'x-goog-api-key': key}, {
                                    'contents': [{'role': 'user', 'parts': [{'text': prompt}]}],
                                    'generationConfig': {'responseModalities': ['IMAGE'], 'candidateCount': 1,
                                                         'imageConfig': {'aspectRatio': ratio}},
                                }, response_limit=RESPONSE_LIMIT, timeout=120)
    candidates = ai_content.objects(answer.get('candidates'))
    if len(candidates) != 1 or candidates[0].get('finishReason') not in (None, 'STOP'):
        return None, ''
    content = candidates[0].get('content')
    parts = ai_content.objects(content.get('parts')) if isinstance(content, dict) else []
    images = ai_content.objects([part.get('inlineData') for part in parts if not part.get('thought')])
    return (images[0].get('data'), images[0].get('mimeType')) if len(images) == 1 else (None, '')


def generate(data):
    provider, model, key, _ = ai_content.configuration(data)
    purpose = ai_content.text_field(data, 'purpose', 20)
    ratio = ai_content.text_field(data, 'ratio', 5)
    prompt = ai_content.text_field(data, 'prompt', 3000)
    if provider not in PROVIDERS or purpose not in PURPOSES or ratio not in SIZES or not prompt:
        raise ValueError('Укажите провайдера изображений, назначение, пропорции и описание.')
    encoded, declared = provider_image(provider, model, key, PURPOSES[purpose][1] + '\n\n' + prompt, purpose, ratio)
    if not isinstance(encoded, str) or not 1 <= len(encoded) <= BASE64_LIMIT:
        raise ValueError('Провайдер не вернул одно изображение размером до 8 МБ.')
    try:
        raw = b64decode(encoded, validate=True)
        extension = media_type(raw)
    except (Base64Error, ValueError) as exc:
        raise ValueError('Провайдер вернул неподдерживаемое изображение.') from exc
    if len(raw) > IMAGE_LIMIT or extension not in MIME or (provider == 'gemini' and declared != MIME[extension]):
        raise ValueError('Провайдер вернул неподдерживаемое изображение.')
    width, height = inspect_still(raw, extension)
    return dict(provider=provider, model=model, purpose=purpose, filename=sha256(raw).hexdigest() + '.' + extension,
                width=width, height=height, size=len(raw)), raw, MIME[extension]


class Drafts:
    def __init__(self):
        self.entries = OrderedDict()
        self.lock = Lock()

    def create(self, project_id, data):
        metadata, raw, content_type = generate(data)
        ident = uuid4().hex
        with self.lock:
            self.entries[(project_id, ident)] = monotonic(), metadata, raw, content_type
            if len(self.entries) > DRAFT_LIMIT:
                self.entries.popitem(last=False)
        return dict(metadata, draft=ident)

    def get(self, project_id, ident):
        if not isinstance(ident, str):
            raise ValueError('Выберите черновик изображения.')
        with self.lock:
            entry = self.entries.get((project_id, ident))
            if entry and monotonic() - entry[0] < DRAFT_TTL:
                return entry[1:]
        raise KeyError('Черновик изображения больше недоступен.')


def keep(db, directory, draft, data):
    metadata, raw, _ = draft
    title = ai_content.text_field(data, 'title', 180) or PURPOSES[metadata['purpose']][0]
    rights = ai_content.text_field(data, 'rights', 500)
    name = metadata['filename']
    source = f'{PROVIDERS[metadata["provider"]]} · {metadata["model"]} · {PURPOSES[metadata["purpose"]][0]}'
    write_asset(directory, name, raw)
    db.execute('INSERT OR IGNORE INTO media_metadata(filename,title,source,rights) VALUES (?,?,?,?)',
               (name, title, source, rights))
    return {'filename': name}
