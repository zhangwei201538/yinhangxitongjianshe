"""D-88 master-data registry tests against real temporary SQLite databases."""

from __future__ import annotations

import json
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any, Iterator, Optional

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateTable, UniqueConstraint

from backend.core.correlation import install_correlation_middleware
from backend.core.security import hash_password, issue_user_token
from backend.core.token_service import new_session_id
from backend.master_data import service as master_service
from backend.master_data.models import MasterOrganization, MasterServiceCatalog, MasterVendor
from backend.master_data.router import router as master_data_router
from backend.master_data.service import (
    MasterHierarchyError,
    MasterInactiveReferenceError,
    MasterNotFoundError,
    MasterReferenceError,
    MasterValidationError,
)
from backend.models.models import AuditLog, User
from backend.services.audit_service import verify_audit_chain

API = "/api/v1/master-data"
PASSWORD = "MasterData-Pass123!"
_PASSWORD_HASH = hash_password(PASSWORD)
# Each test's ``api`` fixture already owns a brand-new temp SQLite file via
# ``isolated_api_factory``; opt out of the unrelated per-test legacy demo seed.
pytestmark = pytest.mark.shared_database


@pytest.fixture
def api(isolated_api_factory):
    app_obj, session_local = isolated_api_factory(master_data_router)
    install_correlation_middleware(app_obj)
    db = session_local()
    tokens: dict[str, dict[str, str]] = {}
    try:
        for key, username, role in (
            ("admin", "md_admin", "admin"),
            ("operator", "md_operator", "operator"),
            ("viewer", "md_viewer", "viewer"),
            ("auditor", "md_auditor", "auditor"),
        ):
            user = User(
                username=username,
                password_hash=_PASSWORD_HASH,
                full_name=f"测试{role}",
                role=role,
                email=f"{username}@bank.local",
                is_active=True,
            )
            db.add(user)
            db.flush()
            tokens[key] = {"Authorization": f"Bearer {issue_user_token(user, new_session_id())}"}
        db.commit()
    finally:
        db.close()
    with TestClient(app_obj) as client:
        yield SimpleNamespace(
            client=client,
            session_local=session_local,
            admin=tokens["admin"],
            operator=tokens["operator"],
            viewer=tokens["viewer"],
            auditor=tokens["auditor"],
        )


@contextmanager
def _session(api: SimpleNamespace) -> Iterator[Session]:
    db = api.session_local()
    try:
        yield db
    finally:
        db.close()


def _headers(auth: dict[str, str], correlation_id: Optional[str] = None) -> dict[str, str]:
    headers = dict(auth)
    if correlation_id is not None:
        headers["X-Correlation-ID"] = correlation_id
    return headers


def _create_org(
    api: SimpleNamespace,
    code: str = "ORG-ROOT-01",
    *,
    actor: str = "operator",
    name: str = "总部组织",
    correlation_id: Optional[str] = None,
    expect: int = 201,
    **overrides: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"code": code, "name": name, **overrides}
    response = api.client.post(
        f"{API}/organizations",
        headers=_headers(getattr(api, actor), correlation_id),
        json=payload,
    )
    assert response.status_code == expect, response.text
    return response.json()


def _create_vendor(
    api: SimpleNamespace,
    code: str = "VND-ACME-01",
    *,
    actor: str = "operator",
    name: str = "Acme 供应商",
    correlation_id: Optional[str] = None,
    expect: int = 201,
    **overrides: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"code": code, "name": name, **overrides}
    response = api.client.post(
        f"{API}/vendors",
        headers=_headers(getattr(api, actor), correlation_id),
        json=payload,
    )
    assert response.status_code == expect, response.text
    return response.json()


def _create_service(
    api: SimpleNamespace,
    code: str,
    owning_org_id: int,
    vendor_id: int,
    *,
    actor: str = "operator",
    name: str = "支付核心服务",
    correlation_id: Optional[str] = None,
    expect: int = 201,
    **overrides: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "code": code,
        "name": name,
        "owning_org_id": owning_org_id,
        "vendor_id": vendor_id,
        **overrides,
    }
    response = api.client.post(
        f"{API}/service-catalog",
        headers=_headers(getattr(api, actor), correlation_id),
        json=payload,
    )
    assert response.status_code == expect, response.text
    return response.json()


def _audit_rows(api: SimpleNamespace, module: str = "MASTER_DATA") -> list[AuditLog]:
    with _session(api) as db:
        return list(db.query(AuditLog).filter(AuditLog.module == module).order_by(AuditLog.id.asc()).all())


# --------------------------------------------------------------------------- schema and defaults


