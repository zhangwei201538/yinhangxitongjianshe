"""Real two-OS-process contention test for the domain-event claim.

Two independent Python interpreters open the same temporary SQLite file in WAL
mode.  Each warms its own connection, signals readiness, waits for the parent's
single go-file, then calls ``claim_next_event`` at the same wall-clock moment.
Only one process may receive the event.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

import backend.domain_events.models  # noqa: F401 - register metadata
from backend.core.database import Base
from backend.domain_events.models import (
    DomainEventConsumerOffset,
    DomainEventDeadLetter,
    DomainEventDelivery,
    DomainEventOutbox,
)
from backend.domain_events.service import enqueue_domain_event

NOW = datetime(2026, 12, 26, 0, 0, 0)
ROOT = Path(__file__).resolve().parents[1]

_WORKER_SCRIPT = r"""
import json
import os
import sys
import time
from datetime import datetime

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

from backend.domain_events.service import claim_next_event

url = os.environ["DE_TEST_DB_URL"]
worker = os.environ["DE_WORKER_ID"]
ready_file = os.environ["DE_READY_FILE"]
go_file = os.environ["DE_GO_FILE"]
claim_at = datetime.fromisoformat(os.environ["DE_NOW"])

engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 15.0}, pool_pre_ping=True)

@event.listens_for(engine, "connect")
def _pragmas(dbapi_connection, _record):
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=15000")
        cursor.execute("PRAGMA temp_store=MEMORY")
    finally:
        cursor.close()

# Import resolution and a real connection are both complete before the barrier.
with engine.connect() as connection:
    connection.execute(text("SELECT 1"))
Session = sessionmaker(bind=engine, autocommit=False, autoflush=False)
session = Session()
with open(ready_file, "w", encoding="utf-8") as handle:
    handle.write(str(os.getpid()))
deadline = time.monotonic() + 30.0
while not os.path.exists(go_file):
    if time.monotonic() > deadline:
        print(json.dumps({"worker": worker, "pid": os.getpid(), "claimed": None, "error": "go-file timeout"}))
        sys.exit(3)
    time.sleep(0.0005)

try:
    claimed = claim_next_event(session, worker, now=claim_at, lease_seconds=60.0)
    if claimed is None:
        result = {"worker": worker, "pid": os.getpid(), "claimed": False}
    else:
        result = {
            "worker": worker,
            "pid": os.getpid(),
            "claimed": True,
            "outbox_id": claimed.id,
            "event_id": claimed.event_id,
            "status": claimed.status,
            "attempts": claimed.attempts,
            "lease_owner": claimed.lease_owner,
            "lease_token": claimed.lease_token,
            "lease_expires_at": claimed.lease_expires_at.isoformat(),
            "claim_reason": claimed.claim_reason,
        }
except Exception as exc:  # reported as structured failure, never swallowed
    print(json.dumps({"worker": worker, "pid": os.getpid(), "claimed": None, "error": f"{type(exc).__name__}: {exc}"}))
    session.close()
    engine.dispose()
    sys.exit(2)
else:
    print(json.dumps(result))
finally:
    try:
        session.close()
    finally:
        engine.dispose()
