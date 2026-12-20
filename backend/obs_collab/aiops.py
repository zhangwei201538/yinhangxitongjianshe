"""Local, offline AIOps incident context: recent changes, releases, wiki and runbooks."""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user
from backend.core.time_utils import utc_iso_z
from backend.itsm_hub.models import ChangeRequest
from backend.models.bank_platform import (
    Application,
    AppServer,
    PipelineRun,
    VisualPipeline,
    WikiPage,
)
from backend.models.infra_ops import InfraCluster, InfraHost
from backend.models.models import ServerAsset, User
from backend.models.obs_collab import ObsAlertRule, ObsIncident, ObsWikiDoc
from backend.models.release_audit import (
    ReleaseAuditPipeline,
    ReleaseBatchDeployment,
    ReleaseDeploymentRun,
)

router = APIRouter(prefix="/obs-collab", tags=["AIOps 故障上下文"])

WINDOW_MINUTES = 120
_SIMILAR_MIN_LEXICAL = 0.02
_RUNBOOK_MIN_LEXICAL = 0.025
_SIMILAR_LIMIT = 5
_RUNBOOK_LIMIT = 8
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*|[\u4e00-\u9fff]+", re.IGNORECASE)
_ASCII_STOP = {
    "the",
    "and",
    "for",
    "with",
    "from",
    "this",
    "that",
    "incident",
    "error",
    "failed",
    "failure",
    "server",
    "service",
    "system",
    "p1",
    "p2",
    "p3",
    "p4",
}
_CHINESE_STOP = {
    "系统",
    "故障",
    "事件",
    "问题",
    "处理",
    "影响",
    "发生",
    "出现",
    "异常",
    "进行",
    "通过",
    "以及",
    "相关",
    "可能",
    "需要",
    "我们",
    "目前",
    "已经",
    "导致",
    "发现",
    "恢复",
    "情况",
    "服务",
    "应用",
    "排查",
    "定位",
    "步骤",
    "注意",
    "说明",
    "一个",
    "是否",
    "确认",
    "时候",
    "产生",
    "造成",
    "如何",
    "哪些",
    "这个",
    "使用",
    "提供",
}


