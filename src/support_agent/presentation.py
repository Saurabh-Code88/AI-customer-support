"""Allowlisted customer DTOs, including safe reads of legacy contaminated tickets."""
import re

from .tools import get_customer_order

UNAVAILABLE = "We couldn't find an order available to this customer. Check the order ID or contact support."
FAILED = "We couldn't finish this request. Retry the same submission; any refund already recorded will not be repeated."
INTENTS = {'order_status', 'refund', 'address_change', 'other'}
NODES = {'classify', 'retrieve_context', 'decide', 'policy_check', 'human_approval',
         'execute_tool', 'respond', 'escalate', 'log'}


def customer_ticket(ticket_id, values, email, *, status=None, pending=None, info=None):
    info = info or {}
    proposed = values.get('decision') or {}
    stored_order = values.get('order') or {}
    order_id = stored_order.get('order_id') or proposed.get('order_id') or values.get('order_id')
    order = get_customer_order(order_id, email) if order_id else None
    contaminated = bool(stored_order and stored_order.get('customer_email', '').lower() != email.lower())
    unavailable = contaminated or bool(order_id and order is None)
    if unavailable:
        order = None
    # Never echo historical raw audit/reason/reply blobs for an unavailable order.
    audit = []
    for event in values.get('audit', []):
        if not isinstance(event, str):
            continue
        if event.startswith('classify:'):
            match = re.search(r'intent=(\w+)', event)
            intent = match.group(1) if match and match.group(1) in INTENTS else 'other'
            audit.append(f'classify: intent={intent} order_id={order["order_id"] if order else None}')
        elif event.startswith('retrieve:'):
            audit.append(f'retrieve: order_found={order is not None}')
        elif event.startswith('log:'):
            audit.append('log: audit record written')
        elif event in {'respond: customer reply prepared', 'respond: clarification prepared'}:
            audit.append(event)
        elif event.split(':', 1)[0] in {'decide', 'policy', 'approval', 'tool', 'respond', 'escalate'}:
            audit.append(event.split(':', 1)[0] + ': workflow step recorded')
    decision = {key: proposed.get(key) for key in ('action', 'tool_name')}
    if order:
        decision.update({key: proposed.get(key) for key in ('order_id', 'amount', 'new_address')})
    policy = values.get('policy_result') or {}
    policy_dto = {key: policy.get(key) for key in ('allowed', 'needs_approval')}
    if order and policy:
        # Policy is deterministic, but legacy arbitrary reasons are not a customer DTO.
        policy_dto['reason'] = policy.get('reason') if policy.get('reason', '').startswith(('Within policy', 'Refund', 'Outside the', 'Address can only', 'No refundable', 'Current refund')) else 'Policy check completed'
    approval = None
    if pending and order:
        approval = {'ticket_id': ticket_id, 'proposed_action': decision,
                    'reason': 'Support approval required', 'question': 'Awaiting support review'}
    result = {
        'ticket_id': ticket_id,
        'status': status or ('pending_approval' if approval else values.get('resolution')),
        'reply': UNAVAILABLE if unavailable else (FAILED if status == 'failed' else values.get('reply')),
        'approval': approval, 'audit': audit,
        'decision': decision if not unavailable else {'action': 'escalate', 'tool_name': None},
        'policy_result': policy_dto if policy and not unavailable else None,
        'order': {key: order[key] for key in ('order_id', 'status', 'days_since_delivery', 'total', 'refunded', 'address')} if order else None,
    }
    if result['reply'] == "I've passed your request to a human support agent who will follow up shortly.":
        result['reply'] = 'This saved request was flagged for review. This portfolio demo does not provide a human case-management or follow-up service.'
    if info:
        result.update({key: info.get(key) for key in ('message', 'email', 'created_at', 'resolved_at')})
        result['steps'] = [{'name': step['name'], 'label': step['name'].replace('_', ' ').title(),
                            'status': 'complete', 'at': step.get('at') if isinstance(step.get('at'), (int, float)) else None}
                           for step in info.get('steps', []) if step.get('name') in NODES]
    return result
