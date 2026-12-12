import json

import pytest
from fastapi.testclient import TestClient

from fake_llm import FakeLLM
from support_agent import database, tools
from support_agent.api import create_app
from support_agent.auth import issue_token
from support_agent.graph import build_graph


def headers(email='a@example.com', role='customer', key=None):
    token, _ = issue_token(role, email)
    return {'Authorization': 'Bearer ' + token, **({'Idempotency-Key': key} if key else {})}


@pytest.fixture
def client(checkpointer):
    return TestClient(create_app(build_graph(FakeLLM(), FakeLLM(), checkpointer)))


def new(client, email='a@example.com'):
    return client.post('/conversations', headers=headers(email)).json()['conversation_id']


def send(client, cid, message, email='a@example.com', key=None):
    return client.post('/tickets', headers=headers(email, key=key), json={'message': message, 'conversation_id': cid})


def test_refund_clarification_resumes_ticket_and_ordered_history(client):
    cid = new(client)
    first = send(client, cid, 'I want a refund.').json()
    second = send(client, cid, 'A1001').json()
    assert first['status'] == 'needs_info'
    assert second['status'] == 'resolved'
    assert first['ticket_id'] == second['ticket_id']
    assert tools.get_order('A1001')['refunded'] == 1499
    history = client.get('/conversations/' + cid, headers=headers()).json()['messages']
    assert [m['role'] for m in history] == ['user', 'assistant', 'user', 'assistant']
    assert [m['position'] for m in history] == [1, 2, 3, 4]
    assert 'refund' in history[-1]['content'].lower()
    assert len(database.list_tickets()) == 1


def test_address_clarification_and_contextual_followup(client):
    cid = new(client, 'c@example.com')
    first = send(client, cid, 'Change address for order A1003', 'c@example.com').json()
    second = send(client, cid, '10 New Street, Delhi', 'c@example.com').json()
    assert first['status'] == 'needs_info'
    assert second['ticket_id'] == first['ticket_id'] and second['status'] == 'resolved'
    assert tools.get_order('A1003')['address'] == '10 New Street, Delhi'
    follow = send(client, cid, 'Where is it?', 'c@example.com').json()
    assert follow['status'] == 'resolved' and 'processing' in follow['reply']
    assert follow['ticket_id'] != first['ticket_id']


def test_unrelated_request_new_ticket_not_pending_refund(client):
    cid = new(client)
    first = send(client, cid, 'I want a refund.').json()
    other = send(client, cid, 'Where is order A1001?').json()
    assert other['ticket_id'] != first['ticket_id']
    assert tools.get_order('A1001')['refunded'] == 0


def test_conversation_ownership_all_routes_and_key_binding(client):
    cid = new(client)
    assert client.get('/conversations/' + cid, headers=headers('b@example.com')).status_code == 404
    assert client.get('/conversations', headers=headers('b@example.com')).json() == []
    assert send(client, cid, 'Status A1001', 'b@example.com').status_code == 404
    assert client.post('/tickets/stream', json={'message': 'Status A1001', 'conversation_id': cid}, headers=headers('b@example.com')).status_code == 404
    assert client.get('/conversations', headers=headers(role='agent')).status_code == 403
    first = send(client, cid, 'Status A1001', key='conv-request-key').json()
    again = send(client, cid, 'Status A1001', key='conv-request-key').json()
    assert first['ticket_id'] == again['ticket_id']
    assert len(client.get('/conversations/' + cid, headers=headers()).json()['messages']) == 2
    other_cid = new(client)
    assert send(client, other_cid, 'Status A1001', key='conv-request-key').status_code == 409


@pytest.mark.parametrize('decision,outcome', [('approve', 'resolved'), ('reject', 'denied')])
def test_approval_conversation_persistence_no_duplicate(client, decision, outcome):
    cid = new(client, 'b@example.com')
    t = send(client, cid, 'Refund A1002', 'b@example.com').json()
    assert t['status'] == 'pending_approval'
    assert tools.get_order('A1002')['refunded'] == 0
    path = '/tickets/' + t['ticket_id'] + '/approval'
    assert client.post(path, json={'decision': decision}, headers=headers(role='agent')).json()['status'] == outcome
    assert client.post(path, json={'decision': decision}, headers=headers(role='agent')).status_code == 409
    first = client.get('/conversations/' + cid, headers=headers('b@example.com')).json()
    again = client.get('/conversations/' + cid, headers=headers('b@example.com')).json()
    assert first == again
    assert first['messages'][-1]['status'] == outcome
    assert len(first['messages']) == 3


def test_guided_orders_owned_and_current(client):
    tools.issue_refund('A1001', ticket_id='fixture', customer_email='a@example.com')
    orders = client.get('/customer/orders', headers=headers()).json()
    assert len(orders) == 1 and orders[0]['order_id'] == 'A1001'
    assert orders[0]['refunded'] == '1499.00'
    assert 'A1002' not in json.dumps(orders)


