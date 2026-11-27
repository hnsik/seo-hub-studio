"""Generate domain candidates and inspect registration or hosting evidence."""
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
import re
from unicodedata import normalize

import cloudflare_api
import domain_expiration
from importer import fetch_resource

ENDINGS = ('.com', '.net', '.org', '.co', '.io', '.de', '.ru', '.рф', '.co.uk', '.vercel.app', '.pages.dev')
HOSTS = {'.vercel.app': 'Vercel', '.pages.dev': 'Cloudflare Pages'}
ACCOUNT_ID = re.compile(r'[0-9A-Fa-f]{32}')
FINANCE_AMOUNT = re.compile(r'(?:0|[1-9][0-9]{0,8})(?:\.[0-9]{1,4})?')
REASONS = {'domain_unavailable', 'domain_premium', 'extension_not_supported', 'extension_not_supported_via_api',
           'extension_disallows_registration'}


def generate(raw):
    phrase, endings = raw.get('phrase'), raw.get('endings')
    if (not isinstance(phrase, str) or not 1 <= len(phrase) <= 100 or not isinstance(endings, list)
            or not 1 <= len(endings) <= len(ENDINGS)
            or any(not isinstance(ending, str) or ending not in ENDINGS for ending in endings)):
        raise ValueError('Укажите название и хотя бы одну доменную зону из списка.')
    words = re.findall(r'[^\W_]+', normalize('NFC', phrase.lower()))
    if not words:
        raise ValueError('В названии нужны буквы или цифры.')
    variants = list(dict.fromkeys(('-'.join(words), ''.join(words), '-'.join(words + ['guide']))))
    result = []
    for variant in variants:
        for ending in dict.fromkeys(endings):
            try:
                name = domain_expiration.normalize_domain(variant + ending)
            except ValueError:
                continue
            result.append(dict(name=name, label=variant + ending, platform=HOSTS.get(ending, '')))
    if not result:
        raise ValueError('Полученные имена превышают ограничения DNS. Сократите название.')
    return result[:20]


def names_from(raw):
    names = raw.get('names')
    if not isinstance(names, list) or not 1 <= len(names) <= 20:
        raise ValueError('Укажите список из 1–20 доменных имён.')
    return list(dict.fromkeys(domain_expiration.normalize_domain(name) for name in names))


def platform(name):
    suffix = '.' + name.split('.', 1)[-1]
    return HOSTS.get(suffix)


def hosting_report(name, provider):
    url = 'https://' + name + '/'
    evidence = {}
    try:
        fetch_resource(url, None, 0, time_limit=6, observation=evidence, same_origin=True)
    except ValueError:
        pass
    http = evidence.get('status')
    if http in (401, 403):
        state = 'protected'
    elif http in (404, 410):
        state = 'page_missing'
    elif type(http) is int and 200 <= http < 400:
        state = 'responding'
    else:
        state = 'unavailable'
    return dict(name=name, provider=provider, state=state, source=url, http=http)


def registrar_name(document):
    entities = document.get('entities')
    if not isinstance(entities, list):
        return None
    for entity in entities:
        roles = entity.get('roles') if isinstance(entity, dict) else None
        if not isinstance(roles, list) or 'registrar' not in roles:
            continue
        card = entity.get('vcardArray')
        if not isinstance(card, list) or len(card) != 2 or not isinstance(card[1], list):
            continue
        for property in card[1]:
            if (isinstance(property, list) and len(property) == 4 and property[0] == 'fn'
                    and isinstance(property[3], str) and len(property[3]) <= 180):
                return property[3]
    return None


def public_report(name):
    provider = platform(name)
    if provider:
        return hosting_report(name, provider)
    report, document = domain_expiration.lookup(name)
    state = 'registered' if document is not None else report['status']
    result = dict(name=name, provider='RDAP', state=state, source=report['source'], expiration=report['expiration'])
    if document is not None:
        registered = domain_expiration.event_dates(document, 'registration')
        result.update(registered=registered.pop() if len(registered) == 1 else None, registrar=registrar_name(document))
    return result


def public_checks(raw):
    names = names_from(raw)
    with ThreadPoolExecutor(max_workers=min(len(names), 5)) as worker:
        reports = list(worker.map(public_report, names))
    return dict(checked=datetime.now(UTC).isoformat(), rows=reports)


def pricing(record):
    values = record.get('pricing')
    if not isinstance(values, dict):
        return None
    currency = values.get('currency')
    if not isinstance(currency, str) or not re.fullmatch(r'[A-Z]{3}', currency):
        return None
    costs = {key: values[key] for key in ('registration_cost', 'renewal_cost')
             if isinstance(values.get(key), str) and FINANCE_AMOUNT.fullmatch(values[key])}
    return dict(costs, currency=currency) if costs else None


def registrar_checks(raw):
    names = names_from(raw)
    if any(platform(name) for name in names):
        raise ValueError('Поддомены Vercel и Cloudflare Pages проверяются запросом к публичному адресу.')
    account = raw.get('account')
    if not isinstance(account, str) or not ACCOUNT_ID.fullmatch(account):
        raise ValueError('Укажите Account ID Cloudflare из 32 шестнадцатеричных символов.')
    token = cloudflare_api.token_from(raw, 'Registrar Write')
    result = cloudflare_api.request('POST', f'/accounts/{account.lower()}/registrar/domain-check',
                                    token, {'domains': names}, scope='аккаунт Registrar',
                                    missing='Cloudflare Registrar не найден для указанного аккаунта.',
                                    uncertain='Соединение с Cloudflare Registrar прервано.')
    if not isinstance(result, dict) or not isinstance(result.get('domains'), list):
        raise ValueError('Cloudflare Registrar вернул неизвестный формат.')
    reported = {}
    duplicate = set()
    for row in result['domains']:
        if not isinstance(row, dict) or not isinstance(row.get('name'), str):
            continue
        name = row['name'].lower()
        if name in reported:
            duplicate.add(name)
        reported[name] = row
    rows = []
    for name in names:
        row = reported.get(name, {}) if name not in duplicate else {}
        state = 'unavailable'
        if row.get('registrable') is True:
            state = 'available'
        elif row.get('registrable') is False:
            reason = row.get('reason')
            state = reason if isinstance(reason, str) and reason in REASONS else 'not_registrable'
        rows.append(dict(name=name, provider='Cloudflare Registrar', state=state,
                         price=pricing(row) if state == 'available' else None))
    return dict(checked=datetime.now(UTC).isoformat(), rows=rows)
