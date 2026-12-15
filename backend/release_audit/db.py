"""SQLAlchemy adapter used by the merged release-audit engine.

The original standalone module spoke to a private SQLite helper. This adapter
keeps the same method surface while persisting everything through the shared
AETHER-OPS database (SQLite or PostgreSQL).
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Optional
from urllib.parse import urlparse

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from backend.core.database import SessionLocal
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.release_audit import (
    ReleaseAuditAsset,
    ReleaseAuditAssetHistory,
    ReleaseAuditKnowledge,
    ReleaseAuditPipeline,
    ReleaseAuditRun,
    ReleaseAuditSetting,
)

ASSET_CATEGORIES = (
    "cmc_etcd",
    "zk",
    "kafka",
    "nos",
    "nas",
    "slb",
    "f5",
    "domain",
)
ASSET_STATUSES = ("healthy", "warning", "down")

DEFAULT_SETTINGS: dict[str, str] = {
    "llm_mode": "mock",
    "llm_base_url": "https://api.deepseek.com/v1",
    "llm_api_key": "",
    "llm_model": "deepseek-chat",
    "llm_temperature": "0.1",
    "llm_timeout": "30",
    "llm_max_steps": "6",
}
SETTING_KEYS = set(DEFAULT_SETTINGS)


class ReleaseAuditConflictError(ValueError):
    """Target identity already exists on another asset row."""


def _clean_text(value: Any, field: str, max_length: int, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} 必须是字符串")
    cleaned = value.strip()
    if not allow_empty and not cleaned:
        raise ValueError(f"{field} 不能为空")
    if len(cleaned) > max_length:
        raise ValueError(f"{field} 长度不能超过 {max_length}")
    if "\x00" in cleaned:
        raise ValueError(f"{field} 包含非法字符")
    return cleaned


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _validate_base_url(value: Any) -> str:
    url = _clean_text(value, "llm_base_url", 2048)
    parsed = urlparse(url)
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("llm_base_url 不能包含凭据、查询参数或片段")
    if parsed.scheme not in {"https", "http"} or not parsed.hostname:
        raise ValueError("llm_base_url 必须是合法的 http(s) URL")
    try:
        parsed.port
    except ValueError as exc:
        raise ValueError("llm_base_url 端口不合法") from exc
    if parsed.scheme == "http" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("llm_base_url 对外地址必须使用 HTTPS；仅本机调试可使用 HTTP")
    return url.rstrip("/")


def validate_settings_updates(updates: dict[str, Any]) -> dict[str, str]:
    if not isinstance(updates, dict):
        raise ValueError("设置更新必须是对象")
    cleaned: dict[str, str] = {}
    for key, value in updates.items():
        if key == "llm_api_key_set":
            continue
        if key == "clear_llm_api_key":
            if _as_bool(value):
                cleaned["llm_api_key"] = ""
            continue
        if key not in SETTING_KEYS:
            raise ValueError(f"不支持的设置项: {key}")
        if key == "llm_mode":
            mode = _clean_text(value, key, 32)
            if mode not in {"mock", "openai_compatible"}:
                raise ValueError("llm_mode 只能是 mock 或 openai_compatible")
            cleaned[key] = mode
        elif key == "llm_base_url":
            cleaned[key] = _validate_base_url(value)
        elif key == "llm_api_key":
            if value is None:
                continue
            token = _clean_text(value, key, 512, allow_empty=True)
            if "\n" in token or "\r" in token:
                raise ValueError("llm_api_key 不能包含换行")
            if token:
                cleaned[key] = token
        elif key == "llm_model":
            cleaned[key] = _clean_text(value, key, 128)
        elif key == "llm_temperature":
            try:
                temperature = float(value)
            except (TypeError, ValueError) as exc:
                raise ValueError("llm_temperature 必须是数字") from exc
            if not 0.0 <= temperature <= 2.0:
                raise ValueError("llm_temperature 必须在 0.0..2.0 之间")
            cleaned[key] = str(temperature)
        elif key == "llm_timeout":
            try:
                timeout = int(value)
            except (TypeError, ValueError) as exc:
                raise ValueError("llm_timeout 必须是整数") from exc
            if not 5 <= timeout <= 120:
                raise ValueError("llm_timeout 必须在 5..120 秒之间")
            cleaned[key] = str(timeout)
        elif key == "llm_max_steps":
            try:
                steps = int(value)
            except (TypeError, ValueError) as exc:
                raise ValueError("llm_max_steps 必须是整数") from exc
            if not 1 <= steps <= 12:
                raise ValueError("llm_max_steps 必须在 1..12 之间")
            cleaned[key] = str(steps)
    return cleaned


def validate_asset_fields(
    category: Any,
    service_name: Any,
    item_key: Any,
    item_value: Any,
    status: Any,
    release_date: Any = "",
) -> tuple[str, str, str, str, str, str]:
    cat = _clean_text(category, "category", 32)
    if cat not in ASSET_CATEGORIES:
        raise ValueError(f"category 必须是 {', '.join(ASSET_CATEGORIES)} 之一")
    svc = _clean_text(service_name, "service_name", 128)
    key = _clean_text(item_key, "item_key", 256)
    value = _clean_text(item_value, "item_value", 4096)
    st = _clean_text(status, "status", 32)
    if st not in ASSET_STATUSES:
        raise ValueError(f"status 必须是 {', '.join(ASSET_STATUSES)} 之一")
    date_value = validate_release_date(release_date)
    return cat, svc, key, value, st, date_value


def validate_release_date(value: Any, *, required: bool = False) -> str:
    """Return an ISO date (YYYY-MM-DD) or an empty string when not specified."""
    if value is None:
        raw = ""
    elif isinstance(value, str):
        raw = value.strip()
    else:
        raise ValueError("release_date 必须是 YYYY-MM-DD 字符串")
    if not raw:
        if required:
            raise ValueError("投产日期不能为空")
        return ""
    if len(raw) > 10:
        raise ValueError("release_date 必须是 YYYY-MM-DD")
    try:
        datetime.strptime(raw, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError("release_date 必须是合法的 YYYY-MM-DD 日期") from exc
    return raw


def _asset_dict(row: ReleaseAuditAsset) -> dict[str, Any]:
    return {
        "id": row.id,
        "category": row.category,
        "service_name": row.service_name,
        "release_date": row.release_date or "",
        "item_key": row.item_key,
        "item_value": row.item_value,
        "status": row.status,
        "updated_at": utc_iso_z(row.updated_at),
    }


def _history_dict(row: ReleaseAuditAssetHistory) -> dict[str, Any]:
    return {
        "id": row.id,
        "asset_id": row.asset_id,
        "old_category": row.old_category,
        "old_service_name": row.old_service_name,
        "old_release_date": row.old_release_date,
        "old_item_key": row.old_item_key,
        "old_item_value": row.old_item_value,
        "old_status": row.old_status,
        "new_category": row.new_category,
        "new_service_name": row.new_service_name,
        "new_release_date": row.new_release_date,
        "new_item_key": row.new_item_key,
        "new_item_value": row.new_item_value,
        "new_status": row.new_status,
        "changed_at": utc_iso_z(row.changed_at),
    }


def _run_dict(row: ReleaseAuditRun) -> dict[str, Any]:
    try:
        diffs = json.loads(row.diff_json or "[]")
    except (TypeError, ValueError):
        diffs = []
    try:
        traces = json.loads(row.trace_json or "[]")
    except (TypeError, ValueError):
        traces = []
    return {
        "id": row.id,
        "service_name": row.service_name,
        "release_date": row.release_date or "",
        "pipeline_id": row.pipeline_id,
        "verdict": row.verdict,
        "summary": row.summary,
        "diffs": diffs,
        "traces": traces,
        "report_md": row.report_md,
        "created_by": row.created_by,
        "created_at": utc_iso_z(row.created_at),
    }


class ReleaseAuditDatabase:
    """Shared-DB storage facade for the release-audit engine."""

    def __init__(self, actor: str = "system") -> None:
        self.actor = (actor or "system")[:64]

    @staticmethod
    def _session() -> Session:
        return SessionLocal()

    # ---------- Settings ----------
    @staticmethod
    def ensure_settings() -> None:
        db = SessionLocal()
        try:
            present = {row.key for row in db.query(ReleaseAuditSetting.key).all()}
            changed = False
            for key, value in DEFAULT_SETTINGS.items():
                if key not in present:
                    db.add(ReleaseAuditSetting(key=key, value=value))
                    changed = True
            if changed:
                db.commit()
        finally:
            db.close()

    def get_settings(self) -> dict[str, str]:
        settings = dict(DEFAULT_SETTINGS)
        with self._session() as db:
            for row in db.query(ReleaseAuditSetting).all():
                settings[row.key] = row.value
        return settings

    def get_public_settings(self) -> dict[str, Any]:
        settings = self.get_settings()
        has_key = bool(settings.get("llm_api_key"))
        public: dict[str, Any] = dict(settings)
        public["llm_api_key"] = ""
        public["llm_api_key_set"] = has_key
        return public

    def update_settings(self, updates: dict[str, Any]) -> dict[str, str]:
        cleaned = validate_settings_updates(updates)
        with self._session() as db:
            for key, value in cleaned.items():
                row = db.get(ReleaseAuditSetting, key)
                if row is None:
                    db.add(ReleaseAuditSetting(key=key, value=value))
                else:
                    row.value = value
            db.commit()
        return self.get_settings()

    # ---------- Assets ----------
    def list_assets(
        self,
        category: str | None = None,
        service_name: str | None = None,
        release_date: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._session() as db:
            query = db.query(ReleaseAuditAsset)
            if category:
                query = query.filter(ReleaseAuditAsset.category == category)
            if service_name:
                query = query.filter(ReleaseAuditAsset.service_name == service_name)
            if release_date:
                query = query.filter(ReleaseAuditAsset.release_date == release_date)
            rows = query.order_by(
                ReleaseAuditAsset.release_date.desc(),
                ReleaseAuditAsset.category,
                ReleaseAuditAsset.service_name,
                ReleaseAuditAsset.item_key,
            ).all()
            return [_asset_dict(row) for row in rows]

    def get_asset(self, asset_id: int) -> Optional[dict[str, Any]]:
        with self._session() as db:
            row = db.get(ReleaseAuditAsset, asset_id)
            return _asset_dict(row) if row else None

    @staticmethod
    def _record_history(
        db: Session,
        old: Optional[ReleaseAuditAsset],
        fields: tuple[str, str, str, str, str, str],
    ) -> None:
        cat, svc, key, value, status, release_date = fields
        db.add(
            ReleaseAuditAssetHistory(
                asset_id=old.id if old else None,
                old_category=old.category if old else None,
                old_service_name=old.service_name if old else None,
                old_release_date=old.release_date if old else None,
                old_item_key=old.item_key if old else None,
                old_item_value=old.item_value if old else None,
                old_status=old.status if old else None,
                new_category=cat,
                new_service_name=svc,
                new_release_date=release_date,
                new_item_key=key,
                new_item_value=value,
                new_status=status,
                changed_at=utc_now(),
            )
        )

    def upsert_asset(
        self,
        category: str,
        service_name: str,
        item_key: str,
        item_value: str,
        status: str = "healthy",
        release_date: str = "",
    ) -> dict[str, Any]:
        fields = validate_asset_fields(
            category, service_name, item_key, item_value, status, release_date
        )
        cat, svc, key, value, st, released = fields
        with self._session() as db:
            row = (
                db.query(ReleaseAuditAsset)
                .filter(
                    ReleaseAuditAsset.category == cat,
                    ReleaseAuditAsset.service_name == svc,
                    ReleaseAuditAsset.release_date == released,
                    ReleaseAuditAsset.item_key == key,
                )
                .first()
            )
            if row is None:
                row = ReleaseAuditAsset(
                    category=cat,
                    service_name=svc,
                    release_date=released,
                    item_key=key,
                    item_value=value,
                    status=st,
                    updated_at=utc_now(),
                )
                db.add(row)
            else:
                if row.item_value != value or row.status != st:
                    self._record_history(db, row, fields)
                    row.item_value = value
                    row.status = st
                    row.updated_at = utc_now()
            db.commit()
            db.refresh(row)
            return _asset_dict(row)

    def update_asset(
        self,
        asset_id: int,
        category: str,
        service_name: str,
        item_key: str,
        item_value: str,
        status: str = "healthy",
        release_date: str = "",
    ) -> Optional[dict[str, Any]]:
        fields = validate_asset_fields(
            category, service_name, item_key, item_value, status, release_date
        )
        cat, svc, key, value, st, released = fields
        with self._session() as db:
            row = db.get(ReleaseAuditAsset, asset_id)
            if row is None:
                return None
            conflict = (
                db.query(ReleaseAuditAsset)
                .filter(
                    ReleaseAuditAsset.category == cat,
                    ReleaseAuditAsset.service_name == svc,
                    ReleaseAuditAsset.release_date == released,
                    ReleaseAuditAsset.item_key == key,
                    ReleaseAuditAsset.id != asset_id,
                )
                .first()
            )
            if conflict is not None:
                raise ReleaseAuditConflictError("目标分类/服务/配置键已存在，请直接编辑对应记录")
            if (
                row.category == cat
                and row.service_name == svc
                and (row.release_date or "") == released
                and row.item_key == key
                and row.item_value == value
                and row.status == st
            ):
                return _asset_dict(row)
            self._record_history(db, row, fields)
            row.category = cat
            row.service_name = svc
            row.release_date = released
            row.item_key = key
            row.item_value = value
            row.status = st
            row.updated_at = utc_now()
            db.commit()
            db.refresh(row)
            return _asset_dict(row)

    def delete_asset(self, asset_id: int) -> bool:
        with self._session() as db:
            row = db.get(ReleaseAuditAsset, asset_id)
            if row is None:
                return False
            db.delete(row)
            db.commit()
            return True

    @staticmethod
    def _history_filter(
        category: str, service_name: str, item_key: str, release_date: str | None = None
    ):
        new_conditions = [
            ReleaseAuditAssetHistory.new_category == category,
            ReleaseAuditAssetHistory.new_service_name == service_name,
            ReleaseAuditAssetHistory.new_item_key == item_key,
        ]
        old_conditions = [
            ReleaseAuditAssetHistory.old_category == category,
            ReleaseAuditAssetHistory.old_service_name == service_name,
            ReleaseAuditAssetHistory.old_item_key == item_key,
        ]
        if release_date:
            new_conditions.append(ReleaseAuditAssetHistory.new_release_date == release_date)
            old_conditions.append(ReleaseAuditAssetHistory.old_release_date == release_date)
        return or_(
            and_(*new_conditions),
            and_(*old_conditions),
        )

    def latest_asset_history(
        self, category: str, service_name: str, item_key: str, release_date: str | None = None
    ) -> Optional[dict[str, Any]]:
        with self._session() as db:
            row = (
                db.query(ReleaseAuditAssetHistory)
                .filter(self._history_filter(category, service_name, item_key, release_date))
                .order_by(ReleaseAuditAssetHistory.id.desc())
                .first()
            )
            return _history_dict(row) if row else None

    def baseline_asset_history(
        self, category: str, service_name: str, item_key: str, release_date: str | None = None
    ) -> Optional[dict[str, Any]]:
        with self._session() as db:
            row = (
                db.query(ReleaseAuditAssetHistory)
                .filter(self._history_filter(category, service_name, item_key, release_date))
                .order_by(ReleaseAuditAssetHistory.id.asc())
                .first()
            )
            return _history_dict(row) if row else None

    # ---------- Pipelines ----------
    def list_pipelines(self) -> list[dict[str, Any]]:
        with self._session() as db:
            rows = (
                db.query(ReleaseAuditPipeline)
                .order_by(ReleaseAuditPipeline.id.desc())
                .limit(100)
                .all()
            )
            return [
                {
                    "id": row.id,
                    "commit_id": row.commit_id,
                    "branch": row.branch,
                    "author": row.author,
                    "service_name": row.service_name,
                    "release_date": row.release_date or "",
                    "commit_msg": row.commit_msg,
                    "git_diff": row.git_diff,
                    "paas_status": row.paas_status,
                    "deploy_env": row.deploy_env,
                    "created_at": utc_iso_z(row.created_at),
                }
                for row in rows
            ]

    def get_pipeline(self, pipeline_id: int) -> Optional[dict[str, Any]]:
        with self._session() as db:
            row = db.get(ReleaseAuditPipeline, pipeline_id)
            if row is None:
                return None
            return {
                "id": row.id,
                "commit_id": row.commit_id,
                "branch": row.branch,
                "author": row.author,
                "service_name": row.service_name,
                "release_date": row.release_date or "",
                "commit_msg": row.commit_msg,
                "git_diff": row.git_diff,
                "paas_status": row.paas_status,
                "deploy_env": row.deploy_env,
                "created_at": utc_iso_z(row.created_at),
            }

    def create_pipeline(
        self,
        commit_id: str,
        branch: str,
        author: str,
        service_name: str,
        commit_msg: str,
        git_diff: str,
        paas_status: str = "DEPLOYED_TEST_SUCCESS",
        release_date: str = "",
    ) -> dict[str, Any]:
        with self._session() as db:
            row = ReleaseAuditPipeline(
                commit_id=commit_id,
                branch=branch,
                author=author,
                service_name=service_name,
                release_date=validate_release_date(release_date),
                commit_msg=commit_msg,
                git_diff=git_diff,
                paas_status=paas_status,
                deploy_env="test",
                created_at=utc_now(),
            )
            db.add(row)
            db.commit()
            db.refresh(row)
            return {
                "id": row.id,
                "commit_id": row.commit_id,
                "branch": row.branch,
                "author": row.author,
                "service_name": row.service_name,
                "release_date": row.release_date or "",
                "commit_msg": row.commit_msg,
                "git_diff": row.git_diff,
                "paas_status": row.paas_status,
                "deploy_env": row.deploy_env,
                "created_at": utc_iso_z(row.created_at),
            }

    # ---------- Knowledge ----------
    def list_knowledge(self) -> list[dict[str, Any]]:
        with self._session() as db:
            rows = db.query(ReleaseAuditKnowledge).order_by(ReleaseAuditKnowledge.id.desc()).all()
            return [
                {
                    "id": row.id,
                    "title": row.title,
                    "category": row.category,
                    "content": row.content,
                    "created_at": utc_iso_z(row.created_at),
                }
                for row in rows
            ]

    def add_knowledge(self, title: str, category: str, content: str) -> dict[str, Any]:
        with self._session() as db:
            row = ReleaseAuditKnowledge(
                title=title.strip(),
                category=category.strip(),
                content=content.strip(),
                created_at=utc_now(),
            )
            db.add(row)
            db.commit()
            db.refresh(row)
            return {
                "id": row.id,
                "title": row.title,
                "category": row.category,
                "content": row.content,
                "created_at": utc_iso_z(row.created_at),
            }

    def delete_knowledge(self, doc_id: int) -> bool:
        with self._session() as db:
            row = db.get(ReleaseAuditKnowledge, doc_id)
            if row is None:
                return False
            db.delete(row)
            db.commit()
            return True

    # ---------- Audit runs ----------
    def save_audit_run(
        self,
        service_name: str,
        pipeline_id: int | None,
        verdict: str,
        summary: str,
        diffs: list[dict[str, Any]],
        traces: list[dict[str, Any]],
        report_md: str,
        release_date: str = "",
    ) -> dict[str, Any]:
        with self._session() as db:
            row = ReleaseAuditRun(
                service_name=service_name,
                release_date=validate_release_date(release_date),
                pipeline_id=pipeline_id,
                verdict=verdict,
                summary=summary,
                diff_json=json.dumps(diffs, ensure_ascii=False),
                trace_json=json.dumps(traces, ensure_ascii=False),
                report_md=report_md,
                created_by=self.actor,
                created_at=utc_now(),
            )
            db.add(row)
            db.commit()
            db.refresh(row)
            return _run_dict(row)

    def list_audit_runs(self, include_details: bool = False, limit: int = 100) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 200))
        with self._session() as db:
            rows = db.query(ReleaseAuditRun).order_by(ReleaseAuditRun.id.desc()).limit(limit).all()
            if include_details:
                return [_run_dict(row) for row in rows]
            return [
                {
                    "id": row.id,
                    "service_name": row.service_name,
                    "release_date": row.release_date or "",
                    "pipeline_id": row.pipeline_id,
                    "verdict": row.verdict,
                    "summary": row.summary,
                    "created_by": row.created_by,
                    "created_at": utc_iso_z(row.created_at),
                }
                for row in rows
            ]

    def get_audit_run(self, run_id: int) -> Optional[dict[str, Any]]:
        with self._session() as db:
            row = db.get(ReleaseAuditRun, run_id)
            return _run_dict(row) if row else None

    def list_release_dates(self, service_name: str | None = None) -> list[str]:
        with self._session() as db:
            values: set[str] = set()
            asset_query = db.query(ReleaseAuditAsset.release_date).filter(
                ReleaseAuditAsset.release_date != ""
            )
            if service_name:
                asset_query = asset_query.filter(ReleaseAuditAsset.service_name == service_name)
            values.update(
                str(row[0]) for row in asset_query.distinct().all() if row[0]
            )
            pipeline_query = db.query(ReleaseAuditPipeline.release_date).filter(
                ReleaseAuditPipeline.release_date != ""
            )
            if service_name:
                pipeline_query = pipeline_query.filter(
                    ReleaseAuditPipeline.service_name == service_name
                )
            values.update(
                str(row[0]) for row in pipeline_query.distinct().all() if row[0]
            )
            return sorted(values, reverse=True)

    # ---------- Counts ----------
    def count_assets(self) -> int:
        with self._session() as db:
            return int(db.query(ReleaseAuditAsset).count())

    def count_pipelines(self) -> int:
        with self._session() as db:
            return int(db.query(ReleaseAuditPipeline).count())

    def count_knowledge(self) -> int:
        with self._session() as db:
            return int(db.query(ReleaseAuditKnowledge).count())

    def count_audits(self) -> int:
        with self._session() as db:
            return int(db.query(ReleaseAuditRun).count())
