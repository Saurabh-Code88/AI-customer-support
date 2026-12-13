import json
import time

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from fake_llm import FakeLLM
from support_agent import api, database, tools
from support_agent.auth import jwt_secret


@pytest.fixture
def client(checkpointer, monkeypatch):
    monkeypatch.setenv('PUBLIC_CUSTOMER_DEMO', 'true')
    graph = api.create_app(__import__('support_agent.graph', fromlist=['build_graph']).build_graph(FakeLLM(), FakeLLM(), checkpointer))
    return TestClient(graph)


def entry(client, email='a@example.com'):
    r = client.post('/public-demo/session', json={'customer_email': email})
    assert r.status_code == 200
    return {'Authorization': 'Bearer ' + r.json()['access_token']}


def send(client, h, message, context=None):
    return client.post('/public-demo/message', headers=h, json={'message': message, 'context': context})


def test_disabled_by_default(client, monkeypatch):
    monkeypatch.delenv('PUBLIC_CUSTOMER_DEMO')
    assert client.get('/auth/access').json()['public_customer_demo'] is False
    assert client.post('/public-demo/session', json={'customer_email': 'a@example.com'}).status_code == 404


def test_public_and_private_entry_independent(client, monkeypatch):
    monkeypatch.setattr(api, 'APP_ENV', 'production')
    monkeypatch.setenv('REVIEWER_ACCESS_CODE', 'private-reviewer-test-code')
    monkeypatch.setenv('AGENT_ACCESS_CODE', 'private-agent-test-code')
    entry(client)
    for role, code in [('customer', 'private-reviewer-test-code'), ('agent', 'private-agent-test-code')]:
        body = {'role': role, **({'customer_email': 'a@example.com'} if role == 'customer' else {})}
        assert client.post('/auth/session', json=body).status_code == 403
        assert client.post('/auth/session', json={**body, 'access_code': code}).status_code == 200
    assert client.post('/auth/session', json={'role': 'agent', 'access_code': 'private-reviewer-test-code'}).status_code == 403


@pytest.mark.parametrize('method,path,body', [
    ('get', '/tickets', None), ('get', '/tickets/guessed', None),
    ('get', '/conversations', None), ('get', '/conversations/guessed', None),
    ('post', '/conversations', None), ('get', '/customer/orders', None),
    ('get', '/agent/approvals', None), ('get', '/analytics', None), ('get', '/demo/orders', None),
    ('post', '/demo/reset', None), ('post', '/tickets/guessed/approval', {'decision': 'approve'}),
    ('post', '/tickets', {'message': 'Refund A1001'}), ('post', '/tickets/stream', {'message': 'Refund A1001'}),
])
def test_public_token_cannot_enter_private_endpoints(client, method, path, body):
    r = getattr(client, method)(path, headers=entry(client), **({'json': body} if body else {}))
    assert r.status_code == 401


def test_ownership_context_and_previews(client, monkeypatch):
    monkeypatch.setattr(api, 'TICKET_RATE_LIMIT_PER_SESSION', 100)
    monkeypatch.setattr(__import__('support_agent.public_demo', fromlist=['x']), 'TICKET_RATE_LIMIT_PER_SESSION', 100)
    monkeypatch.setattr(__import__('support_agent.public_demo', fromlist=['x']), 'TICKET_RATE_LIMIT_PER_IP', 100)
    h = entry(client)
    first = send(client, h, 'I want a refund').json()
    assert first['status'] == 'needs_info'
    second = send(client, h, 'A1001', first['context']).json()
    assert 'Refund preview' in second['reply'] and '1,499.00' in second['reply']
    follow = send(client, h, 'Where is it?', second['context']).json()
    assert 'delivered' in follow['reply']
    denied = send(client, h, 'Where is order A1003?', second['context']).json()
    assert denied['status'] == 'denied' and denied['order'] is None
    assert 'processing' not in json.dumps(denied)
    other = entry(client)
    assert send(client, other, 'Where is it?', second['context']).status_code == 400
    assert 'order_id' in jwt.decode(second['context'], options={'verify_signature': False})
    assert send(client, other, 'Where is it?').json()['status'] == 'needs_info'


