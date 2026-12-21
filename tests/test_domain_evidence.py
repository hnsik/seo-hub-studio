from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app import make_server
import domain_evidence as evidence
import domain_archive

NAME = 'blue-harbor.example'


def entry(year):
    stamp = f'{year}0119000000'
    url = 'https://' + NAME + '/'
    return dict(at=domain_archive.capture_time(stamp), timestamp=stamp, original=url, url=domain_archive.replay(stamp, url))


def sample(year, terms, outbound=0):
    return dict(name=NAME, at=entry(year)['at'], status='found', title='Sample ' + str(year),
                terms=terms.split(), outbound=outbound, link_hosts=[dict(host=f'source{year}.example', count=1)])


class DomainEvidenceTests(TestCase):
    def setUp(self):
        self.folder = self.enterContext(TemporaryDirectory())
        with make_server(self.folder) as server:
            self.store = server.store
            self.ident, self.other = [item['id'] for item in self.store.list()[:2]]

    def test_idna_mark_checks_ignore_unrelated_substrings_and_bound_input(self):
        self.assertEqual(evidence.mark_matches(NAME, 'Blue Harbor\nblue\nbor\nHarb'), [
            dict(mark='Blue Harbor', label='blue-harbor', kind='exact'),
            dict(mark='blue', label='blue-harbor', kind='part')])
        self.assertEqual(evidence.mark_matches('xn--e1afmkfd.xn--p1ai', 'ПРИМЕР')[0]['kind'], 'exact')
        for value in ([1], 'x' * 151, 'name\n' * 101):
            with self.assertRaises(ValueError):
                evidence.mark_matches(NAME, value)

    def test_gaps_registration_late_failures_and_comparison_survive_restart(self):
        with self.store.connect() as db:
            evidence.remember(db, self.ident, 'index', dict(name=NAME, status='found',
                              captures=[entry(year) for year in (2025,2024,2021,2018)]))
            evidence.remember(db, self.ident, 'registration', dict(name=NAME, state='registered', provider='RDAP'))
            evidence.remember(db, self.ident, 'capture', sample(2024,'coast lighthouse water',33))
            evidence.remember(db, self.ident, 'capture', sample(2018,'coffee brewery tea',3))
            for kind, data in [('index', {}),('capture',dict(at=entry(2018)['at'])),('capture',dict(at=entry(2021)['at']))]:
                evidence.remember(db, self.ident, kind, dict(name=NAME, status='unavailable', **data))
        with make_server(self.folder) as server, server.store.connect() as db, patch('domain_archive.fetch_resource') as network:
            self.assertEqual(evidence.names(db, self.ident), [NAME])
            self.assertEqual(evidence.names(db, self.other), [])
            self.assertFalse(evidence.timeline(db, self.other, dict(name=NAME))['rows'])
            report = evidence.timeline(db, self.ident, dict(name=NAME, marks='Blue\nPrivate name'))
            self.assertNotIn('Private name', ''.join(db.iterdump()))
            self.assertEqual(report['registration']['value']['state'], 'registered')
            self.assertEqual(report['index']['status'], 'unavailable')
            self.assertEqual(report['gaps'], [dict(start=2019,end=2020),dict(start=2022,end=2023)])
            first, failed, next_record, pending = report['rows']
            self.assertEqual(first['entry']['value']['title'], 'Sample 2018')
            self.assertEqual(first['entry']['status'], 'unavailable')
            self.assertIsNone(failed['entry']['value'])
            self.assertIsNone(pending['entry'])
            change = next_record['change']
            self.assertEqual(change['link_change'], 30)
            self.assertTrue(change['changed_topic'])
            self.assertEqual(change['new_hosts'], ['source2024.example'])
            self.assertEqual(change['previous'], first['at'])
            network.assert_not_called()

    def test_sparse_topics_do_not_trigger_false_alarm_and_report_differences(self):
        result = evidence.change(sample(2001,'beach'), sample(2017,'coast'))
        self.assertFalse(result['changed_topic'])
        self.assertEqual(result['absent_terms'], ['beach'])
        with self.store.connect() as db:
            for year in (2018,2020,2019):
                evidence.remember(db,self.ident,'capture',sample(year,'green coast walk'))
            data = evidence.timeline(db,self.ident,dict(name=NAME))
            self.assertEqual(data['gaps'], [])
            self.assertIsNone(data['index'])
            self.assertIsNone(data['registration'])
            self.assertFalse(data['rows'][2]['change']['changed_topic'])
