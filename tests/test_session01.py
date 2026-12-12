"""Scoped MVP regressions; all tests use the existing disposable DB fixture."""
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from fake_llm import FakeLLM
from support_agent import database, tools
from support_agent.api import create_app
from support_agent.auth import issue_token
from support_agent.graph import build_graph


def auth(email='a@example.com', role='customer', key=None):
    token, _ = issue_token(role, email if role == 'customer' else None)
    return {'Authorization': f'Bearer {token}', **({'Idempotency-Key': key} if key else {})}


@pytest.fixture
def graph(checkpointer):
    return build_graph(FakeLLM(), FakeLLM(), checkpointer)


@pytest.fixture
def client(graph):
    return TestClient(create_app(graph))


@pytest.mark.parametrize('endpoint', ['/tickets', '/tickets/stream'])
@pytest.mark.parametrize('message', ['   ', '\n\t ', ' a '])
def test_whitespace_rejected_before_ticket_or_model(client, endpoint, message):
    assert client.post(endpoint, json={'message': message}, headers=auth()).status_code == 422
    assert database.list_tickets() == []


def test_order_privacy_before_state_and_customer_serialization(client, graph):
    outputs = []
    for order_id in ('A1003', 'A9999'):
        ticket = client.post('/tickets', json={'message': f'Status {order_id}'}, headers=auth()).json()
        values = graph.get_state({'configurable': {'thread_id': ticket['ticket_id']}}).values
        assert values['order'] is None
        assert 'c@example.com' not in json.dumps(values)
        detail = client.get('/tickets/' + ticket['ticket_id'], headers=auth()).json()
        assert detail['order'] is None
        assert 'order_found=True' not in json.dumps(detail)
        outputs.append({k: detail[k] for k in ('status', 'reply', 'decision', 'policy_result', 'audit')})
    assert outputs[0] == outputs[1]


def test_foreign_order_stream_is_safe(client):
    response = client.post('/tickets/stream', json={'message': 'Status A1003'}, headers=auth())
    assert 'event: complete' in response.text
    assert 'order_found=True' not in response.text
    assert 'processing' not in response.text
    assert 'c@example.com' not in response.text


def test_historical_contamination_hidden_from_customer_retained_for_agent(client):
    foreign = tools.get_order('A1003')
    database.upsert_ticket('legacy', 'Status A1003', 'a@example.com', status='escalated', values={
        'order': foreign, 'reply': 'processing c@example.com 44 Park Street',
        'decision': {'reason': 'c@example.com', 'tool_name': 'order_status', 'order_id': 'A1003'},
        'audit': ['retrieve: order_found=True', 'tool: processing c@example.com'],
    }, audit=['retrieve: order_found=True', 'tool: processing c@example.com'])
    customer = client.get('/tickets/legacy', headers=auth()).json()
    assert customer['order'] is None
    assert all(secret not in json.dumps(customer) for secret in ('c@example.com', 'processing', 'Park Street', 'order_found=True'))
    agent = client.get('/tickets/legacy', headers=auth(role='agent')).json()
    assert agent['order'] == foreign
    assert database.get_ticket('legacy')['values']['order'] == foreign


def test_key_replay_cross_endpoint_payload_conflict_and_separate_intent(client):
    key = 'intent-01-key'
    body = {'message': '  Please refund only 500 for order A1001  '}
    first = client.post('/tickets', json=body, headers=auth(key=key)).json()
    again = client.post('/tickets/stream', json={'message': body['message'].strip()}, headers=auth(key=key))
    assert first['ticket_id'] in again.text
    assert tools.get_order('A1001')['refunded'] == 500
    conflict = client.post('/tickets', json={'message': 'Refund only 100 for order A1001'}, headers=auth(key=key))
    assert conflict.status_code == 409
    second = client.post('/tickets', json=body, headers=auth(key='intent-02-key'))
    assert second.status_code == 200
    assert tools.get_order('A1001')['refunded'] == 1000
    assert len(database.list_tickets()) == 2


