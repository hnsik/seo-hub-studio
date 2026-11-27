"""Bounded calls to GitHub's first-party REST and GraphQL APIs."""
from http.client import HTTPSConnection, HTTPException
import json
import re

SHA = re.compile(r'[0-9a-f]{40}')
REPOSITORY = re.compile(r'[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}')
COMMIT_QUERY = """
mutation StudioCommit($input: CreateCommitOnBranchInput!) {
  createCommitOnBranch(input: $input) { commit { oid } }
}
"""


class Rejected(ValueError):
    """An explicit denial before GitHub accepted the operation."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def credentials(raw):
    token = raw.get('token')
    if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_]{8,1024}', token):
        raise ValueError('Введите токен доступа GitHub.')
    return token


def repository(value):
    if not isinstance(value, str) or not REPOSITORY.fullmatch(value) or value.split('/')[1] in ('.', '..'):
        raise ValueError('Введите репозиторий GitHub в формате владелец/репозиторий.')
    return value


def oid(value):
    if not isinstance(value, str) or not SHA.fullmatch(value):
        raise ValueError('GitHub вернул неизвестный идентификатор Git.')
    return value


def request(path, token, data=None, *, limit=4 * 1024 * 1024):
    if not path.startswith('/') or path.startswith('//') or any(char in path for char in ('\r', '\n')):
        raise ValueError('Некорректный путь API GitHub.')
    connection = HTTPSConnection('api.github.com', timeout=20)
    raw = json.dumps(data, ensure_ascii=True, separators=(',', ':')).encode() if data is not None else None
    try:
        connection.request('POST' if raw is not None else 'GET', path, raw, {
            'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json',
            'Accept': 'application/vnd.github+json', 'User-Agent': 'SEOHubStudio',
            'X-GitHub-Api-Version': '2022-11-28',
        })
        response = connection.getresponse()
        if not 200 <= response.status < 300:
            messages = {
                401: 'GitHub отклонил токен.',
                403: 'У токена нет прав на операцию или GitHub ограничил запросы.',
                404: 'GitHub не нашёл репозиторий, ветку или настроенный сайт Pages.',
                409: 'GitHub сообщил конфликт данных.',
                422: 'GitHub отклонил параметры операции.',
                429: 'GitHub ограничил частоту запросов.',
            }
            message = messages.get(response.status, f'GitHub вернул HTTP {response.status}.')
            if 400 <= response.status < 500 and response.status != 408:
                raise Rejected(message, response.status)
            raise ValueError(message)
        payload = response.read(limit + 1)
        if len(payload) > limit:
            raise ValueError('Ответ GitHub превышает допустимый размер.')
        return json.loads(payload)
    except (OSError, HTTPException, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError('Ответ GitHub не подтверждён. Сверьте состояние репозитория.') from exc
    finally:
        connection.close()


def commit(repository_name, branch, head, subject, detail, changes, token):
    options = dict(branch=dict(repositoryNameWithOwner=repository_name, branchName=branch),
                   expectedHeadOid=head, message=dict(headline=subject, body=detail), fileChanges=changes)
    response = request('/graphql', token, dict(query=COMMIT_QUERY, variables={'input': options}))
    if not isinstance(response, dict):
        raise ValueError('GitHub вернул неизвестный результат коммита.')
    if errors := response.get('errors'):
        definite = {'FORBIDDEN', 'NOT_FOUND', 'UNPROCESSABLE', 'STALE_DATA', 'VALIDATION_FAILED'}
        if isinstance(errors, list) and all(isinstance(error, dict) and error.get('type') in definite for error in errors):
            raise Rejected('GitHub отклонил коммит. Проверьте права и актуальную версию ветки.')
        raise ValueError('GitHub не подтвердил создание коммита.')
    try:
        return oid(response['data']['createCommitOnBranch']['commit']['oid'])
    except (KeyError, TypeError) as exc:
        raise ValueError('GitHub не подтвердил создание коммита.') from exc
