"""Assemble the stable AIOps incident-context DTO from correlation and ranking results."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from backend.core.time_utils import utc_iso_z
from backend.models.obs_collab import ObsIncident
from backend.obs_collab.aiops_common import _loads_list, _naive_utc
from backend.obs_collab.aiops_correlation import (
    _find_related_changes,
    _find_related_releases,
    _resolve_scope,
    _serialize_scope,
)
from backend.obs_collab.aiops_ranking import _rank_knowledge

WINDOW_MINUTES = 120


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
    if (
        not scope["aliases"]
        and not (incident.title or "").strip()
        and not (incident.summary or "").strip()
    ):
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
                "models": [
                    "ObsWikiDoc(category=runbook)",
                    "WikiPage(category=runbook, affected applications)",
                ],
                "matched": len(runbooks),
                "method": "local_tfidf_cosine_plus_scope_overlap",
            },
            "notes": notes,
        },
    }