def test_key_scope_is_customer_not_session(client):
    body = {'message': 'Status A1001'}
    a = client.post('/tickets', json=body, headers=auth(key='same-intent-key')).json()
    b = client.post('/tickets', json=body, headers=auth(key='same-intent-key')).json()
    assert a['ticket_id'] == b['ticket_id']
    other = client.post('/tickets', json={'message': 'Status A1002'}, headers=auth('b@example.com', key='same-intent-key')).json()
    assert other['ticket_id'] != a['ticket_id']


def test_concurrent_request_keys_execute_once(client, graph):
    entered = threading.Event()
    release = threading.Event()

    class SlowGraph:
        calls = 0

        def invoke(self, *args, **kwargs):
            self.calls += 1
            entered.set()
            assert release.wait(10)
            return graph.invoke(*args, **kwargs)

    slow = SlowGraph()
    c = TestClient(create_app(slow))
    body = {'message': 'Refund only 500 for order A1001'}
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(c.post, '/tickets', json=body, headers=auth(key='concurrent-key'))
        assert entered.wait(10)
        duplicate = c.post('/tickets', json=body, headers=auth(key='concurrent-key'))
        assert duplicate.status_code == 202
        release.set()
        assert first.result().status_code == 200
    assert slow.calls == 1
    assert tools.get_order('A1001')['refunded'] == 500
    assert len(database.list_tickets()) == 1


@pytest.mark.parametrize('endpoint', ['/tickets', '/tickets/stream'])
def test_failure_retry_recovers_committed_refund_without_execution(endpoint, graph, monkeypatch):
    class LostResponse:
        calls = 0

        def invoke(self, initial, config):
            self.calls += 1
            tools.issue_refund('A1001', 500, initial['ticket_id'], customer_email=initial['customer_email'])
            raise TimeoutError('controlled lost response')

        def stream(self, initial, config, **kwargs):
            self.invoke(initial, config)
            yield {}

    broken = LostResponse()
    client = TestClient(create_app(broken))
    body = {'message': 'Refund only 500 for order A1001'}
    first = client.post(endpoint, json=body, headers=auth(key='lost-response-key'))
    assert first.status_code == (503 if endpoint == '/tickets' else 200)
    assert database.list_tickets()[0]['status'] == 'failed'
    monkeypatch.setattr(database, 'daily_llm_capacity_available', lambda: False)
    retry = client.post('/tickets', json=body, headers=auth(key='lost-response-key'))
    assert retry.status_code == 200
    assert retry.json()['status'] == 'resolved'
    assert broken.calls == 1
    assert tools.get_order('A1001')['refunded'] == 500
    assert len(database.list_tickets()) == 1


def test_database_reservation_constraint_rolls_back_duplicate_ticket():
    barrier = threading.Barrier(2)

    def reserve(_):
        barrier.wait()
        return database.reserve_submission('a@example.com', 'race-reservation', 'Refund A1001')

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(reserve, range(2)))
    assert results[0][0] == results[1][0]
    assert sum(execute for _, execute in results) == 1
    assert len(database.list_tickets()) == 1


def test_pre_model_failure_can_retry_same_ticket(graph):
    class FailOnce:
        calls = 0

        def invoke(self, *args, **kwargs):
            self.calls += 1
            if self.calls == 1:
                raise TimeoutError('controlled failure')
            return graph.invoke(*args, **kwargs)

        def get_state(self, *args):
            return graph.get_state(*args)

    c = TestClient(create_app(FailOnce()))
    body = {'message': 'Status A1001'}
    assert c.post('/tickets', json=body, headers=auth(key='before-model-key')).status_code == 503
    tid = database.list_tickets()[0]['ticket_id']
    retried = c.post('/tickets', json=body, headers=auth(key='before-model-key')).json()
    assert retried['ticket_id'] == tid and retried['status'] == 'resolved'


def test_restart_marks_abandoned_processing_but_preserves_history():
    database.create_ticket('abandoned', 'Status A1001', 'a@example.com')
    database.upsert_ticket('pending', 'Refund A1002', 'b@example.com', status='pending_approval')
    database.recover_abandoned_tickets()
    assert database.get_ticket('abandoned')['status'] == 'failed'
    assert database.get_ticket('pending')['status'] == 'pending_approval'
    assert len(database.list_tickets()) == 2
