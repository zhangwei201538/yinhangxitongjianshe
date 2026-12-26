"""Round-7 QA evidence binding and reservation concurrency regressions."""
from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.core.database import Base
from backend.core.time_utils import utc_now
from backend.models.bank_platform import Application
from backend.qa_gate.gate import (
    QualityGateBlockedError,
    compute_uat_signature,
    enforce_release_quality_gate,
    evaluate_quality_gate,
)
from backend.qa_gate.models import QualityWaiver, UatSignoff
from backend.qa_gate.models import TestGateRecord as GateRecord
from backend.qa_gate.router import ReserveIn, reserve_environment


@pytest.fixture()
def db_factory(tmp_path):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'qa-round7.db').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    yield factory
    engine.dispose()


def _evidence(db, *, digest: str, version: str = "2026.12.24") -> GateRecord:
    app = Application(code="round7-core", name="Round7 Core", tier="A")
    db.add(app)
    db.flush()
    gate = GateRecord(
        application=app.code,
        version=version,
        image_digest=digest,
        automation_pass_rate=100,
        coverage=100,
        sast_status="passed",
        sca_status="passed",
        image_scan_status="passed",
        sast_summary_json=(
            '{"critical":2,"high":0,"vulnerabilities":['
            '{"id":"CVE-1","severity":"critical"},{"id":"CVE-2","severity":"critical"}]}'
        ),
        sca_summary_json='{"critical":0,"high":0}',
        image_scan_summary_json='{"critical":0,"high":0}',
        sbom_attachment="sbom.json",
        sbom_digest="sha256:" + "a" * 64,
        signature_status="signed",
        created_by="pytest",
    )
    db.add(gate)
    db.flush()
    uat = UatSignoff(
        test_gate_id=gate.id,
        application=app.code,
        version=version,
        image_digest=digest,
        business_owner="business",
        qa_owner="qa",
        conclusion="passed",
        signed_at=utc_now(),
        created_by="pytest",
        signature_hash="",
    )
    uat.signature_hash = compute_uat_signature(uat)
    db.add(uat)
    db.commit()
    return gate


def test_duplicate_and_unrelated_waivers_do_not_cancel_real_finding(db_factory):
    with db_factory() as db:
        gate = _evidence(db, digest="sha256:" + "1" * 64)
        db.add_all(
            [
                QualityWaiver(gate_id=gate.id, vulnerability_id="CVE-1", reason="a", approved_by="admin"),
                QualityWaiver(gate_id=gate.id, vulnerability_id="CVE-1", reason="duplicate", approved_by="admin"),
                QualityWaiver(gate_id=gate.id, vulnerability_id="CVE-OTHER", reason="unrelated", approved_by="admin"),
            ]
        )
        db.commit()
        result = evaluate_quality_gate(
            db, application="round7-core", version=gate.version, image_digest=gate.image_digest
        )
        check = result["checks"]["critical_vulnerabilities"]
        assert check["waived"] == 1
        assert check["unwaived_finding_ids"] == ["CVE-2"]
        assert check["status"] == "failed"
        db.add(QualityWaiver(gate_id=gate.id, vulnerability_id="CVE-2", reason="b", approved_by="admin"))
        db.commit()
        result = evaluate_quality_gate(
            db, application="round7-core", version=gate.version, image_digest=gate.image_digest
        )
        assert result["checks"]["critical_vulnerabilities"]["status"] == "passed"


def test_uat_and_release_require_exact_gate_version_digest(db_factory):
    digest_a = "sha256:" + "a" * 64
    digest_b = "sha256:" + "b" * 64
    with db_factory() as db:
        gate = _evidence(db, digest=digest_a)
        gate.sast_summary_json = '{"critical":0,"high":0}'
        other = GateRecord(
            application="round7-core",
            version=gate.version,
            image_digest=digest_b,
            automation_pass_rate=100,
            coverage=100,
            sast_status="passed",
            sca_status="passed",
            image_scan_status="passed",
            sast_summary_json='{"critical":0,"high":0}',
            sca_summary_json='{"critical":0,"high":0}',
            image_scan_summary_json='{"critical":0,"high":0}',
            sbom_attachment="sbom.json",
            sbom_digest="sha256:" + "c" * 64,
            signature_status="signed",
            created_by="pytest",
        )
        db.add(other)
        db.commit()
        result = evaluate_quality_gate(
            db, application="round7-core", version=gate.version, image_digest=digest_b
        )
        assert result["checks"]["uat"]["status"] == "failed"
        with pytest.raises(QualityGateBlockedError):
            enforce_release_quality_gate(
                db,
                application="round7-core",
                requested_version=gate.version,
                requested_image_digest=digest_b,
            )
        allowed = enforce_release_quality_gate(
            db,
            application="round7-core",
            requested_version=gate.version,
            requested_image_digest=digest_a,
        )
        assert allowed["allowed"] is True
        with pytest.raises(ValueError, match="version 和 image_digest"):
            enforce_release_quality_gate(db, application="round7-core", requested_version=gate.version)


def test_concurrent_environment_reservation_has_one_winner(db_factory):
    barrier = threading.Barrier(2)
    outcomes = []
    lock = threading.Lock()
    request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={})
    user = SimpleNamespace(username="operator", role="operator")

    def reserve(version):
        db = db_factory()
        try:
            barrier.wait(timeout=5)
            payload = ReserveIn(environment="SIT", baseline_version=version, ttl_minutes=30)
            try:
                reserve_environment(payload, request, Response(), db, user)
                outcome = 201
            except HTTPException as exc:
                outcome = exc.status_code
            with lock:
                outcomes.append(outcome)
        finally:
            db.close()

    threads = [threading.Thread(target=reserve, args=(version,)) for version in ("one", "two")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert sorted(outcomes) == [201, 409]
