from datetime import UTC, datetime, timedelta
import json
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app import make_server
import domain_expiration as registration


def response(domain, *dates):
    return dict(objectClassName='domain', ldhName=domain, events=[
        dict(eventAction='expiration', eventDate=date) for date in dates
    ])


class DomainExpirationTests(TestCase):
    def test_normalizes_names_without_guessing_another_domain(self):
        self.assertEqual(registration.normalize_domain(' ExAmple.ORG. '), 'example.org')
        self.assertEqual(registration.normalize_domain('пример.рф'), 'xn--e1afmkfd.xn--p1ai')
        self.assertEqual(registration.normalize_domain('xn--strae-oqa.de'), 'xn--strae-oqa.de')
        for invalid in ('https://example.org/', 'example.org:443', 'example.org/a', 'localhost',
                        '127.0.0.1', 'example.123', 'x..org', 'straße.de'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                registration.normalize_domain(invalid)

    def test_reads_iana_and_accepts_only_matching_registry_domain_with_a_unique_expiration(self):
        authority = 'https://rdap.example.org/service/'
        other = 'https://rdap.example.net/'
        domain = 'example.org'
        date = '2030-03-05T12:30:00+02:00'
        equivalent = '2030-03-05T10:30:00Z'
        bootstrap = {'services': [[['org'], ['http://insecure.example.org/', authority, other]]]}
        payloads = [bootstrap, response('other.org', equivalent), response(domain, date, equivalent)]
        fetched = []

        def service(url, types, limit, **options):
            self.assertEqual(types, {'application/json', 'application/rdap+json'})
            self.assertTrue(options['same_origin'])
            fetched.append(url)
            return json.dumps(payloads.pop(0)).encode(), url, 'utf-8'

        registration.registry.cache_clear()
        self.addCleanup(registration.registry.cache_clear)
        with patch('domain_expiration.fetch_resource', side_effect=service):
            report = registration.inspect(domain)
            self.assertEqual(registration.inspect('example.invalid')['status'], 'unsupported')
        self.assertEqual(fetched, [registration.IANA_REGISTRY, authority + 'domain/example.org',
                                   other + 'domain/example.org'])
        self.assertEqual(report['status'], 'verified')
        self.assertEqual(report['expiration'], '2030-03-05T10:30:00+00:00')
        self.assertEqual(report['source'], other + 'domain/example.org')
        self.assertEqual(registration.parse_expiration(
            response(domain, date, '2030-03-06T12:30:00Z'), domain), ('conflict', None))
        self.assertEqual(registration.parse_expiration(
            response(domain, '2030-01-01', '2030-01-01T00:00:00'), domain), ('undisclosed', None))

    def test_registry_404_is_reported_as_missing_record(self):
        def missing(url, types, limit, observation, **options):
            observation.update(url=url, status=404)
            raise ValueError('HTTP 404')

        with (patch('domain_expiration.registry', return_value={'org': ('https://rdap.example.org/',)}),
              patch('domain_expiration.fetch_resource', side_effect=missing)):
            report = registration.inspect('www.example.org')
        self.assertEqual(report['status'], 'not_found')
        self.assertIsNone(report['expiration'])
        self.assertTrue(report['source'].endswith('/domain/www.example.org'))

    def test_reminders_survive_restart_respect_thresholds_and_clear_after_renewal(self):
        root = self.enterContext(TemporaryDirectory())
        clock = datetime(2030, 2, 1, tzinfo=UTC)
        report = dict(domain='example.org', status='verified', checked=clock.isoformat(),
                      expiration=(clock + timedelta(days=30)).isoformat(), source='https://rdap.example.org/')
        with make_server(root) as server, server.store.connect() as db:
            project = server.store.list()[0]['id']
            registration.save(db, project, report)
            self.assertEqual(registration.reminders(db, clock)[0]['threshold'], 30)
            self.assertEqual(registration.reminders(db, clock + timedelta(days=16))[0]['threshold'], 14)
            self.assertEqual(registration.reminders(db, clock + timedelta(days=23))[0]['threshold'], 7)
            self.assertEqual(registration.reminders(db, clock + timedelta(days=29))[0]['threshold'], 1)
            self.assertTrue(registration.reminders(db, clock + timedelta(days=30))[0]['expired'])
            self.assertEqual(registration.configure(db, project, 'EXAMPLE.ORG.', [1, 7]), [7, 1])
            with self.assertRaises(ValueError):
                registration.configure(db, project, 'example.org', [True])
        with make_server(root) as server, server.store.connect() as db:
            self.assertEqual(registration.records(db, project)[0]['days'], [7, 1])
            self.assertEqual(registration.reminders(db, clock), [])
            registration.save(db, project, dict(report, status='unavailable', expiration=None))
            self.assertEqual(registration.reminders(db, clock + timedelta(days=23))[0]['threshold'], 7)
            registration.save(db, project, dict(report, checked=(clock + timedelta(days=1)).isoformat(),
                                               expiration=(clock + timedelta(days=300)).isoformat()))
            registration.save(db, project, report)
            self.assertEqual(registration.reminders(db, clock + timedelta(days=23)), [])