def test_orm_schema_constraints_route_contract_and_default_zero_data(api):
    assert master_data_router.prefix == "/master-data"
    methods_by_path: dict[str, set[str]] = {}
    for route in master_data_router.routes:
        methods_by_path.setdefault(route.path, set()).update(route.methods)
    actual_routes = {(path, tuple(sorted(methods))) for path, methods in methods_by_path.items()}
    assert actual_routes == {
        ("/master-data/organizations", ("GET", "POST")),
        ("/master-data/organizations/{organization_id}", ("GET", "PATCH")),
        ("/master-data/vendors", ("GET", "POST")),
        ("/master-data/vendors/{vendor_id}", ("GET", "PATCH")),
        ("/master-data/service-catalog", ("GET", "POST")),
        ("/master-data/service-catalog/{service_id}", ("GET", "PATCH")),
    }

    assert set(MasterOrganization.__table__.columns.keys()) == {
        "id",
        "code",
        "name",
        "parent_id",
        "status",
        "owner",
        "description",
        "created_by",
        "created_at",
        "updated_at",
    }
    assert set(MasterVendor.__table__.columns.keys()) == {
        "id",
        "code",
        "name",
        "status",
        "risk_level",
        "contact_ref",
        "description",
        "created_by",
        "created_at",
        "updated_at",
    }
    assert set(MasterServiceCatalog.__table__.columns.keys()) == {
        "id",
        "code",
        "name",
        "description",
        "criticality",
        "status",
        "owning_org_id",
        "vendor_id",
        "owner_username",
        "created_by",
        "created_at",
        "updated_at",
    }

    for model in (MasterOrganization, MasterVendor, MasterServiceCatalog):
        table = model.__table__
        unique_sets = {
            tuple(column.name for column in constraint.columns)
            for constraint in table.constraints
            if isinstance(constraint, UniqueConstraint)
        }
        assert ("code",) in unique_sets

    org_table = MasterOrganization.__table__
    org_parent_fk = next(iter(org_table.foreign_keys))
    assert org_parent_fk.parent.name == "parent_id"
    assert org_parent_fk.column.table.name == "master_organizations"
    assert org_parent_fk.column.name == "id"
    assert org_parent_fk.ondelete == "RESTRICT"
    assert org_table.c.parent_id.nullable is True

    service_table = MasterServiceCatalog.__table__
    service_fks = {fk.parent.name: fk for fk in service_table.foreign_keys}
    assert set(service_fks) == {"owning_org_id", "vendor_id"}
    assert service_fks["owning_org_id"].column.table.name == "master_organizations"
    assert service_fks["owning_org_id"].column.name == "id"
    assert service_fks["owning_org_id"].ondelete == "RESTRICT"
    assert service_table.c.owning_org_id.nullable is False
    assert service_fks["vendor_id"].column.table.name == "master_vendors"
    assert service_fks["vendor_id"].column.name == "id"
    assert service_fks["vendor_id"].ondelete == "RESTRICT"
    assert service_table.c.vendor_id.nullable is False

    # Models stay portable across both supported SQL dialects.
    for dialect in (sqlite.dialect(), postgresql.dialect()):
        for model in (MasterOrganization, MasterVendor, MasterServiceCatalog):
            ddl = str(CreateTable(model.__table__).compile(dialect=dialect))
            assert f"CREATE TABLE {model.__tablename__}" in ddl

    # No seeding or implicit rows: a fresh migrated database starts empty.
    with _session(api) as db:
        assert db.query(MasterOrganization).count() == 0
        assert db.query(MasterVendor).count() == 0
        assert db.query(MasterServiceCatalog).count() == 0

    for path in ("/organizations", "/vendors", "/service-catalog"):
        response = api.client.get(f"{API}{path}", headers=api.viewer)
        assert response.status_code == 200, response.text
        assert response.json() == {"items": [], "total": 0, "page": 1, "page_size": 50}


# --------------------------------------------------------------------------- CRUD and filters


def test_organization_crud_normalization_filters_pagination_and_soft_status(api):
    root = _create_org(
        api,
        "  org-root-01  ",
        name="  总部组织  ",
        owner=" 运营管理部 ",
        description=" 核心主数据 ",
    )
    assert root["id"] >= 1
    assert root["code"] == "ORG-ROOT-01"
    assert root["name"] == "总部组织"
    assert root["owner"] == "运营管理部"
    assert root["description"] == "核心主数据"
    assert root["parent_id"] is None
    assert root["status"] == "active"
    assert root["created_by"] == "md_operator"
    assert root["created_at"].endswith("Z")
    assert root["updated_at"].endswith("Z")

    child = _create_org(
        api,
        "org.child_02",
        name="支付清算子组织",
        parent_id=root["id"],
        status="inactive",
        description="",
    )
    assert child["code"] == "ORG.CHILD_02"
    assert child["parent_id"] == root["id"]
    assert child["status"] == "inactive"
    assert child["created_by"] == "md_operator"

    active = _create_org(api, "ORG-ACTIVE-03", name="活跃组织", owner="科技部")

    listed = api.client.get(f"{API}/organizations", headers=api.viewer)
    assert listed.status_code == 200
    body = listed.json()
    assert body["total"] == 3
    assert [item["id"] for item in body["items"]] == [root["id"], child["id"], active["id"]]
    assert body["page"] == 1 and body["page_size"] == 50

    active_items = api.client.get(f"{API}/organizations", headers=api.viewer, params={"status": "active"}).json()
    assert active_items["total"] == 2
    assert {item["id"] for item in active_items["items"]} == {root["id"], active["id"]}

    inactive_items = api.client.get(f"{API}/organizations", headers=api.viewer, params={"status": "inactive"}).json()
    assert inactive_items["total"] == 1
    assert inactive_items["items"][0]["id"] == child["id"]

    child_items = api.client.get(f"{API}/organizations", headers=api.viewer, params={"parent_id": root["id"]}).json()
    assert [item["id"] for item in child_items["items"]] == [child["id"]]

    searched = api.client.get(f"{API}/organizations", headers=api.viewer, params={"q": "支付清算"}).json()
    assert [item["id"] for item in searched["items"]] == [child["id"]]

    page_one = api.client.get(
        f"{API}/organizations",
        headers=api.viewer,
        params={"page": 1, "page_size": 1},
    ).json()
    assert page_one["total"] == 3
    assert page_one["page"] == 1 and page_one["page_size"] == 1
    assert [item["id"] for item in page_one["items"]] == [root["id"]]
    page_three = api.client.get(
        f"{API}/organizations",
        headers=api.viewer,
        params={"page": 3, "page_size": 1},
    ).json()
    assert [item["id"] for item in page_three["items"]] == [active["id"]]
    page_four = api.client.get(
        f"{API}/organizations",
        headers=api.viewer,
        params={"page": 4, "page_size": 1},
    ).json()
    assert page_four["items"] == [] and page_four["total"] == 3

    detail = api.client.get(f"{API}/organizations/{child['id']}", headers=api.viewer)
    assert detail.status_code == 200
    assert detail.json() == child

    updated_resp = api.client.patch(
        f"{API}/organizations/{child['id']}",
        headers=_headers(api.admin, "md-org-crud-patch"),
        json={
            "name": " 支付平台部 ",
            "owner": "平台工程部",
            "description": "职责调整",
            "status": "active",
            "parent_id": None,
        },
    )
    assert updated_resp.status_code == 200, updated_resp.text
    updated = updated_resp.json()
    assert updated["id"] == child["id"]
    assert updated["code"] == child["code"]
    assert updated["name"] == "支付平台部"
    assert updated["owner"] == "平台工程部"
    assert updated["description"] == "职责调整"
    assert updated["status"] == "active"
    assert updated["parent_id"] is None
    assert updated["created_by"] == "md_operator"
    assert updated["created_at"] == child["created_at"]
    assert updated["updated_at"] >= child["updated_at"]

    refreshed = api.client.get(f"{API}/organizations/{child['id']}", headers=api.viewer).json()
    assert refreshed == updated
    assert api.client.get(f"{API}/organizations", headers=api.viewer).json()["total"] == 3

    # Retiring an organization keeps the stable ID and row; it is not a delete.
    deactivated_resp = api.client.patch(
        f"{API}/organizations/{root['id']}",
        headers=_headers(api.operator, "md-org-crud-deactivate"),
        json={"status": "inactive"},
    )
    assert deactivated_resp.status_code == 200
    deactivated = deactivated_resp.json()
    assert deactivated["status"] == "inactive"
    assert deactivated["id"] == root["id"]
    assert api.client.get(f"{API}/organizations/{root['id']}", headers=api.viewer).status_code == 200
    assert api.client.get(f"{API}/organizations", headers=api.viewer).json()["total"] == 3


