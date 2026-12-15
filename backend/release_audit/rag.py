"""纯 Python 标准库混合检索：BM25 + TF-IDF 余弦 + RRF，带相关性门槛。"""
from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

_CHINESE_STOP = set("的了是在和与及或等就都而也于为对把被上将中")
_EN_RE = re.compile(r"[a-z0-9_]+(?:[./:-][a-z0-9_]+)*")
_ZH_RE = re.compile(r"[\u4e00-\u9fff]+")
_RRF_K = 60
_TOKEN_ALIASES = {"zk": "zookeeper"}


def tokenize(text: str) -> list[str]:
    """中英文混合分词。

    - 英文/配置键按完整 token 保留，自动忽略尾随标点（如 ``Kafka.``、``log.level:``）。
    - 中文按连续片段切分：去停用字后的单字 + 不跨标点/英文的二元组，降低单字噪声。
    """
    if not isinstance(text, str):
        return []
    lowered = text.lower()
    tokens: list[str] = []
    for match in _EN_RE.finditer(lowered):
        token = match.group(0).strip(".:/-")
        if token:
            tokens.append(_TOKEN_ALIASES.get(token, token))
    for segment in _ZH_RE.findall(lowered):
        chars = [ch for ch in segment if ch not in _CHINESE_STOP]
        tokens.extend(chars)
        for index in range(len(segment) - 1):
            bigram = segment[index : index + 2]
            if any(ch in _CHINESE_STOP for ch in bigram):
                continue
            tokens.append(bigram)
    return tokens


class HybridRAGEngine:
    """BM25 + TF-IDF 余弦 + RRF 的轻量混合检索。

    仅使用字/词面匹配，不宣称语义向量；通过强 token（英文词、配置键、中文二元组）
    重叠门槛过滤只共享单字的弱相关文档。
    """

    def __init__(self, db: Any) -> None:
        self.db = db

    def search(self, query: str, top_k: int = 4) -> list[dict[str, Any]]:
        if not isinstance(query, str) or not query.strip() or top_k <= 0:
            return []
        top_k = min(int(top_k), 50)
        docs = self.db.list_knowledge()
        if not docs:
            return []

        # 查询去重，避免同一个词重复出现时放大 BM25 权重。
        q_tokens = list(dict.fromkeys(tokenize(query)))
        if not q_tokens:
            return []
        q_strong = {token for token in q_tokens if len(token) >= 2}
        if not q_strong:
            return []
        # 多 token 查询至少命中两个强 token；避免“完全无关……”仅因“完全”这类
        # 常见二元组偶然命中而返回规范。
        required_overlap = 1 if len(q_strong) <= 1 else 2

        doc_tokens_list = [tokenize(f"{d['title']} {d['category']} {d['content']}") for d in docs]
        n_docs = len(docs)
        avg_dl = sum(len(t) for t in doc_tokens_list) / max(n_docs, 1)

        df: Counter[str] = Counter()
        for tokens in doc_tokens_list:
            for term in set(tokens):
                df[term] += 1

        k1, b = 1.5, 0.75
        bm25_scores: list[tuple[int, float]] = []
        for idx, tokens in enumerate(doc_tokens_list):
            if len(set(tokens) & q_strong) < required_overlap:
                continue
            tf = Counter(tokens)
            dl = len(tokens)
            score = 0.0
            for term in q_tokens:
                if term not in tf:
                    continue
                idf = math.log((n_docs - df[term] + 0.5) / (df[term] + 0.5) + 1.0)
                freq = tf[term]
                score += idf * (freq * (k1 + 1)) / (freq + k1 * (1 - b + b * dl / max(avg_dl, 1)))
            bm25_scores.append((idx, score))

        q_tf = Counter(q_tokens)
        q_vec = {
            term: (count / len(q_tokens)) * (math.log((n_docs + 1) / (df[term] + 1)) + 1.0)
            for term, count in q_tf.items()
        }
        q_norm = math.sqrt(sum(value * value for value in q_vec.values())) or 1.0

        cos_scores: list[tuple[int, float]] = []
        for idx, tokens in enumerate(doc_tokens_list):
            if len(set(tokens) & q_strong) < required_overlap:
                continue
            d_tf = Counter(tokens)
            d_len = max(len(tokens), 1)
            d_vec = {
                term: (count / d_len) * (math.log((n_docs + 1) / (df[term] + 1)) + 1.0)
                for term, count in d_tf.items()
            }
            d_norm = math.sqrt(sum(value * value for value in d_vec.values())) or 1.0
            dot = sum(q_vec[term] * d_vec.get(term, 0.0) for term in q_vec)
            cos_scores.append((idx, dot / (q_norm * d_norm)))

        # 只有正分文档才参与排名；零分文档不能凭默认排序拿到 RRF 名次。
        bm25_map = {idx: score for idx, score in bm25_scores if score > 0}
        cos_map = {idx: score for idx, score in cos_scores if score > 0}
        bm25_rank = {
            idx: rank + 1
            for rank, (idx, _) in enumerate(sorted(bm25_map.items(), key=lambda item: item[1], reverse=True))
        }
        cos_rank = {
            idx: rank + 1
            for rank, (idx, _) in enumerate(sorted(cos_map.items(), key=lambda item: item[1], reverse=True))
        }

        results: list[dict[str, Any]] = []
        for idx, doc in enumerate(docs):
            if idx not in bm25_rank and idx not in cos_rank:
                continue
            rrf_score = 0.0
            if idx in bm25_rank:
                rrf_score += 1.0 / (_RRF_K + bm25_rank[idx])
            if idx in cos_rank:
                rrf_score += 1.0 / (_RRF_K + cos_rank[idx])
            results.append(
                {
                    "id": doc["id"],
                    "title": doc["title"],
                    "category": doc["category"],
                    "content": doc["content"],
                    "bm25_score": round(bm25_map.get(idx, 0.0), 4),
                    "cosine_score": round(cos_map.get(idx, 0.0), 4),
                    "rrf_score": round(rrf_score, 5),
                }
            )
        results.sort(key=lambda item: item["rrf_score"], reverse=True)
        return results[:top_k]