@pytest.mark.parametrize('email,message,status,phrase', [
    ('a@example.com', 'Where is A1001?', 'resolved', 'delivered'),
    ('b@example.com', 'Refund A1002', 'resolved', 'Approval preview'),
    ('d@example.com', 'Refund A1004', 'denied', '30-day'),
    ('e@example.com', 'Refund A1005', 'denied', 'not been delivered'),
    ('c@example.com', 'Change address A1003', 'resolved', 'no address was changed'),
    ('e@example.com', 'Change address A1005', 'denied', 'before shipping'),
    ('a@example.com', 'Refund only 0 for A1001', 'denied', 'positive'),
    ('a@example.com', 'Refund only -10 for A1001', 'denied', 'positive'),
    ('a@example.com', 'Refund only NaN for A1001', 'denied', 'positive'),
    ('a@example.com', 'Refund only abc for A1001', 'denied', 'positive'),
    ('a@example.com', 'Refund only 1e99999 for A1001', 'denied', 'exceeds'),
    ('a@example.com', 'Refund only 9999 for A1001', 'denied', 'exceeds'),
])
def test_scenarios(client, email, message, status, phrase):
    result = send(client, entry(client, email), message)
    assert result.status_code == 200
    assert result.json()['status'] == status and phrase in result.json()['reply']


def test_no_records_tools_graph_or_llm_mutations(client, monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError('Real execution attempted')
    monkeypatch.setattr(tools, 'run_tool', blocked)
    monkeypatch.setattr(FakeLLM, 'invoke', blocked)
    monkeypatch.setattr(FakeLLM, 'with_structured_output', blocked)
    import fake_llm
    monkeypatch.setattr(fake_llm._Structured, 'invoke', blocked)
    def snapshot():
        with database.get_engine().connect() as conn:
            return {t: conn.execute(text('SELECT * FROM "' + t + '"')).fetchall()
                    for t in inspect(conn).get_table_names() if t != 'usage_counters'}
    before = snapshot()
    h = entry(client)
    assert send(client, h, 'Refund A1001').status_code == 200
    assert client.get('/public-demo/orders', headers=h).status_code == 200
    assert snapshot() == before


def test_input_tokens_and_limits(client):
    h = entry(client)
    assert send(client, h, '   ').status_code == 422
    assert send(client, h, 'x' * 2001).status_code == 422
    assert send(client, h, 'x' * 20000).status_code == 413
    token = jwt.decode(h['Authorization'].split()[1], options={'verify_signature': False})
    token['exp'] = int(time.time()) - 1
    expired = jwt.encode(token, jwt_secret(), algorithm='HS256')
    assert send(client, {'Authorization': 'Bearer ' + expired}, 'Track A1001').status_code == 401
    assert send(client, {'Authorization': 'Bearer tampered'}, 'Track A1001').status_code == 401
    assert send(client, {}, 'Track A1001').status_code == 401
    for _ in range(4):
        assert send(client, h, 'Track A1001').status_code == 200
    assert send(client, h, 'Track A1001').status_code == 429


def test_session_limits_and_context_tampering(client):
    h = entry(client)
    assert send(client, h, 'Track A1001', 'tampered').status_code == 400
    for _ in range(9):
        entry(client)
    assert client.post('/public-demo/session', json={'customer_email': 'a@example.com'}).status_code == 429


def test_private_token_rejected_and_public_toggle_revokes(client, monkeypatch):
    from support_agent.auth import issue_token
    private, _ = issue_token('customer', 'a@example.com')
    assert send(client, {'Authorization': 'Bearer ' + private}, 'Track A1001').status_code == 401
    h = entry(client)
    monkeypatch.setenv('PUBLIC_CUSTOMER_DEMO', 'false')
    assert send(client, h, 'Track A1001').status_code == 404


def test_partial_amount_survives_clarification_and_unrelated_requests(client):
    h = entry(client)
    first = send(client, h, 'Refund only 500').json()
    second = send(client, h, 'A1001', first['context']).json()
    assert '500.00' in second['reply']
    other = send(client, h, 'Tell me a joke', second['context']).json()
    assert other['status'] == 'unsupported' and 'eligible' not in other['reply']