def _naive_utc(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _loads_list(raw: Any) -> list[Any]:
    if isinstance(raw, list):
        return raw
    try:
        value = json.loads(raw or "")
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def _normalize(value: Any) -> str:
    return str(value or "").strip().lower()


def _clean_aliases(values: Iterable[Any]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for raw in values:
        text = str(raw or "").strip()
        key = text.lower()
        if not text or len(text) < 2 or key in seen:
            continue
        seen.add(key)
        result.append(text)
    return result


def _contains_alias(text: str, alias: str) -> bool:
    haystack = text.lower()
    needle = alias.strip().lower()
    if len(needle) < 2:
        return False
    if re.fullmatch(r"[a-z0-9._/-]+", needle):
        pattern = r"(?<![a-z0-9])" + re.escape(needle) + r"(?![a-z0-9])"
        return re.search(pattern, haystack) is not None
    return needle in haystack


def _matched_aliases(text: str, aliases: Sequence[str]) -> list[str]:
    if not text:
        return []
    return [alias for alias in aliases if _contains_alias(text, alias)]


def _matched_application_aliases(
    application_id: Any,
    application_text: Any,
    selected_app_ids: set[int],
    aliases: Sequence[str],
) -> list[str]:
    matched: list[str] = []
    if application_id is not None and int(application_id) in selected_app_ids:
        matched.append(f"application_id:{application_id}")
    matched.extend(
        f"application:{alias}" for alias in _matched_aliases(application_text or "", aliases)
    )
    return matched


def _resolve_scope(db: Session, incident: ObsIncident) -> dict[str, Any]:
    """Resolve affected applications, clusters and hosts from incident identifiers only."""
    tokens: list[str] = []
    for item in _loads_list(incident.systems_json):
        value = str(item or "").strip()
        if value and value not in tokens:
            tokens.append(value)
    if incident.alert_rule_id is not None:
        rule = db.get(ObsAlertRule, incident.alert_rule_id)
        if rule is not None and rule.target and _normalize(rule.target) not in {"global", "all"}:
            target = str(rule.target).strip()
            if target and target not in tokens:
                tokens.append(target)
    token_keys = {_normalize(item) for item in tokens if _normalize(item)}

    applications = db.query(Application).order_by(Application.id.asc()).all()
    clusters = db.query(InfraCluster).order_by(InfraCluster.id.asc()).all()
    infra_hosts = db.query(InfraHost).order_by(InfraHost.id.asc()).all()
    server_rows = db.query(ServerAsset.id, ServerAsset.hostname).order_by(ServerAsset.id.asc()).all()
    bindings = db.query(AppServer.app_id, AppServer.server_id).distinct().all()

    app_map = {int(row.id): row for row in applications}
    cluster_map = {int(row.id): row for row in clusters}
    selected_app_ids: set[int] = {
        int(row.id)
        for row in applications
        if _normalize(row.code) in token_keys or _normalize(row.name) in token_keys
    }
    selected_cluster_ids: set[int] = {
        int(row.id)
        for row in clusters
        if _normalize(row.code) in token_keys or _normalize(row.name) in token_keys
    }
    selected_hostnames: set[str] = {
        str(row.hostname)
        for row in infra_hosts
        if row.hostname and _normalize(row.hostname) in token_keys
    }
    selected_hostnames.update(
        str(hostname)
        for _server_id, hostname in server_rows
        if hostname and _normalize(hostname) in token_keys
    )
    server_by_hostname = {str(hostname): int(server_id) for server_id, hostname in server_rows if hostname}
    app_bindings: dict[int, set[int]] = {}
    server_bindings: dict[int, set[int]] = {}
    for raw_app_id, raw_server_id in bindings:
        app_id, server_id = int(raw_app_id), int(raw_server_id)
        app_bindings.setdefault(app_id, set()).add(server_id)
        server_bindings.setdefault(server_id, set()).add(app_id)
    host_to_clusters: dict[str, set[int]] = {}
    cluster_hostnames: dict[int, set[str]] = {}
    for row in infra_hosts:
        if not row.hostname:
            continue
        host = str(row.hostname)
        cluster_id = int(row.cluster_id)
        host_to_clusters.setdefault(host, set()).add(cluster_id)
        cluster_hostnames.setdefault(cluster_id, set()).add(host)

    # Closure: app -> bound servers/hosts -> clusters; cluster/host -> servers -> apps.
    for _ in range(6):
        before = (len(selected_app_ids), len(selected_cluster_ids), len(selected_hostnames))
        selected_server_ids: set[int] = {
            server_by_hostname[host] for host in selected_hostnames if host in server_by_hostname
        }
        for app_id in list(selected_app_ids):
            for server_id in app_bindings.get(app_id, set()):
                selected_server_ids.add(server_id)
                for hostname, mapped_id in server_by_hostname.items():
                    if mapped_id == server_id:
                        selected_hostnames.add(hostname)
        for server_id in list(selected_server_ids):
            selected_app_ids.update(server_bindings.get(server_id, set()))
        for hostname in list(selected_hostnames):
            selected_cluster_ids.update(host_to_clusters.get(hostname, set()))
        for cluster_id in list(selected_cluster_ids):
            selected_hostnames.update(cluster_hostnames.get(cluster_id, set()))
        if before == (len(selected_app_ids), len(selected_cluster_ids), len(selected_hostnames)):
            break

    apps = [app_map[item] for item in sorted(selected_app_ids) if item in app_map]
    selected_clusters = [cluster_map[item] for item in sorted(selected_cluster_ids) if item in cluster_map]
    hostnames = sorted(selected_hostnames)
    aliases = _clean_aliases(
        [
            *tokens,
            *[row.code for row in apps],
            *[row.name for row in apps],
            *[row.code for row in selected_clusters],
            *[row.name for row in selected_clusters],
            *hostnames,
        ]
    )
    return {
        "tokens": tokens,
        "applications": apps,
        "clusters": selected_clusters,
        "hostnames": hostnames,
        "aliases": aliases,
        "application_ids": set(selected_app_ids),
        "cluster_ids": set(selected_cluster_ids),
        "hostname_set": {item.lower() for item in hostnames},
    }


def _serialize_scope(scope: dict[str, Any]) -> dict[str, Any]:
    return {
        "tokens": scope["tokens"],
        "applications": [
            {
                "id": int(row.id),
                "code": row.code,
                "name": row.name,
                "department": row.department or "",
            }
            for row in scope["applications"]
        ],
        "clusters": [
            {"id": int(row.id), "code": row.code, "name": row.name}
            for row in scope["clusters"]
        ],
        "hostnames": scope["hostnames"],
    }


def _change_event_time(row: Any) -> tuple[Optional[datetime], str]:
    for field, label in (
        ("planned_start", "planned_start"),
        ("submitted_at", "submitted_at"),
        ("created_at", "created_at"),
    ):
        value = _naive_utc(getattr(row, field, None))
        if value is not None:
            return value, label
    return None, "missing"


def _serialize_change(
    row: Any, matched_at: datetime, time_basis: str, matched_by: list[str]
) -> dict[str, Any]:
    return {
        "source": "itsm_change_requests",
        "id": int(row.id),
        "change_no": row.change_no,
        "title": row.title,
        "change_type": row.change_type,
        "status": row.status,
        "application_id": row.application_id,
        "application": row.application or "",
        "system_tier": row.system_tier,
        "impact_scope": row.impact_scope or "",
        "planned_start": utc_iso_z(_naive_utc(row.planned_start)),
        "planned_end": utc_iso_z(_naive_utc(row.planned_end)),
        "submitted_at": utc_iso_z(_naive_utc(row.submitted_at)),
        "created_at": utc_iso_z(_naive_utc(row.created_at)),
        "matched_at": utc_iso_z(matched_at),
        "time_basis": time_basis,
        "matched_by": matched_by,
    }


def _find_related_changes(
    db: Session,
    scope: dict[str, Any],
    window_start: datetime,
    window_end: datetime,
) -> list[dict[str, Any]]:
    event_time = func.coalesce(
        ChangeRequest.planned_start,
        ChangeRequest.submitted_at,
        ChangeRequest.created_at,
    )
    rows = (
        db.query(ChangeRequest)
        .filter(event_time >= window_start, event_time <= window_end)
        .order_by(ChangeRequest.id.asc())
        .all()
    )
    aliases: list[str] = scope["aliases"]
    app_ids: set[int] = scope["application_ids"]
    cluster_aliases = _clean_aliases(
        [*[row.code for row in scope["clusters"]], *[row.name for row in scope["clusters"]]]
    )
    hostnames = scope["hostnames"]
    matched_items: list[dict[str, Any]] = []
    for raw_row in rows:
        row: Any = raw_row
        stamp, basis = _change_event_time(row)
        if stamp is None or not window_start <= stamp <= window_end:
            continue
        matched_by = _matched_application_aliases(
            row.application_id, row.application, app_ids, aliases
        )
        scope_text = "\n".join(
            [row.title or "", row.description or "", row.impact_scope or ""]
        )
        for alias in _matched_aliases(scope_text, aliases):
            key = f"scope_text:{alias}"
            if key not in matched_by:
                matched_by.append(key)
        # Explicit cluster/host mentions in change text count as same-cluster evidence.
        for alias in _matched_aliases(scope_text, cluster_aliases):
            key = f"cluster:{alias}"
            if key not in matched_by:
                matched_by.append(key)
        if hostnames:
            for alias in _matched_aliases(scope_text, hostnames):
                key = f"host:{alias}"
                if key not in matched_by:
                    matched_by.append(key)
        if not matched_by:
            continue
        matched_items.append(_serialize_change(row, stamp, basis, matched_by))
    matched_items.sort(key=lambda item: (item["matched_at"] or "", int(item["id"])), reverse=True)
    return matched_items


def _interval_overlap(
    started_raw: Any, finished_raw: Any, window_start: datetime, window_end: datetime
) -> tuple[bool, Optional[datetime], Optional[datetime], str]:
    started = _naive_utc(started_raw)
    finished = _naive_utc(finished_raw)
    if started is None and finished is None:
        return False, None, None, "missing"
    if started is None:
        started = finished
    if started is None:
        return False, None, None, "missing"
    if finished is None:
        # An open-ended run only counts when it started inside the incident lookback window.
        return window_start <= started <= window_end, started, None, "started_at"
    if finished < started:
        finished = started
    overlaps = started <= window_end and finished >= window_start
    basis = "finished_at" if finished >= window_start else "started_at"
    return overlaps, started, finished, basis


def _release_row(
    *,
    source: str,
    record_id: int,
    title: str,
    application: str,
    application_id: Optional[int],
    status: str,
    started: Optional[datetime],
    finished: Optional[datetime],
    matched_by: list[str],
    extra: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    matched_at = finished or started
    item: dict[str, Any] = {
        "source": source,
        "id": record_id,
        "title": title,
        "application": application,
        "application_id": application_id,
        "status": status,
        "started_at": utc_iso_z(started),
        "finished_at": utc_iso_z(finished),
        "matched_at": utc_iso_z(matched_at),
        "matched_by": matched_by,
    }
    if extra:
        item.update(extra)
    return item


def _find_related_releases(
    db: Session,
    scope: dict[str, Any],
    window_start: datetime,
    window_end: datetime,
) -> list[dict[str, Any]]:
    aliases: list[str] = scope["aliases"]
    app_ids: set[int] = scope["application_ids"]
    host_set: set[str] = scope["hostname_set"]
    records: list[dict[str, Any]] = []

    # 1) Visual pipeline runs (bank_platform.PipelineRun)
    visual_rows = (
        db.query(PipelineRun, VisualPipeline.name)
        .outerjoin(VisualPipeline, VisualPipeline.id == PipelineRun.pipeline_id)
        .filter(
            PipelineRun.started_at <= window_end,
            or_(PipelineRun.finished_at.is_(None), PipelineRun.finished_at >= window_start),
        )
        .order_by(PipelineRun.id.asc())
        .all()
    )
    for raw_row, raw_pipeline_name in visual_rows:
        row: Any = raw_row
        pipeline_name: Any = raw_pipeline_name
        overlap, started, finished, _basis = _interval_overlap(
            row.started_at, row.finished_at, window_start, window_end
        )
        if not overlap or started is None:
            continue
        matched_by = _matched_application_aliases(row.app_id, "", app_ids, aliases)
        if not matched_by:
            continue
        records.append(
            _release_row(
                source="pipeline_run",
                record_id=int(row.id),
                title=f"{pipeline_name or '可视化流水线'} / {row.version_ref}",
                application="",
                application_id=int(row.app_id),
                status=row.status,
                started=started,
                finished=finished,
                matched_by=matched_by,
                extra={
                    "pipeline_id": int(row.pipeline_id),
                    "pipeline_name": pipeline_name or "",
                    "version_ref": row.version_ref,
                    "change_summary": row.change_summary or "",
                    "execution_mode": row.execution_mode,
                },
            )
        )

    # 2) Commit/build pipelines (ReleaseAuditPipeline)
    audit_rows = (
        db.query(ReleaseAuditPipeline)
        .filter(
            ReleaseAuditPipeline.created_at >= window_start,
            ReleaseAuditPipeline.created_at <= window_end,
        )
        .order_by(ReleaseAuditPipeline.id.asc())
        .all()
    )
    for raw_row in audit_rows:
        row = raw_row
        created = _naive_utc(row.created_at)
        if created is None:
            continue
        matched_by = [
            f"service_name:{alias}"
            for alias in _matched_aliases(row.service_name or "", aliases)
        ]
        text = "\n".join([row.commit_msg or "", row.branch or ""])
        for alias in _matched_aliases(text, aliases):
            key = f"commit_text:{alias}"
            if key not in matched_by:
                matched_by.append(key)
        if not matched_by:
            continue
        records.append(
            _release_row(
                source="release_audit_pipeline",
                record_id=int(row.id),
                title=f"{row.service_name} / {row.commit_id}",
                application=row.service_name or "",
                application_id=None,
                status=row.paas_status,
                started=created,
                finished=created,
                matched_by=matched_by,
                extra={
                    "service_name": row.service_name,
                    "commit_id": row.commit_id,
                    "branch": row.branch,
                    "author": row.author,
                    "release_date": row.release_date or "",
                    "commit_msg": row.commit_msg or "",
                    "deploy_env": row.deploy_env or "",
                },
            )
        )

    # 3) Standard delivery runs (ReleaseDeploymentRun)
    deployment_rows = (
        db.query(ReleaseDeploymentRun)
        .filter(
            ReleaseDeploymentRun.started_at <= window_end,
            or_(
                ReleaseDeploymentRun.finished_at.is_(None),
                ReleaseDeploymentRun.finished_at >= window_start,
            ),
        )
        .order_by(ReleaseDeploymentRun.id.asc())
        .all()
    )
    for raw_row in deployment_rows:
        row = raw_row
        overlap, started, finished, basis = _interval_overlap(
            row.started_at, row.finished_at, window_start, window_end
        )
        if not overlap or started is None:
            continue
        matched_by = [
            f"application:{alias}"
            for alias in _matched_aliases(row.application or "", aliases)
        ]
        if not matched_by:
            continue
        records.append(
            _release_row(
                source="release_deployment_run",
                record_id=int(row.id),
                title=f"{row.pipeline_name} / {row.application}",
                application=row.application,
                application_id=None,
                status=row.status,
                started=started,
                finished=finished,
                matched_by=matched_by,
                extra={
                    "pipeline_name": row.pipeline_name,
                    "pipeline_type": row.pipeline_type,
                    "release_date": row.release_date or "",
                    "time_basis": basis,
                },
            )
        )

    # 4) Batch machine deployments (ReleaseBatchDeployment)
    batch_rows = (
        db.query(ReleaseBatchDeployment)
        .filter(
            ReleaseBatchDeployment.started_at <= window_end,
            or_(
                ReleaseBatchDeployment.finished_at.is_(None),
                ReleaseBatchDeployment.finished_at >= window_start,
            ),
        )
        .order_by(ReleaseBatchDeployment.id.asc())
        .all()
    )
    for raw_row in batch_rows:
        row = raw_row
        overlap, started, finished, basis = _interval_overlap(
            row.started_at, row.finished_at, window_start, window_end
        )
        if not overlap or started is None:
            continue
        matched_by = [
            f"application:{alias}"
            for alias in _matched_aliases(row.application or "", aliases)
        ]
        hosts = [str(item) for item in _loads_list(row.hosts_json) if isinstance(item, str)]
        if host_set:
            for host in hosts:
                if host.strip().lower() in host_set:
                    key = f"host:{host.strip()}"
                    if key not in matched_by:
                        matched_by.append(key)
        if not matched_by:
            continue
        records.append(
            _release_row(
                source="release_batch_deployment",
                record_id=int(row.id),
                title=f"{row.application} {row.environment} 批量部署",
                application=row.application,
                application_id=None,
                status=row.status,
                started=started,
                finished=finished,
                matched_by=matched_by,
                extra={
                    "environment": row.environment,
                    "release_date": row.release_date or "",
                    "hosts": hosts,
                    "total_hosts": int(row.total_hosts or 0),
                    "success_count": int(row.success_count or 0),
                    "failed_count": int(row.failed_count or 0),
                    "note": row.note or "",
                    "time_basis": basis,
                },
            )
        )

    records.sort(
        key=lambda item: (
            item["matched_at"] or "",
            str(item["source"]),
            int(item["id"]),
        ),
        reverse=True,
    )
    return records


@dataclass
class _KnowledgeDoc:
    source: str
    id: int
    title: str
    category: str
    tags: list[str]
    summary: str
    content: str
    application_id: Optional[int]
    application_code: str
    updated_at: Optional[datetime]

    @property
    def searchable_text(self) -> str:
        return "\n".join(
            [self.title, self.title, self.category, " ".join(self.tags), self.summary, self.content[:6000]]
        )

    @property
    def metadata_text(self) -> str:
        return "\n".join([self.title, self.summary, self.content])


def _tokenize(text: str) -> Counter[str]:
    counts: Counter[str] = Counter()
    for match in _TOKEN_RE.finditer(text or ""):
        token = match.group(0).lower()
        if token[0].isascii():
            if len(token) >= 2 and token not in _ASCII_STOP:
                counts[token] += 1
            if any(separator in token for separator in "._-/"):
                for part in re.split(r"[._/-]+", token):
                    if len(part) >= 2 and part not in _ASCII_STOP:
                        counts[part] += 1
        else:
            for size in (2, 3):
                for index in range(0, max(0, len(token) - size + 1)):
                    gram = token[index : index + size]
                    if gram not in _CHINESE_STOP:
                        counts[gram] += 1
    return counts


def _rank_documents(query_text: str, docs: Sequence[_KnowledgeDoc]) -> list[tuple[float, list[str]]]:
    """Local TF-IDF cosine ranking, no network or model dependency."""
    query_counts = _tokenize(query_text)
    if not query_counts or not docs:
        return []
    doc_counts = [_tokenize(doc.searchable_text) for doc in docs]
    document_frequency: Counter[str] = Counter()
    for counts in doc_counts:
        document_frequency.update(counts.keys())
    total_docs = len(docs)
    idf = {
        term: math.log((total_docs + 1.0) / (document_frequency.get(term, 0) + 1.0)) + 1.0
        for term in query_counts
        if document_frequency.get(term, 0) > 0
    }
    query_weights = {
        term: (1.0 + math.log(count)) * idf[term]
        for term, count in query_counts.items()
        if term in idf
    }
    query_norm = math.sqrt(sum(value * value for value in query_weights.values()))
    results: list[tuple[float, list[str]]] = []
    if query_norm <= 0:
        return [(0.0, []) for _ in docs]
    for counts in doc_counts:
        dot = 0.0
        contributions: list[tuple[float, str]] = []
        doc_sq = 0.0
        for term, count in counts.items():
            weight = (1.0 + math.log(count)) * idf.get(
                term,
                math.log((total_docs + 1.0) / (document_frequency.get(term, 0) + 1.0)) + 1.0,
            )
            doc_sq += weight * weight
            if term in query_weights:
                contribution = query_weights[term] * weight
                dot += contribution
                contributions.append((contribution, term))
        doc_norm = math.sqrt(doc_sq)
        score = dot / (query_norm * doc_norm) if doc_norm > 0 else 0.0
        contributions.sort(key=lambda item: (-item[0], item[1]))
        results.append((score, [term for _, term in contributions[:8]]))
    return results


def _knowledge_docs(db: Session, incident: ObsIncident, scope: dict[str, Any]) -> list[_KnowledgeDoc]:
    app_map = {
        int(row.id): row
        for row in db.query(Application).order_by(Application.id.asc()).all()
    }
    docs: list[_KnowledgeDoc] = []
    obs_rows = db.query(ObsWikiDoc).order_by(ObsWikiDoc.id.asc()).all()
    for raw_row in obs_rows:
        row: Any = raw_row
        if incident.promoted_wiki_id is not None and int(row.id) == int(incident.promoted_wiki_id):
            continue
        if row.source_incident_id is not None and int(row.source_incident_id) == int(incident.id):
            continue
        docs.append(
            _KnowledgeDoc(
                source="obs_wiki_doc",
                id=int(row.id),
                title=str(row.title or ""),
                category=str(row.category or "").lower(),
                tags=[str(item) for item in _loads_list(row.tags_json) if isinstance(item, str)],
                summary=str(row.summary or ""),
                content=str(row.content_md or ""),
                application_id=None,
                application_code="",
                updated_at=_naive_utc(row.updated_at),
            )
        )
    app_ids = sorted(scope["application_ids"])
    if app_ids:
        pages = (
            db.query(WikiPage)
            .filter(WikiPage.app_id.in_(app_ids))
            .order_by(WikiPage.id.asc())
            .all()
        )
        for raw_row in pages:
            row = raw_row
            app_row = app_map.get(int(row.app_id))
            docs.append(
                _KnowledgeDoc(
                    source="wiki_page",
                    id=int(row.id),
                    title=str(row.title or ""),
                    category=str(row.category or "").lower(),
                    tags=[],
                    summary="",
                    content=str(row.content_md or ""),
                    application_id=int(row.app_id),
                    application_code=str(app_row.code) if app_row is not None else "",
                    updated_at=_naive_utc(row.updated_at),
                )
            )
    return docs


def _scope_matches(doc: _KnowledgeDoc, scope: dict[str, Any]) -> list[str]:
    matches: list[str] = []
    app_ids: set[int] = scope["application_ids"]
    if doc.application_id is not None and doc.application_id in app_ids:
        label = f"application:{doc.application_code or doc.application_id}"
        matches.append(label)
    normalized_aliases = {alias.lower(): alias for alias in scope["aliases"]}
    for tag in doc.tags:
        key = tag.strip().lower()
        if key in normalized_aliases and normalized_aliases[key] not in matches:
            matches.append(normalized_aliases[key])
    for alias in _matched_aliases(doc.metadata_text, scope["aliases"]):
        if alias not in matches:
            matches.append(alias)
    return matches


def _excerpt(text: str, limit: int = 280) -> str:
    compact = re.sub(r"\s+", " ", text or "").strip()
    if len(compact) <= limit:
        return compact
    return compact[: limit - 1] + "…"


def _serialize_knowledge_doc(
    doc: _KnowledgeDoc,
    *,
    score: float,
    lexical_score: float,
    matched_terms: list[str],
    scope_matches: list[str],
    reason: str,
) -> dict[str, Any]:
    return {
        "source": doc.source,
        "id": doc.id,
        "title": doc.title,
        "category": doc.category,
        "tags": doc.tags,
        "application_id": doc.application_id,
        "application_code": doc.application_code,
        "summary": doc.summary,
        "excerpt": _excerpt(doc.content or doc.summary),
        "updated_at": utc_iso_z(doc.updated_at),
        "similarity_score": round(score, 4),
        "lexical_score": round(lexical_score, 4),
        "matched_terms": matched_terms,
        "scope_matches": scope_matches,
        "reason": reason,
    }


def _rank_knowledge(
    incident: Any, db: Session, scope: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    docs = _knowledge_docs(db, incident, scope)
    query_parts = [
        str(incident.title or ""),
        str(incident.title or ""),
        str(incident.title or ""),
        str(incident.summary or ""),
    ]
    for alias in scope["aliases"]:
        query_parts.extend([alias, alias, alias])
    query_text = "\n".join(query_parts)
    ranked = _rank_documents(query_text, docs)
    scope_cache = [_scope_matches(doc, scope) for doc in docs]

    similar_rows: list[tuple[float, int, _KnowledgeDoc, dict[str, Any]]] = []
    runbook_rows: list[tuple[float, int, _KnowledgeDoc, dict[str, Any]]] = []
    for index, doc in enumerate(docs):
        lexical, terms = ranked[index] if index < len(ranked) else (0.0, [])
        matched_scope = scope_cache[index]
        if lexical >= _SIMILAR_MIN_LEXICAL or (matched_scope and lexical > 0):
            score = min(1.0, lexical + (0.1 if matched_scope else 0.0))
            reason = "事件原文与历史文档关键词相似" + (
                f"，且命中范围：{', '.join(matched_scope[:3])}" if matched_scope else ""
            )
            item = _serialize_knowledge_doc(
                doc,
                score=score,
                lexical_score=lexical,
                matched_terms=terms,
                scope_matches=matched_scope,
                reason=reason,
            )
            similar_rows.append((score, index, doc, item))
        if doc.category == "runbook" and (matched_scope or lexical >= _RUNBOOK_MIN_LEXICAL):
            score = min(1.0, lexical + (0.25 if matched_scope else 0.0))
            if matched_scope:
                reason = f"同应用/同集群范围命中：{', '.join(matched_scope[:3])}"
                if terms:
                    reason += f"；并有关键词：{', '.join(terms[:5])}"
            else:
                reason = f"事件原文与 Runbook 关键词相似：{', '.join(terms[:5])}"
            item = _serialize_knowledge_doc(
                doc,
                score=score,
                lexical_score=lexical,
                matched_terms=terms,
                scope_matches=matched_scope,
                reason=reason,
            )
            runbook_rows.append((score, index, doc, item))

    similar_rows.sort(key=lambda entry: (-entry[0], entry[1]))
    runbook_rows.sort(key=lambda entry: (-entry[0], entry[1]))
    similar = [entry[3] for entry in similar_rows[:_SIMILAR_LIMIT]]
    runbooks = [entry[3] for entry in runbook_rows[:_RUNBOOK_LIMIT]]
    return similar, runbooks


def build_aiops_context(db: Session, incident: ObsIncident) -> dict[str, Any]:
    """Assemble local AIOps context for an existing ObsIncident ORM row."""
    incident_time = _naive_utc(incident.created_at)
    if incident_time is None:
        raise ValueError("故障事件缺少发生时间 created_at，无法计算前 2 小时关联窗口")
    window_start = incident_time - timedelta(minutes=WINDOW_MINUTES)
    window_end = incident_time
    scope = _resolve_scope(db, incident)
    changes = _find_related_changes(db, scope, window_start, window_end)
    releases = _find_related_releases(db, scope, window_start, window_end)
    similar_wiki, runbooks = _rank_knowledge(incident, db, scope)
    notes: list[str] = [
        "关联时间窗口以 ObsIncident.created_at 为故障发生基准，取 [created_at-120分钟, created_at]，边界包含。",
        "范围由 systems_json 及告警规则 target 识别应用/集群/主机，"
        "并通过 CMDB 应用-主机-集群绑定关系扩展；未做模糊猜测。",
        "Wiki 与 Runbook 检索使用本地 TF-IDF 余弦相似度与范围命中规则，不调用外部模型或网络。",
    ]
    if not scope["aliases"] and not (incident.title or "").strip() and not (incident.summary or "").strip():
        notes.append("事件未提供系统范围及可检索的标题/摘要，关联结果保持为空。")
    elif not scope["applications"] and not scope["clusters"] and not scope["hostnames"]:
        notes.append(
            "CMDB 未解析到对应应用/集群/主机范围；变更与发布仅按事件系统标识精确匹配文本，"
            "知识库按事件原文检索。"
        )
    if not changes:
        notes.append("窗口内未找到同应用或同集群的变更单（CR）。")
    if not releases:
        notes.append("窗口内未找到同应用或同集群的流水线发布/部署记录。")
    if not similar_wiki:
        notes.append("知识库未命中相似历史故障或应急文档（无匹配时返回空数组）。")
    if not runbooks:
        notes.append("知识库未命中相关处置 Runbook（无匹配时返回空数组）。")
    release_counts: dict[str, int] = {}
    for item in releases:
        release_counts[item["source"]] = release_counts.get(item["source"], 0) + 1
    return {
        "generated_at": utc_iso_z(datetime.now(UTC).replace(tzinfo=None)),
        "read_only": True,
        "incident": {
            "id": int(incident.id),
            "code": incident.code,
            "title": incident.title,
            "severity": incident.severity,
            "status": incident.status,
            "summary": incident.summary or "",
            "commander": incident.commander or "",
            "owner": incident.owner or "",
            "systems": [str(item) for item in _loads_list(incident.systems_json)],
            "created_at": utc_iso_z(incident_time),
            "updated_at": utc_iso_z(_naive_utc(incident.updated_at)),
            "resolved_at": utc_iso_z(_naive_utc(incident.resolved_at)),
        },
        "scope": _serialize_scope(scope),
        "window": {
            "basis": "incident.created_at",
            "minutes": WINDOW_MINUTES,
            "start": utc_iso_z(window_start),
            "end": utc_iso_z(window_end),
            "inclusive": True,
        },
        "related_changes": changes,
        "related_releases": releases,
        "similar_wiki": similar_wiki,
        "recommended_runbooks": runbooks,
        "sources": {
            "changes": {
                "model": "ChangeRequest",
                "table": "itsm_change_requests",
                "matched": len(changes),
            },
            "releases": {
                "models": [
                    "PipelineRun",
                    "ReleaseAuditPipeline",
                    "ReleaseDeploymentRun",
                    "ReleaseBatchDeployment",
                ],
                "matched": len(releases),
                "matched_by_source": release_counts,
            },
            "similar_wiki": {
                "models": ["ObsWikiDoc", "WikiPage(affected applications)"],
                "matched": len(similar_wiki),
                "method": "local_tfidf_cosine_plus_scope_overlap",
            },
            "runbooks": {
                "models": ["ObsWikiDoc(category=runbook)", "WikiPage(category=runbook, affected applications)"],
                "matched": len(runbooks),
                "method": "local_tfidf_cosine_plus_scope_overlap",
            },
            "notes": notes,
        },
    }


@router.get("/incidents/{incident_id}/aiops-context")
def get_incident_aiops_context(
    incident_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Return local change/release correlation, similar wiki and runbook recommendations."""
    incident = db.get(ObsIncident, incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail=f"故障事件不存在: incident_id={incident_id}")
    try:
        return build_aiops_context(db, incident)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
