"""Dated project evidence for manual review of domain history and existing names."""
from datetime import UTC, datetime
import json
import re
from unicodedata import normalize

import domain_archive
from domain_expiration import normalize_domain


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS domain_evidence(
        project TEXT NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL, stamp TEXT NOT NULL,
        attempted TEXT NOT NULL, status TEXT NOT NULL, observed TEXT, payload TEXT,
        PRIMARY KEY(project,name,kind,stamp))''')


def remember(db, project, kind, result):
    name = normalize_domain(result['name'])
    stamp = result['at'] if kind == 'capture' else ''
    now = datetime.now(UTC).isoformat()
    state = result['state'] if kind == 'registration' else result['status']
    # A single failed refresh never clears the last usable observation.
    usable = state != 'unavailable'
    db.execute('''INSERT INTO domain_evidence VALUES (?,?,?,?,?,?,?,?)
        ON CONFLICT(project,name,kind,stamp) DO UPDATE SET attempted=excluded.attempted,
        status=excluded.status, observed=COALESCE(excluded.observed,domain_evidence.observed),
        payload=COALESCE(excluded.payload,domain_evidence.payload)
        WHERE excluded.attempted>=domain_evidence.attempted''',
        (project, name, kind, stamp, now, state, now if usable else None,
         json.dumps(result, ensure_ascii=False) if usable else None))


def names(db, project):
    return [row['name'] for row in db.execute('''SELECT name FROM domain_evidence WHERE project=?
                GROUP BY name ORDER BY max(attempted) DESC,name''', (project,))]


def mark_matches(name, supplied):
    if not isinstance(supplied, str) or len(supplied) > 10000 or len(supplied.splitlines()) > 100:
        raise ValueError('Введите не более 100 названий общей длиной до 10 000 символов.')
    try:
        labels = name.encode('ascii').decode('idna').casefold().split('.')[:-1]
    except UnicodeError:
        labels = name.split('.')[:-1]
    matches = []
    for mark in dict.fromkeys(line.strip() for line in supplied.splitlines() if line.strip()):
        if len(mark) > 150:
            raise ValueError('Название в списке длиннее 150 символов.')
        parts = re.findall(r'[^\W_]+', normalize('NFKC', mark).casefold())
        compact = ''.join(parts)
        if not compact:
            continue
        for label in labels:
            words = label.split('-')
            if label.replace('-', '') == compact:
                matches.append(dict(mark=mark, label=label, kind='exact'))
                break
            if len(compact) >= 3 and any(''.join(words[i:j]) == compact
                    for i in range(len(words)) for j in range(i+1, len(words)+1)):
                matches.append(dict(mark=mark, label=label, kind='part'))
                break
    return matches


def change(before, after):
    a, b = set(before['terms']), set(after['terms'])
    old, new = ({entry['host'] for entry in item['link_hosts']} for item in (before, after))
    return dict(previous=before['at'], title_changed=before['title'] != after['title'],
                new_terms=sorted(b-a), absent_terms=sorted(a-b),
                changed_topic=min(len(a), len(b)) >= 3 and not (a & b),
                new_hosts=sorted(new-old), absent_hosts=sorted(old-new),
                link_change=after['outbound']-before['outbound'])


def timeline(db, project, data):
    name = normalize_domain(data.get('name'))
    matches = mark_matches(name, data.get('marks', ''))
    evidence = db.execute('''SELECT * FROM domain_evidence WHERE project=? AND name=? ORDER BY stamp''',
                          (project, name))
    records = {}
    reports = {}
    for item in evidence:
        value = json.loads(item['payload']) if item['payload'] else None
        entry = dict(status=item['status'], attempted=item['attempted'], observed=item['observed'], value=value)
        if item['kind'] == 'capture':
            reports[item['stamp']] = entry
        else:
            records[item['kind']] = entry
    index = records.get('index')
    dates = {item['at']: item for item in ((index or {}).get('value') or {}).get('captures', [])}
    previous = None
    rows = []
    for stamp in sorted(dates.keys() | reports.keys()):
        entry = reports.get(stamp)
        value = entry['value'] if entry else None
        row = dict(at=stamp, entry=entry, capture=dates.get(stamp), change=None)
        if value:
            if previous:
                row['change'] = change(previous, value)
            previous = value
        rows.append(row)
    years = sorted({int(row['at'][:4]) for row in rows})
    gaps = [dict(start=left+1, end=right-1) for left, right in zip(years, years[1:]) if right-left > 1]
    return dict(name=name, registration=records.get('registration'), index=index, rows=rows,
                matches=matches, gaps=gaps, backlinks=domain_archive.backlink_evidence(db, project, name))
