"""Read-only editorial recommendations from locally saved evidence."""
from datetime import UTC, date, datetime, timedelta

import re

import analytics
from indexing import property_contains
import link_checks
from render import canonical, external
import site_health
from storage import Conflict
from editorial import pages
from link_manager import locations
from site_audit import check_site


WINDOW = 14


def search_change(reports):
    report = next((item for item in reports if item['provider'] == 'google' and item['dimension'] == 'date'), None)
    if not report:
        return None
    rows = {row['key']: row for row in report['rows']}
    newest = date.fromisoformat(report['end'])
    if newest.toordinal() < WINDOW * 2:
        return None
    days = [(newest - timedelta(days=offset)).isoformat() for offset in range(WINDOW * 2)]
    if not all(day in rows for day in days):
        return None
    metrics = []
    for field in ('clicks', 'impressions'):
        values = [analytics.number(rows[day].get(field)) for day in days]
        if any(value is None for value in values):
            continue
        recent, previous = sum(values[:WINDOW]), sum(values[WINDOW:])
        metrics.append(dict(field=field, recent=recent, previous=previous,
                            change=round(100 * (recent - previous) / previous, 1) if previous else None))
    if not metrics:
        return None
    return dict(property=report['target'], recent_start=days[WINDOW - 1], recent_end=days[0],
                previous_start=days[-1], previous_end=days[WINDOW], metrics=metrics)


def source_list(project):
    """Only the author can designate a source, by placing it in a Sources block."""
    sources = {}
    for page, block, line, caption, url in locations(project):
        if block['kind'] == 'sources' and line is not None and external(url):
            sources.setdefault((page.get('slug', ''), url), dict(
                name=page['name'], slug=page.get('slug', ''), url=url, caption=caption[:150]))
    return list(sources.values())


def snapshots(db, ident):
    # Group by input type so an uploaded HTML fragment cannot be compared with a live document.
    groups = {}
    for row in db.execute('''SELECT requested, created, json_extract(payload,'$.input') AS mode,
            json_extract(payload,'$.public.address') AS final,
            json_extract(payload,'$.public.fingerprint') AS fingerprint,
            json_extract(payload,'$.public.title') AS title,
            json_extract(payload,'$.public.headings') AS headings,
            json_extract(payload,'$.public.canonical') AS canonical
            FROM competitor_snapshots WHERE project_id=? ORDER BY created DESC, rowid DESC LIMIT 100''', (ident,)):
        if row['mode'] not in ('url', 'html'):
            continue
        group = groups.setdefault((row['requested'], row['mode']), [])
        if len(group) < 2:
            group.append(dict(row))
    return groups


def source_changes(project, groups):
    results = []
    for source in source_list(project):
        observations = []
        for mode in ('url', 'html'):
            pair = groups.get((source['url'], mode), [])
            if not pair:
                continue
            newest = pair[0]
            previous = pair[1] if len(pair) > 1 else None
            fields = [('final', 'Адрес после переходов'), ('title', 'Заголовок страницы'),
                      ('fingerprint', 'Текст'), ('headings', 'Заголовки разделов'), ('canonical', 'Canonical')]
            changes = [label for key, label in fields if previous and previous[key] != newest[key]]
            observations.append(dict(mode=mode, current=newest['created'],
                                     previous=previous['created'] if previous else '', changes=changes))
        results.append(dict(**source, observations=observations))
    return results


def dated_facts(page, today, max_age):
    for block in page['blocks']:
        if block['kind'] not in ('facts', 'statistics'):
            continue
        for line in block['body'].splitlines():
            caption, _, value = line.partition('|')
            for match in re.finditer(r'(?<!\d)((?:19|20)\d{2})(-\d{2}-\d{2})?(?!\d)', value):
                # A bare number may be a price. Only accept years with a time marker.
                if not match[2] and not re.search(
                        r'(?:\bза|\bна|as of|updated|\bв)\s*$',
                        value[:match.start()].lower()) and not re.match(
                            r'\s*г(?:од[ауе]?)?\b', value[match.end():].lower()):
                    continue
                try:
                    stamp = date.fromisoformat(match[0] if match[2] else match[0] + '-12-31')
                except ValueError:
                    continue
                if (today - stamp).days >= max_age:
                    yield dict(page=page['name'], evidence=f'Характеристика «{caption.strip()[:100]}» · {match[0]}.',
                               action='Найдите последнее значение в первоисточнике. Для исторических данных уточните период.')
                    break