def test_vendor_and_service_catalog_crud_filters_pagination_and_references(api):
    org_one = _create_org(api, "ORG-PAY-01", name="支付组织")
    org_two = _create_org(api, "ORG-RISK-02", name="风控组织")

    vendor_one = _create_vendor(
        api,
        "  vnd-acme_01 ",
        name="Acme 供应商",
        risk_level="high",
        contact_ref="crm:vendor:42",
        description="核心清算供应商",
    )
    assert vendor_one["code"] == "VND-ACME_01"
    assert vendor_one["status"] == "active"
    assert vendor_one["risk_level"] == "high"
    assert vendor_one["contact_ref"] == "crm:vendor:42"
    assert vendor_one["created_by"] == "md_operator"
    assert vendor_one["created_at"].endswith("Z")

    vendor_two = _create_vendor(
        api,
        "VND-GLOBEX-02",
        name="Globex 供应商",
        status="inactive",
        risk_level="critical",
    )
    assert vendor_two["status"] == "inactive"
    assert vendor_two["risk_level"] == "critical"
    assert vendor_two["contact_ref"] == ""

    service_one = _create_service(
        api,
        "svc-pay-core",
        org_one["id"],
        vendor_one["id"],
        name="支付核心服务",
        description="实时支付清算",
        criticality="critical",
        owner_username="alice",
    )
    assert service_one["code"] == "SVC-PAY-CORE"
    assert service_one["status"] == "active"
    assert service_one["criticality"] == "critical"
    assert service_one["owning_org_id"] == org_one["id"]
    assert service_one["vendor_id"] == vendor_one["id"]
    assert service_one["owner_username"] == "alice"
    assert service_one["created_by"] == "md_operator"
    assert service_one["created_at"].endswith("Z")

    service_two = _create_service(
        api,
        "svc-risk-02",
        org_two["id"],
        vendor_two["id"],
        name="风控规则服务",
        status="inactive",
        criticality="low",
        owner_username="bob",
        actor="admin",
    )
    assert service_two["created_by"] == "md_admin"

    default_vendor = _create_vendor(api, "VND-DEFAULT-03", name="默认风险供应商")
    assert default_vendor["risk_level"] == "medium"
    assert default_vendor["status"] == "active"

    vendors_by_status = api.client.get(f"{API}/vendors", headers=api.viewer, params={"status": "active"}).json()
    assert vendors_by_status["total"] == 2
    assert {item["id"] for item in vendors_by_status["items"]} == {
        vendor_one["id"],
        default_vendor["id"],
    }
    vendors_critical = api.client.get(f"{API}/vendors", headers=api.viewer, params={"risk_level": "critical"}).json()
    assert [item["id"] for item in vendors_critical["items"]] == [vendor_two["id"]]
    vendors_search = api.client.get(f"{API}/vendors", headers=api.viewer, params={"q": "acme"}).json()
    assert [item["id"] for item in vendors_search["items"]] == [vendor_one["id"]]
    vendors_page = api.client.get(f"{API}/vendors", headers=api.viewer, params={"page": 2, "page_size": 2}).json()
    assert vendors_page["total"] == 3
    assert [item["id"] for item in vendors_page["items"]] == [default_vendor["id"]]

    all_services = api.client.get(f"{API}/service-catalog", headers=api.viewer).json()
    assert all_services["total"] == 2
    assert [item["id"] for item in all_services["items"]] == [service_one["id"], service_two["id"]]

    filter_cases = [
        ({"criticality": "critical"}, [service_one["id"]]),
        ({"owning_org_id": org_one["id"]}, [service_one["id"]]),
        ({"vendor_id": vendor_one["id"]}, [service_one["id"]]),
        ({"owner_username": "alice"}, [service_one["id"]]),
        ({"status": "inactive"}, [service_two["id"]]),
        ({"q": "核心服务"}, [service_one["id"]]),
    ]
    for params, expected_ids in filter_cases:
        response = api.client.get(f"{API}/service-catalog", headers=api.viewer, params=params)
        assert response.status_code == 200, response.text
        assert [item["id"] for item in response.json()["items"]] == expected_ids
    service_page = api.client.get(
        f"{API}/service-catalog", headers=api.viewer, params={"page": 2, "page_size": 1}
    ).json()
    assert service_page["total"] == 2
    assert [item["id"] for item in service_page["items"]] == [service_two["id"]]

    vendor_patch = api.client.patch(
        f"{API}/vendors/{vendor_one['id']}",
        headers=_headers(api.admin, "md-vendor-patch"),
        json={
            "name": "Acme 新名称",
            "status": "inactive",
            "risk_level": "low",
            "contact_ref": "crm:vendor:new",
            "description": "",
        },
    )
    assert vendor_patch.status_code == 200, vendor_patch.text
    vendor_updated = vendor_patch.json()
    assert vendor_updated["id"] == vendor_one["id"]
    assert vendor_updated["code"] == vendor_one["code"]
    assert vendor_updated["name"] == "Acme 新名称"
    assert vendor_updated["status"] == "inactive"
    assert vendor_updated["risk_level"] == "low"
    assert vendor_updated["contact_ref"] == "crm:vendor:new"
    assert vendor_updated["description"] == ""
    assert vendor_updated["created_by"] == "md_operator"

    service_patch = api.client.patch(
        f"{API}/service-catalog/{service_one['id']}",
        headers=_headers(api.operator, "md-service-patch"),
        json={
            "name": "支付网关服务",
            "description": "范围调整",
            "criticality": "low",
            "status": "inactive",
            "owning_org_id": org_two["id"],
            "vendor_id": vendor_two["id"],
            "owner_username": "bob",
        },
    )
    assert service_patch.status_code == 200, service_patch.text
    service_updated = service_patch.json()
    assert service_updated["id"] == service_one["id"]
    assert service_updated["code"] == service_one["code"]
    assert service_updated["name"] == "支付网关服务"
    assert service_updated["description"] == "范围调整"
    assert service_updated["criticality"] == "low"
    assert service_updated["status"] == "inactive"
    assert service_updated["owning_org_id"] == org_two["id"]
    assert service_updated["vendor_id"] == vendor_two["id"]
    assert service_updated["owner_username"] == "bob"
    assert service_updated["created_by"] == "md_operator"

    assert api.client.get(f"{API}/vendors/{vendor_one['id']}", headers=api.viewer).json() == vendor_updated
    assert api.client.get(f"{API}/service-catalog/{service_one['id']}", headers=api.viewer).json() == service_updated
    with _session(api) as db:
        stored_vendor = db.get(MasterVendor, vendor_one["id"])
        stored_service = db.get(MasterServiceCatalog, service_one["id"])
        assert stored_vendor is not None and stored_vendor.risk_level == "low"
        assert stored_service is not None
        assert (stored_service.owning_org_id, stored_service.vendor_id) == (
            org_two["id"],
            vendor_two["id"],
        )


