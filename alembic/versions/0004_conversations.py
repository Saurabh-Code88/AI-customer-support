"""Owned conversations and ordered messages; historical tickets are unchanged."""
from alembic import op
import sqlalchemy as sa

revision = '0004_conversations'
down_revision = '0003_submissions'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('conversations',
        sa.Column('conversation_id', sa.String(64), primary_key=True),
        sa.Column('customer_email', sa.String(200), nullable=False),
        sa.Column('title', sa.String(80), nullable=False),
        sa.Column('last_order_id', sa.String(32)), sa.Column('pending_ticket_id', sa.String(64)),
        sa.Column('busy_ticket_id', sa.String(64)), sa.Column('next_position', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.Float(), nullable=False), sa.Column('updated_at', sa.Float(), nullable=False))
    op.create_index('ix_conversations_customer_email', 'conversations', ['customer_email'])
    # Native nullable ADD COLUMN preserves populated SQLite tables and their
    # dependent audit/refund history without a destructive batch table rebuild.
    op.add_column('tickets', sa.Column('conversation_id', sa.String(64), nullable=True))
    if op.get_bind().dialect.name != 'sqlite':
        op.create_foreign_key('fk_tickets_conversation', 'tickets', 'conversations', ['conversation_id'], ['conversation_id'])
    op.create_index('ix_tickets_conversation_id', 'tickets', ['conversation_id'])
    constraints = sa.inspect(op.get_bind()).get_unique_constraints('submissions')
    with op.batch_alter_table('submissions', naming_convention={'uq': 'uq_%(table_name)s_%(column_0_name)s'}) as batch:
        for constraint in constraints:
            if constraint['column_names'] == ['ticket_id']:
                batch.drop_constraint(constraint['name'] or 'uq_submissions_ticket_id', type_='unique')
    op.create_table('conversation_messages',
        sa.Column('message_id', sa.String(64), primary_key=True),
        sa.Column('conversation_id', sa.String(64), sa.ForeignKey('conversations.conversation_id'), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False), sa.Column('event_key', sa.String(180), nullable=False),
        sa.Column('role', sa.String(16), nullable=False), sa.Column('content', sa.Text(), nullable=False),
        sa.Column('ticket_id', sa.String(64), nullable=False), sa.Column('status', sa.String(32), nullable=False),
        sa.UniqueConstraint('conversation_id', 'event_key'), sa.UniqueConstraint('conversation_id', 'position'))
    op.create_index('ix_conversation_messages_conversation_id', 'conversation_messages', ['conversation_id'])


def downgrade():
    op.drop_table('conversation_messages')
    with op.batch_alter_table('tickets') as batch:
        batch.drop_index('ix_tickets_conversation_id')
        if op.get_bind().dialect.name != 'sqlite':
            batch.drop_constraint('fk_tickets_conversation', type_='foreignkey')
        batch.drop_column('conversation_id')
    op.drop_table('conversations')
    # Multiple clarification keys may now reference one ticket; do not discard them
    # or recreate the old unique constraint during a downgrade.
