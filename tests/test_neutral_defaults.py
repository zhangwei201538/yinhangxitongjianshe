"""新资产/用户的中性默认值，以及演示种子数据保持原值。

非演示模式新建资产不得携带演示语义的硬件信息；演示模式的种子资产必须显式
传入原有的分组/地域/OS/硬件数值。已有数据不做迁移/改写。
"""
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.models.models  # noqa: F401  (register all tables on Base.metadata)
from backend.core.config import settings
from backend.core.database import Base, SessionLocal
from backend.main import app
from backend.models.models import ServerAsset, User
from backend.services.seed_service import seed_initial_data


@pytest.fixture()
def isolated_db():
    engine = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _admin(client: TestClient) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_new_asset_without_hardware_fields_gets_neutral_defaults():
    hostname = f"neutral-{uuid.uuid4().hex[:8]}"
    with TestClient(app) as client:
        headers = _admin(client)
        created = client.post(
            "/api/v1/cmdb/assets",
            headers=headers,
            json={
                "hostname": hostname,
                "ip": "10.99.251.10",
                "auth_type": "simulated",
            },
        )
        assert created.status_code == 200, created.text
        asset_id = created.json()["id"]
    try:
        body = created.json()
        assert body["group_name"] == "未分组"
        assert body["region"] == ""
        assert body["os_info"] == ""
        assert body["cpu_cores"] == 0
        assert body["memory_gb"] == 0.0
        assert body["disk_gb"] == 0.0

        with TestClient(app) as client:
            headers = _admin(client)
            rows = client.get("/api/v1/cmdb/assets", headers=headers).json()
        row = next(item for item in rows if item["id"] == asset_id)
        assert row["group_name"] == "未分组"
        assert row["cpu_cores"] == 0
    finally:
        db = SessionLocal()
        try:
            db.query(ServerAsset).filter(ServerAsset.id == asset_id).delete()
            db.commit()
        finally:
            db.close()


def test_new_user_model_defaults_are_empty(isolated_db):
    user = User(username="neutral-user", password_hash="x")
    isolated_db.add(user)
    isolated_db.commit()
    isolated_db.refresh(user)
    assert user.full_name == ""
    assert user.email == ""


def test_demo_seed_assets_keep_explicit_hardware_values(monkeypatch, isolated_db):
    monkeypatch.setattr(settings, "SEED_DEMO", True)
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "Adm1n-Strong-Pass")
    seed_initial_data(isolated_db)

    assets = isolated_db.query(ServerAsset).all()
    assert len(assets) == 10
    # 所有演示资产都显式写入真实演示用的硬件信息，不依赖模型默认值
    for asset in assets:
        assert asset.group_name
        assert asset.region
        assert asset.os_info
        assert asset.cpu_cores > 0
        assert asset.memory_gb > 0
        assert asset.disk_gb > 0

    k8s_master = isolated_db.query(ServerAsset).filter_by(hostname="k8s-master-sh-01").one()
    assert k8s_master.group_name == "K8s 容器集群"
    assert k8s_master.region == "华东-上海-AZ1"
    assert k8s_master.os_info == "Ubuntu 22.04.4 LTS x86_64"
    assert k8s_master.cpu_cores == 32

    gpu_node = isolated_db.query(ServerAsset).filter_by(hostname="gpu-infer-bj-01").one()
    assert gpu_node.group_name == "AI 算力集群"
    assert gpu_node.cpu_cores == 96
    assert gpu_node.memory_gb == 512.0
    assert gpu_node.disk_gb == 8192.0

    local_node = isolated_db.query(ServerAsset).filter_by(hostname="control-plane-local").one()
    assert local_node.group_name == "管控核心集群"
    assert local_node.region == "本地节点-RealHost"
