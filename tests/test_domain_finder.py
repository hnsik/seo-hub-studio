from unittest import TestCase
from unittest.mock import patch

import domain_finder

AVAILABLE = 'available.example'
TAKEN = 'taken.example'
ACCOUNT = 'd' * 32
TOKEN = 'sample-registrar-token'


class DomainFinderTests(TestCase):
    def test_generates_editable_candidates_for_unicode_zones_and_hosting(self):
        rows = domain_finder.generate(dict(phrase='SEO Hub', endings=['.com', '.рф', '.vercel.app']))
        self.assertEqual([row['label'] for row in rows[:3]], ['seo-hub.com', 'seo-hub.рф', 'seo-hub.vercel.app'])
        self.assertEqual(rows[1]['name'], 'seo-hub.xn--p1ai')
        self.assertEqual(rows[2]['platform'], 'Vercel')
        for invalid in (dict(phrase='$$$', endings=['.com']), dict(phrase='x', endings=['/host'])):
            with self.assertRaises(ValueError):
                domain_finder.generate(invalid)

    def test_rdap_checks_registration_but_not_found_and_host_404_are_not_availability(self):
        record = dict(events=[dict(eventAction='registration', eventDate='2025-01-01T10:00:00Z')],
                      entities=[dict(roles=['registrar'], vcardArray=['vcard', [
                          ['fn', {}, 'text', 'Public Registrar'],
                          ['email', {}, 'text', 'private@example.org'],
                      ]])])

        def lookup(name):
            status = 'undisclosed' if name == TAKEN else 'not_found'
            report = dict(status=status, source='https://rdap.example.org/domain/' + name, expiration=None)
            return report, record if name == TAKEN else None

        def missing(url, allowed, limit, observation, **options):
            self.assertTrue(options['same_origin'])
            self.assertEqual(url, 'https://candidate.pages.dev/')
            observation['status'] = 404
            raise ValueError('HTTP 404')

        with (patch('domain_expiration.lookup', side_effect=lookup),
              patch('domain_finder.fetch_resource', side_effect=missing)):
            report = domain_finder.public_checks(dict(names=[TAKEN.upper(), AVAILABLE, 'candidate.pages.dev']))
        self.assertEqual([row['state'] for row in report['rows']], ['registered', 'not_found', 'page_missing'])
        self.assertEqual(report['rows'][0]['registrar'], 'Public Registrar')
        self.assertEqual(report['rows'][0]['registered'], '2025-01-01T10:00:00+00:00')
        self.assertNotIn('private@example.org', str(report))

    def test_reports_only_confirmed_registrar_prices_and_never_calls_registration(self):
        records = [
            dict(name=AVAILABLE, registrable=True,
                 pricing=dict(currency='USD', registration_cost='9.25', renewal_cost='10.50')),
            dict(name=TAKEN, registrable=False, reason='domain_unavailable'),
            dict(name='third.example', registrable=True, pricing=dict(currency='USD', registration_cost='NaN')),
            dict(name='third.example', registrable=False, reason='domain_premium'),
            dict(name='unrequested.example', registrable=True),
        ]
        with patch('cloudflare_api.request', return_value=dict(domains=records)) as api:
            result = domain_finder.registrar_checks(dict(account=ACCOUNT, token=TOKEN,
                names=[AVAILABLE, TAKEN, 'third.example', 'omitted.example']))
            with self.assertRaises(ValueError):
                domain_finder.registrar_checks(dict(account=ACCOUNT, token=TOKEN, names=['sample.vercel.app']))
        verb, route, token, body = api.call_args.args
        self.assertEqual((verb, route, token), ('POST', f'/accounts/{ACCOUNT}/registrar/domain-check', TOKEN))
        self.assertEqual(body['domains'], [AVAILABLE, TAKEN, 'third.example', 'omitted.example'])
        api.assert_called_once()
        rows = result['rows']
        self.assertEqual([row['state'] for row in rows], ['available', 'domain_unavailable', 'unavailable', 'unavailable'])
        self.assertEqual(rows[0]['price'], dict(currency='USD', registration_cost='9.25', renewal_cost='10.50'))
