"""Small owned conversation store. Context is bounded, not an LLM memory framework."""
import re
import time
import uuid

from fastapi import HTTPException
from sqlalchemy import select, text

from . import database, tools
from .models import Conversation, ConversationMessage, Submission, TicketRecord


def owned(session, conversation_id, email, lock=False):
    query = select(Conversation).where(Conversation.conversation_id == conversation_id,
                                      Conversation.customer_email == email.lower())
    row = session.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise HTTPException(404, 'Conversation not found')
    return row


def create(email):
    now = time.time()
    with database.get_session_factory().begin() as session:
        row = Conversation(conversation_id='C-' + uuid.uuid4().hex, customer_email=email.lower(),
                           title='New conversation', created_at=now, updated_at=now)
        session.add(row)
    return {'conversation_id': row.conversation_id, 'title': row.title}


def list_owned(email):
    with database.get_session_factory()() as session:
        rows = session.scalars(select(Conversation).where(Conversation.customer_email == email.lower())
                               .order_by(Conversation.updated_at.desc()).limit(50))
        return [{'conversation_id': r.conversation_id, 'title': r.title, 'updated_at': r.updated_at} for r in rows]


def detail(conversation_id, email):
    with database.get_session_factory()() as session:
        row = owned(session, conversation_id, email)
        messages = list(session.scalars(select(ConversationMessage).where(
            ConversationMessage.conversation_id == conversation_id).order_by(ConversationMessage.position.desc()).limit(100)))
        return {'conversation_id': conversation_id, 'title': row.title,
                'messages': [{'message_id': m.message_id, 'role': m.role, 'content': m.content,
                              'ticket_id': m.ticket_id, 'status': m.status, 'position': m.position}
                             for m in reversed(messages)], 'has_older_messages': row.next_position > 101}


def append(session, row, event, role, content, ticket_id, status):
    message = session.scalar(select(ConversationMessage).where(
        ConversationMessage.conversation_id == row.conversation_id, ConversationMessage.event_key == event))
    if message:
        message.content, message.status = content, status
        return
    session.add(ConversationMessage(message_id=uuid.uuid4().hex, conversation_id=row.conversation_id,
        position=row.next_position, event_key=event, role=role, content=content,
        ticket_id=ticket_id, status=status))
    row.next_position += 1


def explicit_intent(message):
    low = message.lower()
    if 'refund' in low:
        return 'refund'
    if 'address' in low:
        return 'address_change'
    if re.search(r'\b(status|track|where|delivered|kahan)\b', low):
        return 'order_status'
    return None


def context(row, session, message):
    pending = session.get(TicketRecord, row.pending_ticket_id) if row.pending_ticket_id else None
    intent = explicit_intent(message)
    ids = re.findall(r'\bA\d{4}\b', message)
    if pending and pending.status == 'needs_info':
        old_intent = pending.values_json.get('intent')
        original = pending.values_json.get('message', pending.message)[:2000]
        if (not intent or intent == old_intent) and (ids or old_intent == 'address_change'):
            if old_intent == 'address_change' and not intent and not ids:
                order_id = pending.values_json.get('order_id')
                return f'Change address for order {order_id} to {message[:500]}', pending.ticket_id
            return (original + ' Order ' + ids[0])[:2400] if ids else original, pending.ticket_id
    if not ids and row.last_order_id and (intent or re.search(r'\b(it|that order|this order)\b', message.lower())):
        # Only the owned, last referenced order, never arbitrary transcript history.
        return f'{message}\nOrder: {row.last_order_id}', None
    return message, None


def reserve(email, request_key, message, conversation_id):
    """Serialize a conversation turn and reserve its submission/message atomically."""
    with database.get_session_factory().begin() as session:
        if session.bind.dialect.name == 'sqlite':
            session.execute(text('BEGIN IMMEDIATE'))
        row = owned(session, conversation_id, email, lock=True)
        prior = session.get(Submission, (email.lower(), request_key))
        fingerprint = database.submission_hash(message, conversation_id)
        if prior:
            if prior.payload_hash != fingerprint:
                raise database.SubmissionConflict('Idempotency key payload conflict')
            return prior.ticket_id, False
        busy = session.get(TicketRecord, row.busy_ticket_id) if row.busy_ticket_id else None
        if busy and busy.status == 'processing':
            raise HTTPException(409, 'This conversation is processing a request. Retry shortly.')
        effective, resume_id = context(row, session, message)
        ticket_id = resume_id or 'T-' + uuid.uuid4().hex
        if resume_id:
            ticket = session.get(TicketRecord, ticket_id)
            ticket.status, ticket.resolved_at = 'processing', None
            ticket.values_json = {**ticket.values_json, 'input_message': effective,
                                  'intent_hint': ticket.values_json.get('intent')}
        else:
            session.add(TicketRecord(ticket_id=ticket_id, conversation_id=conversation_id,
                message=message, email=email, status='processing', created_at=time.time(),
                values_json={'input_message': effective}, steps_json=[]))
            session.flush()
        session.add(Submission(customer_email=email.lower(), request_key=request_key,
                               payload_hash=fingerprint, ticket_id=ticket_id))
        append(session, row, 'user:' + request_key, 'user', message, ticket_id, 'submitted')
        row.busy_ticket_id, row.updated_at = ticket_id, time.time()
        if row.title == 'New conversation':
            row.title = message[:70]
    return ticket_id, True


def record_reply(ticket_id, packet, approval=False):
    with database.get_session_factory().begin() as session:
        if session.bind.dialect.name == 'sqlite':
            session.execute(text('BEGIN IMMEDIATE'))
        ticket = session.get(TicketRecord, ticket_id)
        if not ticket or not ticket.conversation_id:
            return
        row = owned(session, ticket.conversation_id, ticket.email, lock=True)
        user = session.scalar(select(ConversationMessage).where(
            ConversationMessage.conversation_id == row.conversation_id,
            ConversationMessage.ticket_id == ticket_id, ConversationMessage.role == 'user')
            .order_by(ConversationMessage.position.desc()).limit(1))
        event = 'approval:' + ticket_id if approval else 'reply:' + user.message_id
        append(session, row, event, 'assistant', packet.get('reply') or
               'This eligible refund needs a support agent approval. Open the agent workspace to review it.',
               ticket_id, packet['status'])
        row.pending_ticket_id = ticket_id if packet['status'] == 'needs_info' else None
        if packet.get('order') and tools.get_customer_order(packet['order']['order_id'], ticket.email):
            row.last_order_id = packet['order']['order_id']
        row.busy_ticket_id, row.updated_at = None, time.time()
