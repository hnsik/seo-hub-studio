"""Replay the same local user action concurrently. No outbound requests."""
from base64 import b32decode
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from time import time

import access_gateway
from storage import Conflict
import studio_agent
from test_access_gateway import GatewayTests
from test_github_sync import SyncTests


def concurrent(action):
    start = Barrier(4, timeout=10)

    def worker(_):
        start.wait()
        return action()

    with ThreadPoolExecutor(4) as pool:
        return list(pool.map(worker, range(4)))


def verify_sync(case):
    for n in range(10):
        case.save(title='Test '+str(n))
        plan = case.compare()

        def push():
            try:
                case.apply(plan)
                return 'ok'
            except Conflict:
                return 'stale'

        assert Counter(concurrent(push)) == {'ok': 1, 'stale': 3}
        assert len(case.remote.updates) == n+1
        assert case.compare()['state'] == 'equal'
    print('10 batches of 4 identical approved sync submissions yielded exactly 10 commits.')


def verify_mobile(case):
    for n in range(10):
        before = case.store.get(case.first['id'])
        plan = studio_agent.plan(case.store, dict(projects=[before], allowed=['content'],
                                                 content={'title': 'Test '+str(n)}))
        proposal = studio_agent.step(case.store, 'run', dict(id=plan['id']))['id']
        grant = case.start(permissions=['approve'], two_factor=True)
        credentials = dict(key=grant['pair'], otp=access_gateway.otp(b32decode(grant['seed']), int(time()//30)))
        responses = concurrent(lambda: case.request('/login', credentials))
        assert Counter(code for code, _ in responses) == {200: 1, 401: 3}
        token = next(data['session'] for code, data in responses if code == 200)

        def approve():
            return case.panel(token, 'decide', plan=proposal, confirmed=True,
                              revision=before['revision'], decision='apply')[0]

        assert Counter(concurrent(approve)) == {200: 1, 409: 3}
        after = case.store.get(before['id'])
        assert after['revision'] == before['revision']+1 and after['title'] == 'Test '+str(n)
        case.gateway.close()
    print('10 launches with four simultaneous logins and four confirmations each. Exactly 10 sessions and 10 revisions.')


for fixture, test in [(SyncTests, verify_sync), (GatewayTests, verify_mobile)]:
    case = fixture()
    try:
        case.setUp()
        test(case)
    finally:
        case.doCleanups()
