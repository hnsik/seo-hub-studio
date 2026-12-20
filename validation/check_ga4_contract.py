"""Validate generated GA4 requests against two downloaded public Google API references."""
import argparse
from datetime import date
import json
from pathlib import Path
import re
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import analytics
import traffic_analytics
import traffic_segments


def require(condition, location):
    if not condition:
        raise ValueError('Unexpected GA4 contract at ' + location)


def validate(value, schema, definitions, fields, location='request'):
    if '$ref' in schema:
        schema = definitions[schema['$ref']]
    kind = schema['type']
    if kind == 'object':
        require(isinstance(value, dict), location)
        for key, item in value.items():
            nested = location + '.' + key
            require(key in schema['properties'], nested)
            if key in ('name', 'fieldName'):
                fields.add(item)
            validate(item, schema['properties'][key], definitions, fields, nested)
    elif kind == 'array':
        require(isinstance(value, list), location)
        for item in value:
            validate(item, schema['items'], definitions, fields, location + '[]')
    elif kind == 'string':
        require(isinstance(value, str) and value in schema.get('enum', [value]), location)
        if schema.get('format') == 'int64':
            require(re.fullmatch(r'[0-9]+', value) and int(value) < 2**63, location)
    elif kind == 'boolean':
        require(type(value) is bool, location)
    else:
        raise ValueError('Unsupported request type at ' + location)


def check(discovery, reference):
    method = discovery['resources']['properties']['methods']['batchRunReports']
    require(method['httpMethod'] == 'POST' and discovery['version'] == 'v1beta', 'method or version')
    require(discovery['rootUrl'] == 'https://' + analytics.API_HOSTS['ga4'] + '/', 'host')
    path = '/' + method['path'].replace('{+property}', 'properties/10101')
    documented = set(re.findall(r'<td>\s*<code[^>]*>(\w+)</code>\s*</td>', reference))
    dimensions_and_metrics = set()
    calls = []

    def intercept(provider, route, token, body):
        require(provider == 'ga4' and route == path, 'provider or route')
        validate(body, method['request'], discovery['schemas'], dimensions_and_metrics)
        requests = body['requests']
        require(1 <= len(requests) <= 5, 'batch length')
        calls.append(len(requests))
        return dict(reports=[dict(rows=[]) for _ in requests])

    with patch('analytics.request', side_effect=intercept):
        parameters = ('10101', 'sample-read-only', date(2026, 1, 1), date(2026, 1, 31))
        traffic_analytics.ga4_rows(*parameters)
        for group in traffic_segments.GROUPS:
            traffic_segments.request_ga4(group, *parameters)
    require(not dimensions_and_metrics - documented, str(dimensions_and_metrics - documented))
    require(len(calls) == 6 and sum(calls) == 15, 'number of generated reports')
    print(f"GA4 schema {discovery['revision']}. Verified {len(calls)} batches, {sum(calls)} requests, "
          f"{len(dimensions_and_metrics)} metric and dimension names. No property accessed.")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('discovery_json', type=Path)
    parser.add_argument('api_schema_html', type=Path)
    args = parser.parse_args()
    check(json.loads(args.discovery_json.read_bytes()), args.api_schema_html.read_text(encoding='utf-8'))