# --------------------------------------------------------------------------- uniqueness


def test_unique_code_conflicts_return_409_without_partial_writes(api):
    org_one = _create_org(api, "ORG-DUP-ONE", name="组织一")
    org_two = _create_org(api, "ORG-DUP-TWO", name="组织二")
    _create_org(api, "  org-dup-one ", name="重复组织", expect=409)

    conflict_patch = api.client.patch(
        f"{API}/organizations/{org_two['id']}",
        headers=_headers(api.operator, "md-org-code-conflict"),
        json={"code": " org-dup-one ", "name": "不应部分生效"},
    )
    assert conflict_patch.status_code == 409, conflict_patch.text
    org_two_after = api.client.get(f"{API}/organizations/{org_two['id']}", headers=api.viewer).json()
    assert org_two_after["code"] == "ORG-DUP-TWO"
    assert org_two_after["name"] == "组织二"

    vendor_one = _create_vendor(api, "VND-DUP-ONE")
    vendor_two = _create_vendor(api, "VND-DUP-TWO")
    _create_vendor(api, "vnd-dup-one", expect=409)
    vendor_conflict = api.client.patch(
        f"{API}/vendors/{vendor_two['id']}",
        headers=_headers(api.operator, "md-vendor-code-conflict"),
        json={"code": "VND-DUP-ONE", "status": "inactive"},
    )
    assert vendor_conflict.status_code == 409, vendor_conflict.text
    vendor_two_after = api.client.get(f"{API}/vendors/{vendor_two['id']}", headers=api.viewer).json()
    assert vendor_two_after["code"] == "VND-DUP-TWO"
    assert vendor_two_after["status"] == "active"

    service_one = _create_service(api, "SVC-DUP-ONE", org_one["id"], vendor_one["id"])
    service_two = _create_service(api, "SVC-DUP-TWO", org_two["id"], vendor_two["id"])
    _create_service(api, "svc-dup-one", org_one["id"], vendor_one["id"], expect=409)
    service_conflict = api.client.patch(
        f"{API}/service-catalog/{service_two['id']}",
        headers=_headers(api.operator, "md-service-code-conflict"),
        json={"code": " svc-dup-one ", "criticality": "high"},
    )
    assert service_conflict.status_code == 409, service_conflict.text
    service_two_after = api.client.get(f"{API}/service-catalog/{service_two['id']}", headers=api.viewer).json()
    assert service_two_after["code"] == "SVC-DUP-TWO"
    assert service_two_after["criticality"] == "medium"

    with _session(api) as db:
        assert db.query(MasterOrganization).count() == 2
        assert db.query(MasterVendor).count() == 2
        assert db.query(MasterServiceCatalog).count() == 2
        assert db.get(MasterServiceCatalog, service_one["id"]).code == "SVC-DUP-ONE"
    # Failed conflicts do not create successful business audit rows.
    assert len(_audit_rows(api)) == 6


# --------------------------------------------------------------------------- permissions


