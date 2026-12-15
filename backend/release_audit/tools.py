"""面向对象封装的 Agent 只读校验工具集（BaseTool 继承 + 多态）"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from .rag import HybridRAGEngine


def _require_service_name(kwargs: dict[str, Any]) -> str:
    value = kwargs.get("service_name")
    if not isinstance(value, str) or not value.strip():
        raise ValueError("service_name 必填且必须是非空字符串")
    if len(value.strip()) > 128:
        raise ValueError("service_name 过长")
    return value.strip()


def _optional_release_date(kwargs: dict[str, Any]) -> Any:
    value = kwargs.get("release_date")
    return value.strip() if isinstance(value, str) and value.strip() else None


class BaseTool(ABC):
    """所有审核工具的抽象基类"""

    name: str = ""
    description: str = ""
    parameters: dict[str, Any] = {}

    def to_openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    @abstractmethod
    def execute(self, **kwargs: Any) -> dict[str, Any]:
        raise NotImplementedError


class QueryCmcEtcdTool(BaseTool):
    name = "query_cmc_etcd"
    description = "查询测试环境 CMC / etcd 中指定服务当前实际生效的配置参数（只读）。"
    parameters = {
        "type": "object",
        "properties": {
            "service_name": {"type": "string", "description": "服务名称，例如 payment-core"}
        },
        "required": ["service_name"],
    }

    def __init__(self, db: Any) -> None:
        self.db = db

    def execute(self, **kwargs: Any) -> dict[str, Any]:
        svc = _require_service_name(kwargs)
        release_date = _optional_release_date(kwargs)
        items = self.db.list_assets(
            category="cmc_etcd", service_name=svc, release_date=release_date
        )
        return {
            "source": "CMC/etcd",
            "service_name": svc,
            "release_date": release_date or "",
            "count": len(items),
            "params": {i["item_key"]: {"value": i["item_value"], "status": i["status"]} for i in items},
        }


class QueryMiddlewareTool(BaseTool):
    name = "query_zk_kafka"
    description = "查询测试环境 Zookeeper 注册节点与 Kafka Topic 分区/副本配置（只读）。"
    parameters = {
        "type": "object",
        "properties": {
            "service_name": {"type": "string", "description": "服务名称，例如 payment-core"}
        },
        "required": ["service_name"],
    }

    def __init__(self, db: Any) -> None:
        self.db = db

    def execute(self, **kwargs: Any) -> dict[str, Any]:
        svc = _require_service_name(kwargs)
        release_date = _optional_release_date(kwargs)
        zk_items = self.db.list_assets(category="zk", service_name=svc, release_date=release_date)
        kafka_items = self.db.list_assets(category="kafka", service_name=svc, release_date=release_date)
        return {
            "source": "ZK & Kafka",
            "service_name": svc,
            "release_date": release_date or "",
            "zk": {i["item_key"]: {"value": i["item_value"], "status": i["status"]} for i in zk_items},
            "kafka": {i["item_key"]: {"value": i["item_value"], "status": i["status"]} for i in kafka_items},
        }


class QueryStorageTool(BaseTool):
    name = "query_nos_nas"
    description = "查询测试环境 NOS 对象存储 Bucket ACL 权限与 NAS 共享挂载路径（只读）。"
    parameters = {
        "type": "object",
        "properties": {
            "service_name": {"type": "string", "description": "服务名称，例如 payment-core"}
        },
        "required": ["service_name"],
    }

    def __init__(self, db: Any) -> None:
        self.db = db

    def execute(self, **kwargs: Any) -> dict[str, Any]:
        svc = _require_service_name(kwargs)
        release_date = _optional_release_date(kwargs)
        nos_items = self.db.list_assets(category="nos", service_name=svc, release_date=release_date)
        nas_items = self.db.list_assets(category="nas", service_name=svc, release_date=release_date)
        return {
            "source": "NOS & NAS",
            "service_name": svc,
            "release_date": release_date or "",
            "nos": {i["item_key"]: {"value": i["item_value"], "status": i["status"]} for i in nos_items},
            "nas": {i["item_key"]: {"value": i["item_value"], "status": i["status"]} for i in nas_items},
        }


class QueryNetworkLbTool(BaseTool):
    name = "query_slb_f5_domain"
    description = "查询测试环境 SLB、F5 负载均衡 Pool 状态与对应域名解析配置（只读）。"
    parameters = {
        "type": "object",
        "properties": {
            "service_name": {"type": "string", "description": "服务名称，例如 payment-core"}
        },
        "required": ["service_name"],
    }

    def __init__(self, db: Any) -> None:
        self.db = db

    def execute(self, **kwargs: Any) -> dict[str, Any]:
        svc = _require_service_name(kwargs)
        release_date = _optional_release_date(kwargs)
        slb_items = self.db.list_assets(category="slb", service_name=svc, release_date=release_date)
        f5_items = self.db.list_assets(category="f5", service_name=svc, release_date=release_date)
        domain_items = self.db.list_assets(category="domain", service_name=svc, release_date=release_date)
        return {
            "source": "SLB / F5 / Domain",
            "service_name": svc,
            "release_date": release_date or "",
            "slb": {i["item_key"]: {"value": i["item_value"], "status": i["status"]} for i in slb_items},
            "f5": {i["item_key"]: {"value": i["item_value"], "status": i["status"]} for i in f5_items},
            "domain": {i["item_key"]: {"value": i["item_value"], "status": i["status"]} for i in domain_items},
        }


class RagPolicySearchTool(BaseTool):
    name = "search_release_policy"
    description = "检索本地 RAG 发布变更规范与安全红线知识库（BM25 + 向量混合检索）。"
    parameters = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "需要核对的规范关键词，如 log.level DEBUG 或 Kafka 分区"}
        },
        "required": ["query"],
    }

    def __init__(self, rag: HybridRAGEngine) -> None:
        self.rag = rag

    def execute(self, **kwargs: Any) -> dict[str, Any]:
        query = kwargs.get("query", "")
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query 必填且必须是非空字符串")
        hits = self.rag.search(query, top_k=4)
        return {"query": query, "hit_count": len(hits), "rules": hits}


class ToolRegistry:
    """工具注册中心，负责管理 Schema 与统一多态调度"""

    def __init__(self, db: Any, rag: HybridRAGEngine) -> None:
        tools: list[BaseTool] = [
            QueryCmcEtcdTool(db),
            QueryMiddlewareTool(db),
            QueryStorageTool(db),
            QueryNetworkLbTool(db),
            RagPolicySearchTool(rag),
        ]
        self._tools: dict[str, BaseTool] = {t.name: t for t in tools}

    def get_schemas(self) -> list[dict[str, Any]]:
        return [t.to_openai_schema() for t in self._tools.values()]

    def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        tool = self._tools.get(name)
        if not tool:
            return {"error": f"未知工具: {name}"}
        try:
            return tool.execute(**arguments)
        except Exception as e:
            return {"error": f"工具 {name} 执行异常: {e}"}
