"""Read-only editorial recommendations from locally saved evidence."""
from datetime import UTC, date, datetime, timedelta

import analytics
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


def review(project, directory, reports, health, max_age, today=None):
    if type(max_age) is not int or not 30 <= max_age <= 730:
        raise ValueError('Укажите порог от 30 до 730 дней.')
    today = today or datetime.now(UTC).date()
    findings = []
    for page in pages(project):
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
    return dict(findings=findings[:100], total=len(findings), search=search_change(reports))