def test_permissions_anonymous_401_viewer_and_auditor_write_403(api):
    org = _create_org(api, "ORG-AUTH-01")
    vendor = _create_vendor(api, "VND-AUTH-01")
    service = _create_service(api, "SVC-AUTH-01", org["id"], vendor["id"])

    with _session(api) as db:
        before_counts = (
            db.query(MasterOrganization).count(),
            db.query(MasterVendor).count(),
            db.query(MasterServiceCatalog).count(),
        )

    anonymous_requests = [
        ("get", "/organizations", None),
        ("get", "/vendors", None),
        ("get", "/service-catalog", None),
        ("get", f"/organizations/{org['id']}", None),
        ("get", f"/vendors/{vendor['id']}", None),
        ("get", f"/service-catalog/{service['id']}", None),
        ("post", "/organizations", {"code": "ORG-ANON", "name": "匿名"}),
        ("post", "/vendors", {"code": "VND-ANON", "name": "匿名"}),
        (
            "post",
            "/service-catalog",
            {"code": "SVC-ANON", "name": "匿名", "owning_org_id": org["id"], "vendor_id": vendor["id"]},
        ),
    ]
    for method, path, payload in anonymous_requests:
        kwargs = {} if payload is None else {"json": payload}
        response = getattr(api.client, method)(f"{API}{path}", **kwargs)
        assert response.status_code == 401, (method, path, response.text)

    for path in ("/organizations", "/vendors", "/service-catalog"):
        assert api.client.get(f"{API}{path}", headers=api.viewer).status_code == 200
        assert api.client.get(f"{API}{path}", headers=api.auditor).status_code == 200

    viewer_headers = _headers(api.viewer, "md-viewer-denied")
    viewer_writes = [
        ("post", "/organizations", {"code": "ORG-VIEWER", "name": "越权"}),
        ("post", "/vendors", {"code": "VND-VIEWER", "name": "越权"}),
        (
            "post",
            "/service-catalog",
            {"code": "SVC-VIEWER", "name": "越权", "owning_org_id": org["id"], "vendor_id": vendor["id"]},
        ),
        ("patch", f"/organizations/{org['id']}", {"status": "inactive"}),
        ("patch", f"/vendors/{vendor['id']}", {"status": "inactive"}),
        ("patch", f"/service-catalog/{service['id']}", {"status": "inactive"}),
    ]
    for method, path, payload in viewer_writes:
        response = getattr(api.client, method)(f"{API}{path}", headers=viewer_headers, json=payload)
        assert response.status_code == 403, (method, path, response.text)

    for method, path, payload in viewer_writes:
        response = getattr(api.client, method)(
            f"{API}{path}", headers=_headers(api.auditor, "md-auditor-denied"), json=payload
        )
        assert response.status_code == 403, (method, path, response.text)

    with _session(api) as db:
        after_counts = (
            db.query(MasterOrganization).count(),
            db.query(MasterVendor).count(),
            db.query(MasterServiceCatalog).count(),
        )
        assert after_counts == before_counts == (1, 1, 1)
        assert db.get(MasterOrganization, org["id"]).status == "active"
        assert db.get(MasterVendor, vendor["id"]).status == "active"
        assert db.get(MasterServiceCatalog, service["id"]).status == "active"

    denied = _audit_rows(api, module="AUTH")
    viewer_denials = [row for row in denied if row.username == "md_viewer" and row.correlation_id == "md-viewer-denied"]
    assert len(viewer_denials) == len(viewer_writes)
    assert all(row.status == "failed" for row in viewer_denials)


# --------------------------------------------------------------------------- organization hierarchy


def test_organization_parent_self_and_cycles_rejected_without_side_effects(api):
    root = _create_org(api, "ORG-TREE-A", name="根组织")
    middle = _create_org(api, "ORG-TREE-B", name="中间组织", parent_id=root["id"])
    leaf = _create_org(api, "ORG-TREE-C", name="叶子组织", parent_id=middle["id"])

    self_attempt = api.client.patch(
        f"{API}/organizations/{root['id']}",
        headers=_headers(api.operator, "md-parent-self"),
        json={"parent_id": root["id"]},
    )
    assert self_attempt.status_code == 409, self_attempt.text
    assert "自身" in self_attempt.json()["detail"]

    # A -> C -> B -> A would create a three-node cycle.
    long_cycle = api.client.patch(
        f"{API}/organizations/{root['id']}",
        headers=_headers(api.operator, "md-parent-long-cycle"),
        json={"parent_id": leaf["id"]},
    )
    assert long_cycle.status_code == 409, long_cycle.text
    assert "循环" in long_cycle.json()["detail"]

    # B -> C -> B is a two-node cycle.
    short_cycle = api.client.patch(
        f"{API}/organizations/{middle['id']}",
        headers=_headers(api.operator, "md-parent-short-cycle"),
        json={"parent_id": leaf["id"]},
    )
    assert short_cycle.status_code == 409, short_cycle.text

    for row_id, expected_parent in (
        (root["id"], None),
        (middle["id"], root["id"]),
        (leaf["id"], middle["id"]),
    ):
        current = api.client.get(f"{API}/organizations/{row_id}", headers=api.viewer).json()
        assert current["parent_id"] == expected_parent
    assert len(_audit_rows(api)) == 3

    missing_parent = _create_org(
        api,
        "ORG-TREE-MISSING",
        parent_id=999999,
        expect=422,
    )
    assert "上级组织不存在" in missing_parent["detail"]

    # Clearing the leaf's link makes reparenting A under C valid again.
    detach = api.client.patch(
        f"{API}/organizations/{leaf['id']}",
        headers=_headers(api.operator, "md-parent-detach"),
        json={"parent_id": None},
    )
    assert detach.status_code == 200, detach.text
    assert detach.json()["parent_id"] is None
    valid_reparent = api.client.patch(
        f"{API}/organizations/{root['id']}",
        headers=_headers(api.operator, "md-parent-valid"),
        json={"parent_id": leaf["id"]},
    )
    assert valid_reparent.status_code == 200, valid_reparent.text
    assert valid_reparent.json()["parent_id"] == leaf["id"]
    chain = {
        leaf["id"]: None,
        root["id"]: leaf["id"],
        middle["id"]: root["id"],
    }
    with _session(api) as db:
        for row_id, parent_id in chain.items():
            row = db.get(MasterOrganization, row_id)
            assert row is not None and row.parent_id == parent_id
        with pytest.raises(MasterHierarchyError):
            master_service.validate_organization_parent(db, organization_id=root["id"], parent_id=middle["id"])


# --------------------------------------------------------------------------- FK lifecycle


