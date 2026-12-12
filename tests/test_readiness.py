from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier

import pytest
from langgraph.types import Command

from fake_llm import FakeLLM
from support_agent import policy, tools
from support_agent.database import get_session_factory
from support_agent.graph import build_graph
from support_agent.models import Order


@pytest.mark.parametrize('amount', [0, -1, 'bad', 'NaN', 'Infinity', '0.001'])
def test_invalid_refund_is_rejected_without_mutation(amount):
    decision = {'tool_name': 'issue_refund', 'amount': amount}
    assert not policy.check(decision, tools.get_order('A1001'), 'a@example.com')['allowed']
    with pytest.raises((tools.ToolError, ValueError)):
        tools.issue_refund('A1001', amount, 'invalid', customer_email='a@example.com')
    assert tools.get_order('A1001')['refunded'] == 0


@pytest.mark.parametrize('name,kwargs', [
    ('order_status', {}), ('issue_refund', {'amount': 10, 'ticket_id': 'owner'}),
    ('update_address', {'new_address': 'Other address'}),
])
def test_tools_enforce_ownership(name, kwargs):
    for email in (None, 'intruder@example.com'):
        with pytest.raises(tools.ToolError, match='ownership'):
            tools.run_tool(name, order_id='A1001', customer_email=email, **kwargs)


def test_policy_rejects_order_substitution():
    assert not policy.check({'tool_name': 'order_status', 'order_id': 'A1002'},
                            tools.get_order('A1001'), 'a@example.com')['allowed']


@pytest.mark.parametrize('change', ['balance', 'status', 'window', 'total'])
def test_stale_approval_revalidates_current_state(checkpointer, change):
    graph = build_graph(FakeLLM(), FakeLLM(), checkpointer)
    cfg = {'configurable': {'thread_id': 'stale'}}
    result = graph.invoke({'ticket_id': 'stale', 'message': 'Refund A1002',
                           'customer_email': 'b@example.com'}, cfg)
    assert '__interrupt__' in result
    with get_session_factory().begin() as session:
        order = session.get(Order, 'A1002')
        if change == 'balance':
            order.refunded = Decimal('100')
        elif change == 'status':
            order.status = 'processing'
        elif change == 'window':
            order.days_since_delivery = 31
        else:
            order.total = Decimal('6000')
    result = graph.invoke(Command(resume='approve'), cfg)
    if change == 'total':
        # Approval is bound to 5999, never silently enlarged to the new total.
        assert tools.get_order('A1002')['refunded'] == 5999
    else:
        assert result['resolution'] == 'escalated'
        assert tools.get_order('A1002')['refunded'] == (100 if change == 'balance' else 0)


@pytest.mark.parametrize('same_key', [False, True])
def test_concurrent_refunds_cannot_overdraw(same_key):
    barrier = Barrier(2)

    def refund(index):
        barrier.wait()
        try:
            return tools.issue_refund('A1001', '1000.00', 'same' if same_key else str(index),
                                      customer_email='a@example.com')
        except tools.ToolError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(refund, range(2)))
    assert tools.get_order('A1001')['refunded'] == 1000
    assert sum(result is not None for result in results) == (2 if same_key else 1)


def test_tool_cannot_bypass_required_approval():
    with pytest.raises(tools.ToolError, match='requires approval'):
        tools.issue_refund('A1002', ticket_id='approval', customer_email='b@example.com')


def test_decimal_partial_refunds():
    for index in range(3):
        tools.issue_refund('A1001', '0.10', str(index), customer_email='a@example.com')
    with get_session_factory()() as session:
        assert session.get(Order, 'A1001').refunded == Decimal('0.30')


def test_public_role_selection_disabled_by_default_in_production(monkeypatch):
    from fastapi.testclient import TestClient
    from support_agent import api
    monkeypatch.setattr(api, 'APP_ENV', 'production')
    monkeypatch.delenv('PUBLIC_DEMO_AUTH', raising=False)
    client = TestClient(api.create_app())
    assert client.get('/auth/customers').status_code == 403
    assert client.post('/auth/session', json={'role': 'agent'}).status_code == 403


def test_session_minting_is_rate_limited(monkeypatch):
    from fastapi.testclient import TestClient
    from support_agent.api import create_app
    from support_agent import database
    consume = database.consume_quota
    monkeypatch.setattr(database, 'consume_quota', lambda *args, **kwargs: consume(*args, **kwargs, now=1800000000))
    client = TestClient(create_app())
    for _ in range(10):
        assert client.post('/auth/session', json={'role': 'agent'}).status_code == 200
    assert client.post('/auth/session', json={'role': 'agent'}).status_code == 429


def test_reset_disabled_in_production(monkeypatch):
    from fastapi.testclient import TestClient
    from support_agent import api
    from support_agent.auth import issue_token
    monkeypatch.setattr(api, 'APP_ENV', 'production')
    token, _ = issue_token('agent')
    client = TestClient(api.create_app())
    assert client.post('/demo/reset', headers={'Authorization': f'Bearer {token}'}).status_code == 403
