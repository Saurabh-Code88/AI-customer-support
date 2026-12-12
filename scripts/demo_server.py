"""Audit-only UI/API server; real app with FakeLLM and a disposable SQLite DB."""

import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
os.environ["AUTH_JWT_SECRET"] = "audit-isolated-only-not-production-signing-key"
os.environ["APP_ENV"] = "development"
os.environ["ENV"] = "development"
os.environ["GOOGLE_API_KEY"] = ""
os.environ["GROQ_API_KEY"] = ""
# Browser workflows use generous isolated limits; production rate limits are tested
# by the unchanged API suites, not disabled or changed in application source.
os.environ["TICKET_RATE_LIMIT_PER_IP"] = "200"
os.environ["TICKET_RATE_LIMIT_PER_SESSION"] = "200"

from fake_llm import FakeLLM  # noqa: E402
from support_agent import database  # noqa: E402
from support_agent.seed import seed_orders  # noqa: E402
from support_agent.api import create_app  # noqa: E402
from support_agent.graph import build_graph  # noqa: E402


if __name__ == "__main__":
    import tempfile
    import uvicorn

    with tempfile.TemporaryDirectory(prefix="northstar-ui-audit-") as tmp:
        database.configure_database(f"sqlite:///{Path(tmp) / 'ui.sqlite'}")
        database.run_migrations()
        seed_orders()
        with database.checkpointer_context() as saver:
            app = create_app(build_graph(FakeLLM(), FakeLLM(), saver))
            uvicorn.run(app, host="127.0.0.1", port=8001, log_level="warning")
