"""Rank local wiki history and runbooks without network or model dependencies."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

from sqlalchemy.orm import Session

from backend.core.time_utils import utc_iso_z
from backend.models.bank_platform import Application, WikiPage
from backend.models.obs_collab import ObsIncident, ObsWikiDoc
from backend.obs_collab.aiops_common import _loads_list, _matched_aliases, _naive_utc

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
            [
                self.title,
                self.title,
                self.category,
                " ".join(self.tags),
                self.summary,
                self.content[:6000],
            ]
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
