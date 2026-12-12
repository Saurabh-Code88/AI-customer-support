import pytest
from fastapi.testclient import TestClient
from support_agent import api, tools
from support_agent.auth import production_mode
from support_agent.graph import build_graph
from support_agent.database import get_session_factory
from support_agent.owner_restore import restore
from fake_llm import FakeLLM


@pytest.fixture
def client(checkpointer):
    return TestClient(api.create_app(build_graph(FakeLLM(), FakeLLM(), checkpointer)))


def test_production_signal_cannot_be_overridden(monkeypatch):
    monkeypatch.setenv('APP_ENV', 'production')
    monkeypatch.setenv('ENV', 'development')
    assert production_mode()
    monkeypatch.setenv('APP_ENV', 'development')
    monkeypatch.setenv('RENDER', 'true')
    assert production_mode()


def test_separate_reviewer_agent_codes(client, monkeypatch):
    monkeypatch.setattr(api, 'APP_ENV', 'production')
    monkeypatch.setenv('PUBLIC_DEMO_AUTH', 'true')
    monkeypatch.setenv('REVIEWER_ACCESS_CODE', 'test-reviewer-access-code')
    monkeypatch.setenv('AGENT_ACCESS_CODE', 'test-separate-agent-code')
    body = {'role': 'customer', 'customer_email': 'a@example.com'}
    assert client.post('/auth/session', json=body).status_code == 403
    assert client.post('/auth/session', json={**body, 'access_code': 'test-reviewer-access-code'}).status_code == 200
    assert client.post('/auth/session', json={'role': 'agent', 'access_code': 'test-reviewer-access-code'}).status_code == 403
    assert client.post('/auth/session', json={'role': 'agent', 'access_code': 'test-separate-agent-code'}).status_code == 200
    monkeypatch.setenv('AGENT_ACCESS_CODE', 'test-reviewer-access-code')
    assert client.post('/auth/session', json={'role': 'agent', 'access_code': 'test-reviewer-access-code'}).status_code == 403


def test_restore_preserves_ledger_and_schema():
    tools.issue_refund('A1001', 100, 'historical', customer_email='a@example.com')
    with get_session_factory().begin() as session:
        restore(session)
    assert tools.get_order('A1001')['refunded'] == 0
    result = tools.issue_refund('A1001', 100, 'historical', customer_email='a@example.com')
    assert result['refunded'] == 100
    assert tools.get_order('A1001')['refunded'] == 0


def test_restore_refuses_unfinished_work():
    from support_agent.models import TicketRecord
    with get_session_factory().begin() as session:
        session.add(TicketRecord(ticket_id='unfinished', message='test', email='a@example.com', status='pending_approval', created_at=1))
    with get_session_factory().begin() as session, pytest.raises(ValueError, match='Unfinished'):
        restore(session)

def test_legacy_production_token_rejected(client, monkeypatch):
    import jwt
    import os
    import time
    monkeypatch.setenv('APP_ENV', 'production')
    token = jwt.encode({'iss': 'support-agent-sandbox', 'sub': 'support-agent', 'role': 'agent', 'iat': int(time.time()), 'exp': int(time.time()) + 600}, os.environ['AUTH_JWT_SECRET'], algorithm='HS256')
    assert client.get('/tickets', headers={'Authorization': 'Bearer ' + token}).status_code == 401

def test_restore_external_transaction_commits():
    from sqlalchemy.orm import Session
    from support_agent.database import get_engine
    tools.issue_refund('A1001', 100, 'historical-external', customer_email='a@example.com')
    with get_engine().begin() as connection:
        with Session(bind=connection) as session:
            restore(session)
            session.flush()
    assert tools.get_order('A1001')['refunded'] == 0
