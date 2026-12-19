"""Normalize explicit provider quota errors without retaining response text."""
from http.client import HTTPException
import json

OPENAI_QUOTA = 'insufficient_quota'
GOOGLE_QUOTAS = {'quotaExceeded', 'dailyLimitExceeded', 'dailyLimitExceededUnreg'}


class QuotaExhausted(ValueError):
    code = 'quota_exhausted'

    def __init__(self, provider):
        super().__init__('Провайдер сообщил об исчерпании квоты API.')
        self.provider = provider


def inspect_quota(response, provider):
    if not ((provider == 'openai' and response.status == 429)
            or (provider in ('google', 'ga4') and response.status in (403, 429))):
        return
    try:
        payload = response.read(16_385)
        if len(payload) > 16_384:
            return
        body = json.loads(payload)
    except (ValueError, TypeError, OSError, HTTPException):
        return
    error = body.get('error') if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return
    if provider == 'openai':
        reached = error.get('code') == OPENAI_QUOTA or error.get('type') == OPENAI_QUOTA
    else:
        reasons = error.get('errors', [])
        reached = isinstance(reasons, list) and any(isinstance(item, dict)
            and isinstance(item.get('reason'), str) and item['reason'] in GOOGLE_QUOTAS for item in reasons)
    if reached:
        raise QuotaExhausted(provider)
