"""Offline ticket evaluation; always uses disposable storage, never real model credits."""
import argparse
import json
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from support_agent import tools  # noqa: E402
from support_agent.database import configure_database, current_database_url, get_engine  # noqa: E402
from support_agent.database import checkpointer_context, run_migrations  # noqa: E402
from support_agent.graph import build_graph  # noqa: E402
from support_agent.main import run_ticket  # noqa: E402
from support_agent.seed import seed_orders  # noqa: E402


def _run(fast, main, sleep=0.0):
    tickets = json.loads((ROOT / "evals" / "tickets.json").read_text())
    run_migrations()
    seed_orders()
    passed = 0
    with checkpointer_context() as checkpointer:
        graph = build_graph(fast, main, checkpointer)
        for t in tickets:
            tools.reset()
            for oid, amt in t.get("preset_refunded", {}).items():
                tools.issue_refund(
                    order_id=oid,
                    customer_email=tools.get_order(oid)["customer_email"],
                    approved=True,
                    amount=amt,
                    ticket_id=f"eval-setup-{t['id']}-{oid}",
                )
            ticket_id = f"eval-{uuid.uuid4().hex[:8]}-{t['id']}"
            out = run_ticket(
                graph,
                t["message"],
                t["email"],
                ticket_id=ticket_id,
                approver=lambda p: "approve",
            )
            ok = out["resolution"] == t["expect_resolution"] and (out["_approvals"] > 0) == t["expect_approval"]
            if "expect_refund_amount" in t:
                ok = ok and out.get("tool_result", {}).get("refunded") == t["expect_refund_amount"]
            passed += ok
            print(f"{'PASS' if ok else 'FAIL'} {t['id']}: got={out['resolution']} approvals={out['_approvals']} "
                  f"expected={t['expect_resolution']}/{t['expect_approval']}")
            time.sleep(sleep)
    print(f"\n{passed}/{len(tickets)} passed")
    return passed, len(tickets)


def run(fast, main, sleep=0.0):
    """Always allocate disposable SQLite storage; never reset caller/live data."""
    import tempfile
    previous = current_database_url()
    with tempfile.TemporaryDirectory(prefix='northstar-evals-') as directory:
        configure_database(f'sqlite:///{Path(directory) / "eval.sqlite"}')
        try:
            return _run(fast, main, sleep)
        finally:
            get_engine().dispose()
            configure_database(previous)


if __name__ == '__main__':
    sys.path.insert(0, str(ROOT / 'tests'))
    from fake_llm import FakeLLM
    ap = argparse.ArgumentParser(description='Offline evaluation using FakeLLM and disposable SQLite only.')
    ap.add_argument('--fake', action='store_true', help='Explicit offline mode (also the default).')
    ap.add_argument('--sleep', type=float, default=0)
    args = ap.parse_args()
    passed, total = run(FakeLLM(), FakeLLM(), args.sleep)
    raise SystemExit(0 if passed == total else 1)
