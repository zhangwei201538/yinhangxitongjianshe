"""Standardized delivery pipelines, production approvals and batch rollouts."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any, Optional

from sqlalchemy import update
from sqlalchemy.orm import Session

from backend.core.database import SessionLocal
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.models import ServerAsset
from backend.models.release_audit import (
    ReleaseBatchDeployment,
    ReleaseDeploymentRun,
    ReleaseProductionApproval,
    ReleaseStandardPipeline,
)
from backend.qa_gate.gate import enforce_release_quality_gate
from backend.release_audit.db import validate_release_date
from backend.release_audit.freeze import ensure_release_window_open

PIPELINE_TYPES = {"mock_test", "production"}
APPROVAL_STATUSES = {"pending", "approved", "rejected"}


class DeliveryNotFoundError(ValueError):
    pass


class ApprovalRequiredError(ValueError):
    """Production deployment is blocked until a production document is approved."""


class ApprovalSodError(ValueError):
    """The maker of a production approval may not act as its checker."""


def _clean(value: Any, field: str, max_length: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} 必须是字符串")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field} 不能为空")
    if len(cleaned) > max_length:
        raise ValueError(f"{field} 长度不能超过 {max_length}")
    return cleaned


def _loads(raw: str, fallback: Any):
    try:
        return json.loads(raw) if raw else fallback
    except (TypeError, ValueError):
        return fallback


def _pipeline_dict(row: ReleaseStandardPipeline) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "pipeline_type": row.pipeline_type,
        "description": row.description,
        "stages": _loads(row.stages_json, []),
        "requires_approval": bool(row.requires_approval),
        "enabled": bool(row.enabled),
        "created_by": row.created_by,
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }


def _approval_dict(row: ReleaseProductionApproval) -> dict[str, Any]:
    return {
        "id": row.id,
        "application": row.application,
        "release_date": row.release_date,
        "title": row.title,
        "document_content": row.document_content,
        "status": row.status,
        "submitted_by": row.submitted_by,
        "reviewed_by": row.reviewed_by,
        "review_comment": row.review_comment or "",
        "created_at": utc_iso_z(row.created_at),
        "reviewed_at": utc_iso_z(row.reviewed_at),
    }


def _advance_stages(row: ReleaseDeploymentRun) -> bool:
    """Derive stage progress from elapsed time so rollouts animate without a worker thread."""
    stages: list[dict[str, Any]] = _loads(row.stages_json, [])
    if not isinstance(stages, list):
        stages = []
    now = utc_now()
    elapsed_ms = max(0.0, (now - row.started_at).total_seconds() * 1000)
    cursor_ms = 0.0
    changed = False
    logs: list[dict[str, Any]] = []
    for stage in stages:
        if stage.get("preapproved"):
            stage["status"] = "success"
            continue
        duration = float(stage.get("duration_ms") or 300)
        stage_start = row.started_at + timedelta(milliseconds=cursor_ms)
        stage_end = row.started_at + timedelta(milliseconds=cursor_ms + duration)
        if elapsed_ms >= cursor_ms + duration:
            new_status = "success"
            started_at = utc_iso_z(stage_start)
            finished_at = utc_iso_z(stage_end)
        elif elapsed_ms >= cursor_ms:
            new_status = "running"
            started_at = utc_iso_z(stage_start)
            finished_at = None
        else:
            new_status = "pending"
            started_at = None
            finished_at = None
        if (
            stage.get("status") != new_status
            or stage.get("started_at") != started_at
            or stage.get("finished_at") != finished_at
        ):
            stage["status"] = new_status
            stage["started_at"] = started_at
            stage["finished_at"] = finished_at
            changed = True
        cursor_ms += duration
    for stage in stages:
        status = stage.get("status", "pending")
        if status == "pending":
            continue
        logs.append(
            {
                "time": stage.get("finished_at") or stage.get("started_at") or utc_iso_z(now),
                "level": "ERROR" if status == "failed" else "INFO",
                "message": f"{stage.get('name', '')}：{status}。{stage.get('description', '')}",
            }
        )
    ended = elapsed_ms >= cursor_ms
    new_row_status = "success" if ended else "running"
    if row.status != new_row_status or row.finished_at != (
        row.started_at + timedelta(milliseconds=cursor_ms) if ended else None
    ):
        changed = True
    row.status = new_row_status
    row.finished_at = row.started_at + timedelta(milliseconds=cursor_ms) if ended else None
    logs_json = json.dumps(logs, ensure_ascii=False)
    stages_json = json.dumps(stages, ensure_ascii=False)
    if row.logs_json != logs_json or row.stages_json != stages_json:
        row.logs_json = logs_json
        row.stages_json = stages_json
        changed = True
    return changed


def _deployment_dict(row: ReleaseDeploymentRun) -> dict[str, Any]:
    stages = _loads(row.stages_json, [])
    total = len(stages)
    done = sum(1 for stage in stages if stage.get("status") == "success")
    current = next((stage for stage in stages if stage.get("status") == "running"), None)
    return {
        "id": row.id,
        "pipeline_id": row.pipeline_id,
        "pipeline_name": row.pipeline_name,
        "pipeline_type": row.pipeline_type,
        "application": row.application,
        "release_date": row.release_date,
        "version": row.version,
        "image_digest": row.image_digest,
        "status": row.status,
        "stages": stages,
        "logs": _loads(row.logs_json, []),
        "current_stage": current.get("name") if current else "",
        "progress": 100 if row.status == "success" else (round(done * 100 / total) if total else 0),
        "requested_by": row.requested_by,
        "approval_id": row.approval_id,
        "note": row.note or "",
        "started_at": utc_iso_z(row.started_at),
        "finished_at": utc_iso_z(row.finished_at),
        "created_at": utc_iso_z(row.created_at),
    }


def _advance_batch(row: ReleaseBatchDeployment) -> bool:
    results: list[dict[str, Any]] = _loads(row.results_json, [])
    if not isinstance(results, list):
        results = []
    now = utc_now()
    elapsed_ms = max(0.0, (now - row.started_at).total_seconds() * 1000)
    per_host_ms = 320.0
    cursor = 0.0
    changed = False
    for item in results:
        if elapsed_ms >= cursor + per_host_ms:
            status = "success"
            started = row.started_at + timedelta(milliseconds=cursor)
            finished = row.started_at + timedelta(milliseconds=cursor + per_host_ms)
        elif elapsed_ms >= cursor:
            status = "running"
            started = row.started_at + timedelta(milliseconds=cursor)
            finished = None
        else:
            status = "pending"
            started = None
            finished = None
        if item.get("status") != status:
            item["status"] = status
            changed = True
        item["started_at"] = utc_iso_z(started)
        item["finished_at"] = utc_iso_z(finished)
        cursor += per_host_ms
    ended = elapsed_ms >= cursor
    new_status = "success" if ended else "running"
    if row.status != new_status:
        changed = True
    row.status = new_status
    row.finished_at = row.started_at + timedelta(milliseconds=cursor) if ended else None
    row.success_count = sum(1 for item in results if item.get("status") == "success")
    row.failed_count = sum(1 for item in results if item.get("status") == "failed")
    results_json = json.dumps(results, ensure_ascii=False)
    if row.results_json != results_json:
        row.results_json = results_json
        changed = True
    return changed


def _batch_dict(row: ReleaseBatchDeployment) -> dict[str, Any]:
    results = _loads(row.results_json, [])
    total = int(row.total_hosts or len(results))
    done = sum(1 for item in results if item.get("status") in {"success", "failed"})
    current = next((item for item in results if item.get("status") == "running"), None)
    return {
        "id": row.id,
        "application": row.application,
        "release_date": row.release_date,
        "environment": row.environment,
        "status": row.status,
        "hosts": _loads(row.hosts_json, []),
        "results": results,
        "total_hosts": total,
        "success_count": int(row.success_count or 0),
        "failed_count": int(row.failed_count or 0),
        "progress": round(done * 100 / total) if total else 0,
        "current_host": current.get("hostname") if current else "",
        "requested_by": row.requested_by,
        "approval_id": row.approval_id,
        "note": row.note or "",
        "started_at": utc_iso_z(row.started_at),
        "finished_at": utc_iso_z(row.finished_at),
        "created_at": utc_iso_z(row.created_at),
    }


class ReleaseDeliveryService:
    def __init__(self, actor: str = "system") -> None:
        self.actor = (actor or "system")[:64]

    @staticmethod
    def _session() -> Session:
        return SessionLocal()

    # ---------- Standard pipelines ----------
    def list_pipelines(self, pipeline_type: Optional[str] = None) -> list[dict[str, Any]]:
        with self._session() as db:
            query = db.query(ReleaseStandardPipeline)
            if pipeline_type:
                if pipeline_type not in PIPELINE_TYPES:
                    raise ValueError("pipeline_type 只能是 mock_test 或 production")
                query = query.filter(ReleaseStandardPipeline.pipeline_type == pipeline_type)
            rows = query.order_by(ReleaseStandardPipeline.pipeline_type.desc(), ReleaseStandardPipeline.id.asc()).all()
            return [_pipeline_dict(row) for row in rows]

    def create_pipeline(
        self,
        *,
        name: str,
        pipeline_type: str,
        description: str,
        stages: list[dict[str, Any]],
        requires_approval: Optional[bool] = None,
    ) -> dict[str, Any]:
        name = _clean(name, "name", 160)
        if pipeline_type not in PIPELINE_TYPES:
            raise ValueError("pipeline_type 只能是 mock_test 或 production")
        if not isinstance(stages, list) or not stages:
            raise ValueError("stages 至少包含一个阶段")
        normalized: list[dict[str, Any]] = []
        for index, stage in enumerate(stages, 1):
            if not isinstance(stage, dict):
                raise ValueError("stages 的每一项必须是对象")
            stage_name = _clean(stage.get("name"), "stage.name", 80)
            normalized.append(
                {
                    "key": str(stage.get("key") or f"stage_{index}")[:48],
                    "name": stage_name,
                    "description": str(stage.get("description") or "")[:300],
                    "duration_ms": max(50, min(5000, int(stage.get("duration_ms") or 300))),
                }
            )
        with self._session() as db:
            if db.query(ReleaseStandardPipeline).filter(ReleaseStandardPipeline.name == name).first():
                raise ValueError("同名标准流水线已存在")
            row = ReleaseStandardPipeline(
                name=name,
                pipeline_type=pipeline_type,
                description=str(description or "").strip()[:1000],
                stages_json=json.dumps(normalized, ensure_ascii=False),
                requires_approval=(pipeline_type == "production")
                if requires_approval is None
                else bool(requires_approval),
                enabled=True,
                created_by=self.actor,
            )
            db.add(row)
            db.commit()
            db.refresh(row)
            return _pipeline_dict(row)

    # ---------- Approvals ----------
    def list_approvals(
        self,
        *,
        application: Optional[str] = None,
        release_date: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        with self._session() as db:
            query = db.query(ReleaseProductionApproval)
            if application:
                query = query.filter(ReleaseProductionApproval.application == application)
            if release_date:
                query = query.filter(ReleaseProductionApproval.release_date == release_date)
            if status:
                if status not in APPROVAL_STATUSES:
                    raise ValueError("status 只能是 pending / approved / rejected")
                query = query.filter(ReleaseProductionApproval.status == status)
            rows = query.order_by(ReleaseProductionApproval.id.desc()).limit(max(1, min(limit, 200))).all()
            return [_approval_dict(row) for row in rows]

    def create_approval(
        self, *, application: str, release_date: str, title: str, document_content: str
    ) -> dict[str, Any]:
        app = _clean(application, "application", 128)
        date_value = validate_release_date(release_date, required=True)
        title_value = _clean(title, "title", 200)
        content = _clean(document_content, "document_content", 100_000)
        with self._session() as db:
            row = ReleaseProductionApproval(
                application=app,
                release_date=date_value,
                title=title_value,
                document_content=content,
                status="pending",
                submitted_by=self.actor,
            )
            db.add(row)
            db.commit()
            db.refresh(row)
            return _approval_dict(row)

    def review_approval(
        self, approval_id: int, *, decision: str, comment: str, reviewer: str
    ) -> Optional[dict[str, Any]]:
        if decision not in {"approved", "rejected"}:
            raise ValueError("decision 只能是 approved 或 rejected")
        with self._session() as db:
            bind = db.get_bind()
            is_postgresql = bind is not None and bind.dialect.name == "postgresql"
            query = db.query(ReleaseProductionApproval).filter(ReleaseProductionApproval.id == approval_id)
            if is_postgresql:
                query = query.with_for_update()
            row = query.one_or_none()
            if row is None:
                return None
            reviewer_value = str(reviewer or "")[:64]
            if row.submitted_by == reviewer_value:
                raise ApprovalSodError("审批人必须与提交人不同，禁止自提自批投产文档")
            if row.status != "pending":
                raise ValueError("该投产文档审批已处理，不能重复审批")
            if not is_postgresql:
                # Release the read snapshot before the conditional UPDATE. On SQLite two
                # concurrent readers upgrading to writers would otherwise hit BUSY_SNAPSHOT.
                db.rollback()
            result = db.execute(
                update(ReleaseProductionApproval)
                .where(
                    ReleaseProductionApproval.id == approval_id,
                    ReleaseProductionApproval.status == "pending",
                )
                .values(
                    status=decision,
                    reviewed_by=reviewer_value,
                    review_comment=str(comment or "").strip()[:2000],
                    reviewed_at=utc_now(),
                )
                .execution_options(synchronize_session=False)
            )
            if result.rowcount != 1:
                db.rollback()
                raise ValueError("该投产文档审批已处理，不能重复审批")
            db.commit()
            updated = db.get(ReleaseProductionApproval, approval_id)
            return _approval_dict(updated)

    @staticmethod
    def _latest_approved(db: Session, application: str, release_date: str) -> Optional[ReleaseProductionApproval]:
        return (
            db.query(ReleaseProductionApproval)
            .filter(
                ReleaseProductionApproval.application == application,
                ReleaseProductionApproval.release_date == release_date,
                ReleaseProductionApproval.status == "approved",
            )
            .order_by(
                ReleaseProductionApproval.reviewed_at.desc(),
                ReleaseProductionApproval.id.desc(),
            )
            .first()
        )

    # ---------- Standard pipeline deployment ----------
    def deploy_pipeline(
        self,
        pipeline_id: int,
        *,
        application: str,
        release_date: str,
        version: str = "",
        image_digest: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        app = _clean(application, "application", 128)
        date_value = validate_release_date(release_date, required=True)
        with self._session() as db:
            pipeline = db.get(ReleaseStandardPipeline, pipeline_id)
            if pipeline is None:
                raise DeliveryNotFoundError("标准流水线不存在")
            if not pipeline.enabled:
                raise ValueError("标准流水线已停用")
            if pipeline.pipeline_type == "production":
                ensure_release_window_open(db, app)
            approval = None
            if pipeline.pipeline_type == "production" or pipeline.requires_approval:
                approval = self._latest_approved(db, app, date_value)
                if approval is None:
                    raise ApprovalRequiredError(
                        "生产标准化流水线需要先完成投产文档审批；请在「投产文档审批」标签中提交并由管理员审批通过"
                    )
                enforce_release_quality_gate(
                    db, application=app, requested_version=version, requested_image_digest=image_digest
                )
            stages = _loads(pipeline.stages_json, [])
            normalized = [
                {
                    "key": str(stage.get("key") or f"stage_{idx}"),
                    "name": stage.get("name", f"阶段 {idx}"),
                    "description": stage.get("description", ""),
                    "duration_ms": int(stage.get("duration_ms") or 300),
                    "status": "pending",
                    "started_at": None,
                    "finished_at": None,
                }
                for idx, stage in enumerate(stages, 1)
                if isinstance(stage, dict)
            ]
            if pipeline.pipeline_type == "production" or pipeline.requires_approval:
                now_iso = utc_iso_z(utc_now())
                normalized.insert(
                    0,
                    {
                        "key": "production_approval",
                        "name": "投产审批",
                        "description": f"审批单 #{approval.id} 已通过",
                        "duration_ms": 0,
                        "status": "success",
                        "started_at": now_iso,
                        "finished_at": now_iso,
                        "preapproved": True,
                    },
                )
            run = ReleaseDeploymentRun(
                pipeline_id=pipeline.id,
                pipeline_name=pipeline.name,
                pipeline_type=pipeline.pipeline_type,
                application=app,
                release_date=date_value,
                version=version.strip(),
                image_digest=image_digest.strip(),
                status="running",
                stages_json=json.dumps(normalized, ensure_ascii=False),
                logs_json="[]",
                requested_by=self.actor,
                approval_id=approval.id if approval else None,
                note=str(note or "").strip()[:2000],
                started_at=utc_now(),
                created_at=utc_now(),
            )
            db.add(run)
            db.commit()
            db.refresh(run)
            _advance_stages(run)
            db.commit()
            db.refresh(run)
            return _deployment_dict(run)

    def get_deployment(self, run_id: int) -> Optional[dict[str, Any]]:
        with self._session() as db:
            row = db.get(ReleaseDeploymentRun, run_id)
            if row is None:
                return None
            if _advance_stages(row):
                db.commit()
                db.refresh(row)
            return _deployment_dict(row)

    def list_deployments(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._session() as db:
            rows = (
                db.query(ReleaseDeploymentRun)
                .order_by(ReleaseDeploymentRun.id.desc())
                .limit(max(1, min(limit, 100)))
                .all()
            )
            changed = False
            for row in rows:
                changed = _advance_stages(row) or changed
            if changed:
                db.commit()
            return [_deployment_dict(row) for row in rows]

    # ---------- Batch machine deployment ----------
    def create_batch_deployment(
        self,
        *,
        application: str,
        release_date: str,
        environment: str,
        asset_ids: list[int],
        hostnames: list[str],
        version: str = "",
        image_digest: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        app = _clean(application, "application", 128)
        date_value = validate_release_date(release_date, required=True)
        if environment not in PIPELINE_TYPES:
            raise ValueError("environment 只能是 mock_test 或 production")
        clean_ids = sorted({int(x) for x in (asset_ids or []) if int(x) > 0})
        manual_hosts = [str(host).strip()[:128] for host in (hostnames or []) if isinstance(host, str) and host.strip()]
        with self._session() as db:
            approval = None
            if environment == "production":
                ensure_release_window_open(db, app)
                approval = self._latest_approved(db, app, date_value)
                if approval is None:
                    raise ApprovalRequiredError("生产批量机部署需要先完成投产文档审批；请先提交并审批通过投产文档")
                enforce_release_quality_gate(
                    db, application=app, requested_version=version, requested_image_digest=image_digest
                )
            hosts: list[dict[str, Any]] = []
            seen: set[str] = set()
            if clean_ids:
                assets = db.query(ServerAsset).filter(ServerAsset.id.in_(clean_ids)).all()
                for asset in assets:
                    if asset.hostname in seen:
                        continue
                    seen.add(asset.hostname)
                    hosts.append(
                        {
                            "hostname": asset.hostname,
                            "ip": asset.ip,
                            "source": "CMDB",
                            "status": "pending",
                            "started_at": None,
                            "finished_at": None,
                        }
                    )
            for host in manual_hosts:
                if host in seen:
                    continue
                seen.add(host)
                hosts.append(
                    {
                        "hostname": host,
                        "ip": host,
                        "source": "手动",
                        "status": "pending",
                        "started_at": None,
                        "finished_at": None,
                    }
                )
            if not hosts:
                raise ValueError("至少选择一台目标机器或填写一个主机名")
            run = ReleaseBatchDeployment(
                application=app,
                release_date=date_value,
                version=version.strip(),
                image_digest=image_digest.strip(),
                environment=environment,
                hosts_json=json.dumps([h["hostname"] for h in hosts], ensure_ascii=False),
                results_json=json.dumps(hosts, ensure_ascii=False),
                status="running",
                total_hosts=len(hosts),
                success_count=0,
                failed_count=0,
                requested_by=self.actor,
                approval_id=approval.id if approval else None,
                note=str(note or "").strip()[:2000],
                started_at=utc_now(),
                created_at=utc_now(),
            )
            db.add(run)
            db.commit()
            db.refresh(run)
            _advance_batch(run)
            db.commit()
            db.refresh(run)
            return _batch_dict(run)

    def get_batch_deployment(self, run_id: int) -> Optional[dict[str, Any]]:
        with self._session() as db:
            row = db.get(ReleaseBatchDeployment, run_id)
            if row is None:
                return None
            if _advance_batch(row):
                db.commit()
                db.refresh(row)
            return _batch_dict(row)

    def list_batch_deployments(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._session() as db:
            rows = (
                db.query(ReleaseBatchDeployment)
                .order_by(ReleaseBatchDeployment.id.desc())
                .limit(max(1, min(limit, 100)))
                .all()
            )
            changed = False
            for row in rows:
                changed = _advance_batch(row) or changed
            if changed:
                db.commit()
            return [_batch_dict(row) for row in rows]