def test_referenced_org_and_vendor_are_restrict_protected_and_only_deactivated(api):
    org = _create_org(api, "ORG-FK-01")
    vendor = _create_vendor(api, "VND-FK-01")
    service = _create_service(api, "SVC-FK-01", org["id"], vendor["id"])

    for path in (
        f"/organizations/{org['id']}",
        f"/vendors/{vendor['id']}",
        f"/service-catalog/{service['id']}",
    ):
        response = api.client.delete(f"{API}{path}", headers=api.admin)
        assert response.status_code == 405, (path, response.text)

    retire_org = api.client.patch(
        f"{API}/organizations/{org['id']}",
        headers=_headers(api.operator, "md-fk-retire-org"),
        json={"status": "inactive"},
    )
    retire_vendor = api.client.patch(
        f"{API}/vendors/{vendor['id']}",
        headers=_headers(api.operator, "md-fk-retire-vendor"),
        json={"status": "inactive"},
    )
    assert retire_org.status_code == retire_vendor.status_code == 200
    assert retire_org.json()["status"] == retire_vendor.json()["status"] == "inactive"

    still_there = api.client.get(f"{API}/service-catalog/{service['id']}", headers=api.viewer)
    assert still_there.status_code == 200
    assert still_there.json()["owning_org_id"] == org["id"]
    assert still_there.json()["vendor_id"] == vendor["id"]
    assert still_there.json()["status"] == "active"

    with _session(api) as db:
        # The test-only isolated engine needs the same per-connection FK pragma as production.
        db.execute(text("PRAGMA foreign_keys=ON"))
        assert db.execute(text("PRAGMA foreign_keys")).scalar_one() == 1
        org_row = db.get(MasterOrganization, org["id"])
        vendor_row = db.get(MasterVendor, vendor["id"])
        assert org_row is not None and vendor_row is not None
        db.delete(org_row)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        vendor_row = db.get(MasterVendor, vendor["id"])
        assert vendor_row is not None
        db.delete(vendor_row)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        assert db.get(MasterOrganization, org["id"]) is not None
        assert db.get(MasterVendor, vendor["id"]) is not None
        assert db.get(MasterServiceCatalog, service["id"]) is not None

    assert api.client.get(f"{API}/organizations/{org['id']}", headers=api.viewer).status_code == 200
    assert api.client.get(f"{API}/vendors/{vendor['id']}", headers=api.viewer).status_code == 200


# --------------------------------------------------------------------------- ID-only resolution


def test_helpers_resolve_by_stable_id_not_display_name_or_code(api):
    org_a = _create_org(api, "ORG-NAME-A", name="同名组织")
    org_b = _create_org(api, "ORG-NAME-B", name="同名组织")
    vendor_a = _create_vendor(api, "VND-NAME-A", name="同名供应商")
    vendor_b = _create_vendor(api, "VND-NAME-B", name="同名供应商")

    service = _create_service(api, "SVC-NAME-01", org_b["id"], vendor_b["id"], name="同名服务")
    assert service["owning_org_id"] == org_b["id"]
    assert service["vendor_id"] == vendor_b["id"]

    with _session(api) as db:
        resolved_a = master_service.resolve_organization_by_id(db, org_a["id"])
        resolved_b = master_service.resolve_organization_by_id(db, org_b["id"])
        assert (resolved_a.id, resolved_a.code) == (org_a["id"], "ORG-NAME-A")
        assert (resolved_b.id, resolved_b.code) == (org_b["id"], "ORG-NAME-B")
        assert resolved_a.name == resolved_b.name == "同名组织"
        assert master_service.resolve_organization(db, org_a["id"]).id == org_a["id"]

        assert master_service.resolve_vendor_by_id(db, vendor_a["id"]).code == "VND-NAME-A"
        assert master_service.resolve_vendor_by_id(db, vendor_b["id"]).code == "VND-NAME-B"
        assert master_service.resolve_vendor(db, vendor_b["id"]).id == vendor_b["id"]

        assert master_service.resolve_service_by_id(db, service["id"]).code == "SVC-NAME-01"
        assert master_service.resolve_service(db, service["id"]).id == service["id"]
        assert master_service.get_service_catalog(db, service["id"]).id == service["id"]

        resolved_org, resolved_vendor = master_service.validate_service_references(
            db, owning_org_id=org_a["id"], vendor_id=vendor_b["id"]
        )
        assert resolved_org.id == org_a["id"] and resolved_org.code == "ORG-NAME-A"
        assert resolved_vendor.id == vendor_b["id"] and resolved_vendor.code == "VND-NAME-B"

        invalid_ids: list[Any] = [
            "同名组织",
            "ORG-NAME-A",
            "VND-NAME-A",
            "SVC-NAME-01",
            "1",
            "",
            True,
            False,
            0,
            -1,
            1.0,
            None,
        ]
        for invalid in invalid_ids:
            with pytest.raises(MasterValidationError):
                master_service.resolve_organization_by_id(db, invalid)
            with pytest.raises(MasterValidationError):
                master_service.resolve_vendor_by_id(db, invalid)
            with pytest.raises(MasterValidationError):
                master_service.resolve_service_by_id(db, invalid)
            with pytest.raises(MasterValidationError):
                master_service.validate_service_references(db, owning_org_id=invalid, vendor_id=vendor_a["id"])

        with pytest.raises(MasterNotFoundError):
            master_service.resolve_organization_by_id(db, 999999)
        with pytest.raises(MasterNotFoundError):
            master_service.resolve_vendor_by_id(db, 999999)
        with pytest.raises(MasterNotFoundError):
            master_service.resolve_service_by_id(db, 999999)
        with pytest.raises(MasterReferenceError):
            master_service.validate_service_references(db, owning_org_id=org_a["id"], vendor_id=999999)
        with pytest.raises(MasterReferenceError):
            master_service.validate_service_references(db, owning_org_id=999999, vendor_id=vendor_a["id"])
        with pytest.raises(MasterValidationError):
            master_service.validate_organization_parent(db, organization_id=None, parent_id="同名组织")

    # Switching references by ID must select exactly the requested row despite identical names.
    switched = api.client.patch(
        f"{API}/service-catalog/{service['id']}",
        headers=_headers(api.operator, "md-id-reference-switch"),
        json={"owning_org_id": org_a["id"], "vendor_id": vendor_a["id"]},
    )
    assert switched.status_code == 200, switched.text
    assert switched.json()["owning_org_id"] == org_a["id"]
    assert switched.json()["vendor_id"] == vendor_a["id"]
    with _session(api) as db:
        stored = db.get(MasterServiceCatalog, service["id"])
        assert stored is not None
        assert (stored.owning_org_id, stored.vendor_id) == (org_a["id"], vendor_a["id"])

    # Optional active-only checks are ID based and never consult names.
    deactivate = api.client.patch(
        f"{API}/organizations/{org_a['id']}",
        headers=_headers(api.operator, "md-id-deactivate"),
        json={"status": "inactive"},
    )
    assert deactivate.status_code == 200
    with _session(api) as db:
        assert master_service.resolve_organization_by_id(db, org_a["id"]).id == org_a["id"]
        with pytest.raises(MasterInactiveReferenceError):
            master_service.resolve_organization_by_id(db, org_a["id"], require_active=True)
        with pytest.raises(MasterInactiveReferenceError):
            master_service.validate_service_references(
                db, owning_org_id=org_a["id"], vendor_id=vendor_a["id"], require_active=True
            )