def build(store, data):
    with store.connect() as db:
        db.execute('BEGIN')
        project = store.get_in_transaction(db, data.get('id'))
        if 'revision' in data and (type(data['revision']) is not int or data['revision'] != project['revision']):
            raise Conflict('Проект изменился. Откройте проверку контента заново.')
        daily = analytics.latest_daily(db, project['id'])
        reports = [daily] if daily else analytics.saved_reports(db, project['id'])
        base = canonical(project)
        reports = [r for r in reports if base and r['provider'] == 'google' and property_contains(r['target'], base)]
        health = site_health.history(db, project['id'])
        groups = snapshots(db, project['id'])
        links = next((row for row in link_checks.history(db, project['id'])
                      if row['revision'] == project['revision']), None)
    result = review(project, store.assets, reports, health, data.get('max_age', 180), groups=groups, links=links)
    return dict(result, revision=project['revision'])


def review(project, directory, reports, health, max_age, today=None, *, groups=None, links=None):
    if type(max_age) is not int or not 30 <= max_age <= 730:
        raise ValueError('Укажите порог от 30 до 730 дней.')
    today = today or datetime.now(UTC).date()
    findings = []
    sources = source_changes(project, groups or {})
    for source in sources:
        for entry in source['observations']:
            if entry['changes']:
                medium = 'Загруженный HTML' if entry['mode'] == 'html' else 'Снимок URL'
                changes = ', '.join(entry['changes'])
                findings.append(dict(page=source['name'],
                    evidence=f"{medium} · {source['caption']} · {entry['previous'][:10]} → {entry['current'][:10]} · {changes}",
                    action='Сверьте изменившиеся разделы, цифры и цитаты с источником. Уточните ссылку и описание.'))
    for page in pages(project):
        findings.extend(dated_facts(page, today, max_age))
        markers = [block['body'].strip() for block in page['blocks'] if block['kind'] == 'last_updated']
        stamps = []
        for marker in markers:
            try:
                stamp = date.fromisoformat(marker)
            except ValueError:
                continue
            if stamp <= today:
                stamps.append(stamp)
        updated = max(stamps, default=None)
        if updated is None:
            findings.append(dict(page=page['name'], evidence='Нет действительной даты обновления.',
                                 action='Проверьте характеристики и источники. Укажите дату после содержательных правок.'))
        elif (today - updated).days >= max_age:
            findings.append(dict(page=page['name'], evidence=f'Последнее указанное обновление: {updated}.',
                                 action='Сверьте характеристики с официальными источниками и обновите изменившиеся сведения.'))

    for item in check_site(project, directory)['findings']:
        if item['level'] == 'error':
            findings.append(dict(page=item['page'], evidence=item['message'],
                                 action='Исправьте адрес или замените недоступный материал в редакторе.'))

    observed = {}
    for item in health:
        observed.setdefault(item['requested'], item)
    for page, _, _, caption, url in locations(project):
        snapshot = observed.get(url)
        if snapshot and (snapshot.get('error') or (snapshot.get('http') or 0) >= 400):
            findings.append(dict(page=page['name'],
                                 evidence=f'{caption} · {url} · {snapshot["created"][:10]} · '
                                          f'{snapshot.get("error") or snapshot.get("http")}',
                                 action='Перепроверьте источник. При подтверждённой недоступности замените ссылку.'))
    if links:
        for entry in links['findings']:
            if entry.get('kind') != 'external' or entry['status'] not in ('broken', 'redirected'):
                continue
            action = ('Сверьте конечный адрес и укажите прямую ссылку.' if entry['status'] == 'redirected' else
                      'Проверьте доступность материала и замените нерабочую ссылку.')
            findings.append(dict(page=entry['page'],
                evidence=links['checked_at'][:10] + ' · ' + entry['target'].split('?')[0][:200], action=action))
    return dict(findings=findings[:100], total=len(findings), search=search_change(reports),
                sources=sources[:100], source_count=len(sources))
