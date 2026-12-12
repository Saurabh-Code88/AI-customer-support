import pytest
import os
import uuid
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

os.environ.setdefault("AUTH_JWT_SECRET", "test-secret-for-support-agent-session-tokens")

from support_agent.database import checkpointer_context, configure_database, run_migrations
from support_agent.seed import seed_orders


@pytest.fixture(autouse=True)
def isolated_database(tmp_path):
    test_url = os.getenv('TEST_DATABASE_URL')
    admin = None
    if test_url:
        url = make_url(test_url)
        if not (url.database or '').endswith('_test'):
            raise ValueError('TEST_DATABASE_URL must use a disposable database ending in _test')
        admin = create_engine(url)
        schema = 'test_' + uuid.uuid4().hex
        with admin.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA {schema}'))
        test_url = url.update_query_dict({'options': f'-csearch_path={schema}'}).render_as_string(hide_password=False)
    engine = configure_database(test_url or f"sqlite:///{tmp_path / 'test-database.sqlite'}")
    run_migrations()
    seed_orders(reset=True)
    yield
    engine.dispose()
    if admin is not None:
        with admin.begin() as conn:
            conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))
        admin.dispose()


@pytest.fixture
def checkpointer(isolated_database):
    with checkpointer_context() as saver:
        yield saver