"""


def _rank(tmp_path: Path) -> str:
    url = f"sqlite:///{(tmp_path / 'mp_domain_events.db').as_posix()}"
    engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 15.0}, pool_pre_ping=True)

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=15000")
            cursor.execute("PRAGMA temp_store=MEMORY")
        finally:
            cursor.close()

    tables = [
        DomainEventOutbox.__table__,
        DomainEventConsumerOffset.__table__,
        DomainEventDelivery.__table__,
        DomainEventDeadLetter.__table__,
    ]
    Base.metadata.create_all(bind=engine, tables=tables)
    session_local = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    setup = session_local()
    try:
        created = enqueue_domain_event(
            setup,
            "mp.race",
            {"winner": "only-one"},
            aggregate_type="race",
            aggregate_id="1",
            idempotency_key="mp-race-key",
            correlation_id="corr-mp-race",
            created_at=NOW,
        )
        setup.commit()
        seeded = {"outbox_id": created.id, "event_id": created.event_id}
    finally:
        setup.close()
    return url, engine, session_local, seeded


def test_two_real_os_processes_racing_for_one_event_only_one_claims(tmp_path):
    url, engine, session_local, seeded = _rank(tmp_path)
    go_file = tmp_path / "go.flag"
    children: list[tuple[subprocess.Popen[str], str, Path]] = []
    try:
        workers = ["mp-worker-a", "mp-worker-b"]
        for index, worker in enumerate(workers):
            ready_file = tmp_path / f"ready-{index}.flag"
            env = os.environ.copy()
            env.update(
                {
                    "DE_TEST_DB_URL": url,
                    "DE_WORKER_ID": worker,
                    "DE_READY_FILE": str(ready_file),
                    "DE_GO_FILE": str(go_file),
                    "DE_NOW": NOW.isoformat(),
                    # The child imports backend.core.config/database; point them
                    # at the same throw-away file, never at the real data DB.
                    "OPS_DATABASE_URL": url,
                    "OPS_ENV": "test",
                    "PYTHONPATH": str(ROOT) + os.pathsep + env.get("PYTHONPATH", ""),
                }
            )
            process = subprocess.Popen(
                [sys.executable, "-c", _WORKER_SCRIPT],
                cwd=str(ROOT),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            children.append((process, worker, ready_file))

        # Wait until both interpreters have imported the service, opened their
        # own connection and reached the barrier.  Fail fast on child errors.
        deadline = time.monotonic() + 45.0
        while not all(ready_file.exists() for _process, _worker, ready_file in children):
            for process, worker, _ready_file in children:
                if process.poll() is not None:
                    out, err = process.communicate(timeout=5)
                    raise AssertionError(
                        f"{worker} exited before ready rc={process.returncode}: stdout={out!r} stderr={err!r}"
                    )
            if time.monotonic() > deadline:
                raise AssertionError("worker processes did not reach the readiness barrier")
            time.sleep(0.005)

        # Release both simultaneously.
        go_file.write_text("go", encoding="utf-8")
        results: list[dict] = []
        for process, worker, _ready_file in children:
            out, err = process.communicate(timeout=45)
            assert process.returncode == 0, f"{worker} rc={process.returncode} stdout={out!r} stderr={err!r}"
            json_lines = [line for line in out.splitlines() if line.strip().startswith("{")]
            assert json_lines, f"{worker} produced no JSON result: stdout={out!r} stderr={err!r}"
            result = json.loads(json_lines[-1])
            assert result["worker"] == worker
            assert "error" not in result, f"{worker} failed: {result.get('error')} stderr={err!r}"
            results.append(result)
    finally:
        for process, _worker, _ready_file in children:
            if process.poll() is None:
                process.kill()
                process.communicate(timeout=10)

    try:
        assert sorted(result["worker"] for result in results) == sorted(["mp-worker-a", "mp-worker-b"])
        pids = {result["pid"] for result in results}
        assert len(pids) == 2 and os.getpid() not in pids
        winners = [result for result in results if result["claimed"] is True]
        losers = [result for result in results if result["claimed"] is False]
        assert len(winners) == 1, results
        assert len(losers) == 1, results
        winner = winners[0]
        assert winner["outbox_id"] == seeded["outbox_id"]
        assert winner["event_id"] == seeded["event_id"]
        assert winner["status"] == "processing"
        assert winner["attempts"] == 1
        assert winner["lease_owner"] == winner["worker"]
        assert winner["claim_reason"] == "new"
        assert winner["lease_token"] and len(winner["lease_token"]) == 32
        assert winner["lease_expires_at"] == (NOW + timedelta(seconds=60)).isoformat()

        # Parent connection re-reads the committed result: exactly one claim
        # increment, one owner, no retry/dead-letter noise and no deliveries yet.
        check = session_local()
        try:
            rows = check.execute(select(DomainEventOutbox).execution_options(populate_existing=True)).scalars().all()
            assert len(rows) == 1
            row = rows[0]
            assert row.status == "processing"
            assert row.attempts == 1
            assert row.lease_owner == winner["worker"]
            assert row.lease_token == winner["lease_token"]
            assert row.lease_expires_at == NOW + timedelta(seconds=60)
            assert row.claim_reason == "new"
            assert row.processed_at is None
            assert check.execute(select(func.count()).select_from(DomainEventDelivery)).scalar_one() == 0
            assert check.execute(select(func.count()).select_from(DomainEventDeadLetter)).scalar_one() == 0
            assert check.execute(select(func.count()).select_from(DomainEventConsumerOffset)).scalar_one() == 0
        finally:
            check.close()
        # The winning lease is respected: even the parent cannot claim it while active.
        parent_check = session_local()
        try:
            from backend.domain_events.service import claim_next_event

            assert claim_next_event(parent_check, "parent-worker", now=NOW + timedelta(seconds=1)) is None
        finally:
            parent_check.close()
    finally:
        engine.dispose()
