"""Bounded editorial prompts. Signals flag text to review, not truth or authorship."""
from collections import Counter
from datetime import date
import re

from block_catalog import HERO_TYPES, VARIANTS
from keywords import STOP, intent_signals, tokens
from render import external, pairs


PROSE = {'hero', 'text', 'rich_text', 'card', 'notice', 'background_video', 'animated_background', 'particle_layer'}
REPEATED = re.compile(r'\b([^\W\d_]{2,})[ \t]+\1\b', re.I)
CLAIM = re.compile(r'\b(?:гарантиру\w*|гарантирован\w*|никогда|лучши[йея]|guaranteed|always|never|best)\b|\d+(?:[.,]\d+)?\s*%', re.I)
REVIEW = re.compile(r'\b(?:отзыв\w*|reviews?|testimonials?)\b', re.I)
CURRENT = re.compile(r'\b(?:сейчас|сегодня|актуально|текущая версия|на данный момент|currently|today|as of)\b.{0,35}?\b((?:19|20)\d{2})\b', re.I)


def audit(project, query=''):
    if not isinstance(query, str) or len(query) > 300:
        raise ValueError('Введите поисковый запрос до 300 символов.')
    target = tokens(query)
    focus = set(target) - STOP
    signals = intent_signals(target, query.strip().endswith('?'))
    results = []
    total = 0
    for page in [project, *project.get('pages', [])]:
        blocks = page['blocks']
        language = page['lang'].casefold().split('-')[0]
        sources = any(external(url.strip()) for block in blocks if block['kind'] == 'sources'
                      for _, url in pairs(block['body']))
        paragraphs = {}
        facts = {}
        words = []
        kinds = set()

        def add(block, code, evidence, action):
            nonlocal total
            total += 1
            if len(results) >= 200:
                return
            results.append(dict(code=code, page=page['name'], slug=page.get('slug', ''),
                                block=block['id'] if block else '', title=block['title'] if block else '',
                                evidence=evidence[:280], action=action))

        heroes = [block for block in blocks if block['kind'] in HERO_TYPES]
        if len(heroes) != 1:
            add(heroes[-1] if heroes else None, 'structure', f'Главных баннеров на странице — {len(heroes)}.',
                'Проверьте главный заголовок и последовательность разделов.')
        uncited = False
        for block in blocks:
            variant = VARIANTS.get(block['kind'])
            kind = variant.renderer if variant else block['kind']
            kinds.add(kind)
            body = block['body'].strip()
            if kind == 'facts':
                for label, value in pairs(body):
                    key = ' '.join(tokens(label))
                    if not key or not value.strip():
                        continue
                    prior = facts.setdefault(key, value.strip())
                    if prior.casefold() != value.strip().casefold():
                        add(block, 'conflict', f'{label[:70]} · {prior[:80]} / {value[:80]}',
                            'Сверьте единицы, период и версию продукта для двух значений характеристики.')
                if body:
                    uncited = True
            if kind not in PROSE | {'facts', 'steps', 'features', 'faq', 'pros_cons', 'tabs'}:
                continue
            text = block['title'] + '\n' + body
            terms = tokens(text)
            words.extend(terms)
            if REVIEW.search(block['title']) and body:
                add(block, 'review', block['title'], 'Сверьте авторство, оригинал отзыва и разрешение на публикацию.')
            claim = CLAIM.search(text)
            if claim:
                uncited = True
                add(block, 'claim', text[max(0, claim.start() - 44):claim.end() + 70],
                    'Проверьте контекст, условия и документальное подтверждение утверждения.')
            dated = CURRENT.search(text)
            if dated and int(dated[1]) < date.today().year:
                add(block, 'age', dated[0], 'Сверьте дату и актуальную версию. Уточните, если речь о прошлом периоде.')
            if kind not in PROSE:
                continue
            for paragraph in re.split(r'\n+', body):
                normalized = tokens(paragraph)
                if len(normalized) < 8:
                    continue
                signature = ' '.join(normalized)
                if signature in paragraphs:
                    add(block, 'repetition', paragraph, 'Объедините повторяющиеся абзацы на этой странице.')
                    break
                paragraphs[signature] = block['id']
            repeated = REPEATED.search(body)
            if repeated:
                add(block, 'language', repeated[0], 'Проверьте повтор слова и согласование слов в предложении.')
            for phrase in re.split(r'[.!?。！？\n]+', body):
                count = len(tokens(phrase))
                if count >= 35:
                    add(block, 'readability', f'{count} слов · {phrase.strip()}', 'Разделите длинную фразу на несколько предложений.')
                    break
            if language in ('ru', 'en') and len(terms) >= 12:
                unexpected = r'[a-z]' if language == 'ru' else r'[а-яё]'
                if sum(bool(re.search(unexpected, token)) for token in terms) / len(terms) >= .7:
                    add(block, 'translation', text, 'Проверьте язык страницы, названия и фрагменты без перевода.')
        if uncited and not sources:
            add(None, 'sources', 'У страницы с утверждениями или характеристиками нет внешних ссылок в блоке «Источники».',
                'Добавьте ссылки на первоисточники и дату их проверки.')
        counts = Counter(word for word in words if len(word) >= 4 and word not in STOP and not word.isdigit())
        for word, count in counts.most_common(3):
            if count >= 6 and count / len(words) >= .08:
                add(None, 'density', f'«{word}» · {count} повторений на {len(words)} слов.',
                    'Проверьте, нужны ли все повторения. Сохраните точные термины, которые важны для смысла.')
        if focus and not focus.intersection(words):
            add(None, 'intent', 'Ключевые слова запроса не встретились в основном тексте.',
                'Проверьте, есть ли на странице прямой ответ. Учитывайте синонимы и словоформы.')
        if 'comparative' in signals and not kinds.intersection({'data_table', 'pros_cons', 'facts'}):
            add(None, 'intent', 'В запросе есть признак сравнения, на странице нет структурированного сопоставления.',
                'Проверьте, описаны ли альтернативы по одним и тем же критериям.')
    return dict(items=results, total=total)