# --------------------------------------------------------------------------- strict DTOs


def test_strict_dto_validation_rejects_bad_codes_enums_lengths_ids_and_unknown_fields(api):
    org = _create_org(api, "ORG-DTO-01")
    vendor = _create_vendor(api, "VND-DTO-01")
    service = _create_service(api, "SVC-DTO-01", org["id"], vendor["id"])

    invalid_codes: list[Any] = [
        "",
        "   ",
        "A",
        "1ORG",
        "ORG A",
        "ORG--A",
        "ORG/ABC",
        "组织-1",
        "X" * 65,
        123,
        None,
    ]
    for bad_code in invalid_codes:
        response = api.client.post(
            f"{API}/organizations",
            headers=api.operator,
            json={"code": bad_code, "name": "合法名称"},
        )
        assert response.status_code == 422, (bad_code, response.text)

    invalid_org_payloads = [
        {"code": "ORG-BAD-NAME", "name": ""},
        {"code": "ORG-BAD-NAME", "name": "   "},
        {"code": "ORG-BAD-NAME", "name": "名" * 201},
        {"code": "ORG-BAD-NAME", "name": 123},
        {"code": "ORG-BAD-NAME", "name": "合法", "status": "ACTIVE"},
        {"code": "ORG-BAD-NAME", "name": "合法", "status": "disabled"},
        {"code": "ORG-BAD-NAME", "name": "合法", "parent_id": 0},
        {"code": "ORG-BAD-NAME", "name": "合法", "parent_id": -1},
        {"code": "ORG-BAD-NAME", "name": "合法", "parent_id": "1"},
        {"code": "ORG-BAD-NAME", "name": "合法", "parent_id": True},
        {"code": "ORG-BAD-NAME", "name": "合法", "parent_id": 1.0},
        {"code": "ORG-BAD-NAME", "name": "合法", "owner": "o" * 129},
        {"code": "ORG-BAD-NAME", "name": "合法", "description": "d" * 4001},
        {"code": "ORG-BAD-NAME", "name": "合法", "created_by": "spoofed"},
    ]
    for payload in invalid_org_payloads:
        response = api.client.post(f"{API}/organizations", headers=api.operator, json=payload)
        assert response.status_code == 422, (payload, response.text)

    invalid_vendor_payloads = [
        {"code": "VND-BAD-ENUM", "name": "合法", "status": "paused"},
        {"code": "VND-BAD-ENUM", "name": "合法", "risk_level": "extreme"},
        {"code": "VND-BAD-ENUM", "name": "合法", "risk_level": "HIGH"},
        {"code": "VND-BAD-ENUM", "name": ""},
        {"code": "VND-BAD-ENUM", "name": "n" * 201},
        {"code": "VND-BAD-ENUM", "name": "合法", "contact_ref": "c" * 257},
        {"code": "VND-BAD-ENUM", "name": "合法", "description": "d" * 4001},
        {"code": "VND-BAD-ENUM", "name": "合法", "created_by": "spoofed"},
    ]
    for payload in invalid_vendor_payloads:
        response = api.client.post(f"{API}/vendors", headers=api.operator, json=payload)
        assert response.status_code == 422, (payload, response.text)

    base_service = {
        "code": "SVC-BAD-ENUM",
        "name": "合法",
        "owning_org_id": org["id"],
        "vendor_id": vendor["id"],
    }
    invalid_service_payloads = [
        {**base_service, "status": "retired"},
        {**base_service, "criticality": "severe"},
        {**base_service, "criticality": "HIGH"},
        {**base_service, "owning_org_id": 0},
        {**base_service, "owning_org_id": True},
        {**base_service, "owning_org_id": str(org["id"])},
        {**base_service, "vendor_id": -1},
        {**base_service, "vendor_id": 999999},
        {**base_service, "owner_username": "u" * 129},
        {**base_service, "description": "d" * 4001},
        {**base_service, "created_by": "spoofed"},
        {key: value for key, value in base_service.items() if key != "owning_org_id"},
        {key: value for key, value in base_service.items() if key != "vendor_id"},
    ]
    for payload in invalid_service_payloads:
        response = api.client.post(f"{API}/service-catalog", headers=api.operator, json=payload)
        assert response.status_code == 422, (payload, response.text)

    patch_targets = [
        (f"/organizations/{org['id']}", {}),
        (f"/organizations/{org['id']}", {"name": None}),
        (f"/organizations/{org['id']}", {"status": None}),
        (f"/organizations/{org['id']}", {"status": "disabled"}),
        (f"/organizations/{org['id']}", {"code": "1-BAD"}),
        (f"/organizations/{org['id']}", {"created_by": "spoofed"}),
        (f"/vendors/{vendor['id']}", {}),
        (f"/vendors/{vendor['id']}", {"risk_level": None}),
        (f"/vendors/{vendor['id']}", {"risk_level": "unknown"}),
        (f"/vendors/{vendor['id']}", {"contact_ref": None}),
        (f"/service-catalog/{service['id']}", {}),
        (f"/service-catalog/{service['id']}", {"owning_org_id": None}),
        (f"/service-catalog/{service['id']}", {"vendor_id": 0}),
        (f"/service-catalog/{service['id']}", {"criticality": "urgent"}),
        (f"/service-catalog/{service['id']}", {"id": 99}),
    ]
    for path, payload in patch_targets:
        response = api.client.patch(f"{API}{path}", headers=api.operator, json=payload)
        assert response.status_code == 422, (path, payload, response.text)

    # Query DTOs are closed as well.
    bad_queries = [
        (f"{API}/organizations", {"status": "deleted"}),
        (f"{API}/organizations", {"page": 0}),
        (f"{API}/organizations", {"page_size": 201}),
        (f"{API}/vendors", {"risk_level": "unknown"}),
        (f"{API}/service-catalog", {"criticality": "unknown"}),
        (f"{API}/service-catalog", {"owning_org_id": 0}),
    ]
    for path, params in bad_queries:
        response = api.client.get(path, headers=api.viewer, params=params)
        assert response.status_code == 422, (path, params, response.text)

    with _session(api) as db:
        assert db.query(MasterOrganization).count() == 1
        assert db.query(MasterVendor).count() == 1
        assert db.query(MasterServiceCatalog).count() == 1
        assert db.get(MasterServiceCatalog, service["id"]).criticality == "medium"


