"""Explicit offline owner maintenance; never uses DATABASE_URL implicitly."""
import argparse
import os
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from .models import Order, TicketRecord
from .seed import DEMO_ORDERS


def restore(session):
    active = session.scalar(select(TicketRecord.ticket_id).where(
        TicketRecord.status.in_(['processing', 'pending_approval', 'needs_info', 'failed'])).limit(1))
    if active:
        raise ValueError('Unfinished workflows exist; use a fresh demo database instead.')
    for fixture in DEMO_ORDERS:
        order = session.get(Order, fixture['order_id'])
        if not order or order.customer_email != fixture['customer_email']:
            raise ValueError('Database does not contain the expected synthetic fixtures')
        for key, value in fixture.items():
            setattr(order, key, value)
    # Keep historical tickets, checkpoints and refund ledgers: old requests cannot re-execute.


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--expected-host', required=True)
    p.add_argument('--expected-database', required=True)
    p.add_argument('--apply', action='store_true')
    p.add_argument('--ack-app-stopped', action='store_true')
    p.add_argument('--confirm')
    args = p.parse_args()
    raw = os.getenv('OWNER_DEMO_DATABASE_URL', '')
    if not raw:
        p.error('Set OWNER_DEMO_DATABASE_URL explicitly; DATABASE_URL is never used')
    url = make_url(raw.replace('postgres://', 'postgresql+psycopg://', 1).replace('postgresql://', 'postgresql+psycopg://', 1))
    if url.get_backend_name() != 'postgresql' or url.host != args.expected_host or url.database != args.expected_database:
        p.error('Explicit target does not match expected PostgreSQL host/database')
    if not args.apply:
        print('Dry run: no connection or writes. Confirm the target and stop the application before applying.')
        return
    if not args.ack_app_stopped or args.confirm != 'RESTORE-SYNTHETIC-' + args.expected_database:
        p.error('Owner confirmation and acknowledgement that the application is stopped are required')
    with create_engine(url).begin() as connection:
        connection.execute(text("SET LOCAL lock_timeout = '5s'"))
        connection.execute(text('LOCK TABLE tickets, orders, refund_records, conversations, submissions IN ACCESS EXCLUSIVE MODE'))
        with Session(bind=connection) as session:
            restore(session)
            session.flush()
    print('Restored five synthetic fixtures; schema, history and idempotency ledgers preserved.')


if __name__ == '__main__':
    main()