def test_analytics_complete_states_and_needs_info_not_resolved(client):
    cid = new(client)
    send(client, cid, 'I want a refund.')
    assert database.list_tickets()[0]['resolved_at'] is None
    send(client, cid, 'Where is order A1001?')
    send(client, cid, 'Refund only 9000 for order A1001')
    metrics = client.get('/analytics', headers=headers(role='agent')).json()
    assert metrics['total_tickets'] == 3
    assert metrics['state_counts']['needs_info'] == 1
    assert metrics['state_counts']['denied'] == 1
    assert metrics['state_counts']['resolved'] == 1
    assert abs(sum(metrics['state_percentages'].values()) - 100) < .02
    assert metrics['auto_resolution_rate'] == 33.3


@pytest.mark.parametrize('message,email,phrase', [
    ('Refund A1004', 'd@example.com', '30-day'),
    ('Change address A1005 to test', 'e@example.com', 'processing'),
    ('Refund A1005', 'e@example.com', 'delivered'),
])
def test_policy_block_has_specific_safe_explanation(client, message, email, phrase):
    result = send(client, new(client, email), message, email).json()
    assert result['status'] == 'denied' and phrase in result['reply']
    assert 'follow up' not in result['reply']


def test_complete_mocked_eval_is_disposable():
    import importlib.util
    from pathlib import Path
    url = database.current_database_url()
    spec = importlib.util.spec_from_file_location('session02_eval', Path('evals/run_evals.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.run(FakeLLM(), FakeLLM()) == (19, 19)
    assert database.current_database_url() == url


def test_pending_conversation_survives_database_and_checkpointer_reopen():
    with database.checkpointer_context() as saver:
        with TestClient(create_app(build_graph(FakeLLM(), FakeLLM(), saver))) as first:
            cid = new(first)
            ticket = send(first, cid, 'I want a refund.').json()
    url = database.current_database_url()
    database.configure_database(url)
    with database.checkpointer_context() as saver:
        with TestClient(create_app(build_graph(FakeLLM(), FakeLLM(), saver))) as second:
            assert len(second.get('/conversations/' + cid, headers=headers()).json()['messages']) == 2
            resumed = send(second, cid, 'A1001').json()
            assert resumed['ticket_id'] == ticket['ticket_id']
            assert resumed['status'] == 'resolved'


def test_failed_clarification_retry_uses_new_input_not_old_terminal_checkpoint(client, checkpointer):
    cid = new(client)
    first = send(client, cid, 'I want a refund.').json()
    real = build_graph(FakeLLM(), FakeLLM(), checkpointer)

    class FailOnce:
        calls = 0

        def invoke(self, *args):
            self.calls += 1
            if self.calls == 1:
                raise TimeoutError('controlled continuation failure')
            return real.invoke(*args)

        def get_state(self, *args):
            return real.get_state(*args)

    retry_client = TestClient(create_app(FailOnce()))
    assert send(retry_client, cid, 'A1001', key='clarify-retry-key').status_code == 503
    result = send(retry_client, cid, 'A1001', key='clarify-retry-key').json()
    assert result['ticket_id'] == first['ticket_id']
    assert result['status'] == 'resolved' and tools.get_order('A1001')['refunded'] == 1499


def test_sqlite_migration_preserves_populated_legacy_history(tmp_path):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text
    from pathlib import Path
    previous = database.current_database_url()
    engine = database.configure_database(f'sqlite:///{tmp_path / "legacy.sqlite"}')
    config = Config('alembic.ini')
    config.set_main_option('script_location', str(Path('alembic').resolve()))
    try:
        with engine.connect() as connection:
            config.attributes['connection'] = connection
            command.upgrade(config, '0003_submissions')
        with engine.begin() as connection:
            connection.execute(text("INSERT INTO tickets (ticket_id,message,email,status,created_at,values_json,steps_json) VALUES ('legacy','saved history','a@example.com','resolved',1,'{}','[]')"))
            connection.execute(text("INSERT INTO audit_events (ticket_id,position,event) VALUES ('legacy',0,'saved event')"))
            connection.execute(text("INSERT INTO submissions (customer_email,request_key,payload_hash,ticket_id) VALUES ('a@example.com','legacy-key','hash','legacy')"))
        database.run_migrations()
        with engine.connect() as connection:
            assert connection.execute(text('SELECT message FROM tickets')).scalar() == 'saved history'
            assert connection.execute(text('SELECT event FROM audit_events')).scalar() == 'saved event'
            assert connection.execute(text('SELECT request_key FROM submissions')).scalar() == 'legacy-key'
    finally:
        engine.dispose()
        database.configure_database(previous)


def test_pending_intent_does_not_depend_on_a_new_classification(client, checkpointer):
    cid = new(client)
    send(client, cid, 'I want a refund.')

    class NoReclassification(FakeLLM):
        def with_structured_output(self, schema):
            class Reject:
                def invoke(self, messages):
                    raise AssertionError('Pending intent must not be reclassified')
            return Reject()

    resumed = TestClient(create_app(build_graph(NoReclassification(), FakeLLM(), checkpointer)))
    result = send(resumed, cid, 'A1001').json()
    assert result['status'] == 'resolved'
    assert 'refund' in result['reply'].lower()