# --------------------------------------------------------------------------- audit


def test_every_write_audits_actor_changed_fields_and_correlation_id(api):
    cid_org_create = "md-audit-org-create"
    org = _create_org(
        api,
        "ORG-AUDIT-01",
        actor="operator",
        name="审计组织",
        owner="运营管理部",
        correlation_id=cid_org_create,
    )
    assert api.client.get(f"{API}/organizations/{org['id']}", headers=api.viewer).status_code == 200

    def write(method: str, path: str, auth: dict[str, str], cid: Optional[str], payload: dict[str, Any]):
        response = getattr(api.client, method)(f"{API}{path}", headers=_headers(auth, cid), json=payload)
        assert response.status_code in (200, 201), response.text
        if cid is not None:
            assert response.headers.get("x-correlation-id") == cid
        else:
            generated = response.headers.get("x-correlation-id")
            assert generated
        return response.json()

    cid_org_update = "md-audit-org-update"
    org_updated = write(
        "patch",
        f"/organizations/{org['id']}",
        api.admin,
        cid_org_update,
        {"name": "审计组织（更新）", "status": "inactive"},
    )
    assert org_updated["created_by"] == "md_operator"

    cid_vendor_create = "md-audit-vendor-create"
    vendor = _create_vendor(api, "VND-AUDIT-01", actor="operator", name="审计供应商", correlation_id=cid_vendor_create)
    cid_vendor_update = "md-audit-vendor-update"
    write(
        "patch",
        f"/vendors/{vendor['id']}",
        api.admin,
        cid_vendor_update,
        {"risk_level": "high", "contact_ref": "crm:audit:1"},
    )

    cid_service_create = "md-audit-service-create"
    service = _create_service(
        api,
        "SVC-AUDIT-01",
        org["id"],
        vendor["id"],
        actor="admin",
        name="审计服务",
        correlation_id=cid_service_create,
    )
    cid_service_update = "md-audit-service-update"
    write(
        "patch",
        f"/service-catalog/{service['id']}",
        api.operator,
        cid_service_update,
        {"criticality": "high", "owner_username": "audit_owner"},
    )

    # A write without an inbound header still receives and audits a generated correlation ID.
    no_header_response = api.client.patch(
        f"{API}/organizations/{org['id']}",
        headers=api.operator,
        json={"owner": "审计追踪部"},
    )
    assert no_header_response.status_code == 200, no_header_response.text
    generated_cid = no_header_response.headers.get("x-correlation-id")
    assert generated_cid and generated_cid not in {
        cid_org_create,
        cid_org_update,
        cid_vendor_create,
        cid_vendor_update,
        cid_service_create,
        cid_service_update,
    }

    rows = _audit_rows(api)
    expected = [
        ("MASTER_ORGANIZATION_CREATE", cid_org_create, "md_operator", f"master_organization:{org['id']}"),
        ("MASTER_ORGANIZATION_UPDATE", cid_org_update, "md_admin", f"master_organization:{org['id']}"),
        ("MASTER_VENDOR_CREATE", cid_vendor_create, "md_operator", f"master_vendor:{vendor['id']}"),
        ("MASTER_VENDOR_UPDATE", cid_vendor_update, "md_admin", f"master_vendor:{vendor['id']}"),
        ("MASTER_SERVICE_CREATE", cid_service_create, "md_admin", f"master_service_catalog:{service['id']}"),
        ("MASTER_SERVICE_UPDATE", cid_service_update, "md_operator", f"master_service_catalog:{service['id']}"),
        ("MASTER_ORGANIZATION_UPDATE", generated_cid, "md_operator", f"master_organization:{org['id']}"),
    ]
    assert len(rows) == len(expected)
    for row, (action, cid, username, target) in zip(rows, expected, strict=True):
        assert row.module == "MASTER_DATA"
        assert row.action == action
        assert row.correlation_id == cid
        assert row.username == username
        assert row.target == target
        assert row.status == "success"
        assert row.client_ip == "testclient"
        detail = json.loads(row.detail)
        assert detail["entity"] == target.split(":")[0]
        assert detail["event"] == ("create" if action.endswith("_CREATE") else "update")
        if action.endswith("_UPDATE"):
            assert "changed_fields" in detail and "changes" in detail

    assert json.loads(rows[0].detail)["code"] == "ORG-AUDIT-01"
    assert json.loads(rows[1].detail)["changed_fields"] == ["name", "status"]
    assert json.loads(rows[1].detail)["changes"]["status"] == {"from": "active", "to": "inactive"}
    assert json.loads(rows[2].detail)["code"] == "VND-AUDIT-01"
    assert json.loads(rows[3].detail)["changed_fields"] == ["contact_ref", "risk_level"]
    assert json.loads(rows[4].detail)["owning_org_id"] == org["id"]
    assert json.loads(rows[4].detail)["vendor_id"] == vendor["id"]
    assert json.loads(rows[5].detail)["changed_fields"] == ["criticality", "owner_username"]
    assert json.loads(rows[6].detail)["changes"]["owner"] == {
        "from": "运营管理部",
        "to": "审计追踪部",
    }

    with _session(api) as db:
        assert verify_audit_chain(db) == {"ok": True, "checked": 7, "legacy_prefix": 0, "first_break_id": None}
        stored_org = db.get(MasterOrganization, org["id"])
        stored_vendor = db.get(MasterVendor, vendor["id"])
        stored_service = db.get(MasterServiceCatalog, service["id"])
        assert stored_org is not None and stored_org.owner == "审计追踪部"
        assert stored_vendor is not None and stored_vendor.risk_level == "high"
        assert stored_service is not None and stored_service.owner_username == "audit_owner"
