"""Round-4 regression tests for visual pipeline and registry service decomposition."""
from __future__ import annotations

from pathlib import Path

from backend.core.config import settings

ROOT = Path(__file__).resolve().parents[1]
SERVICES = ROOT / "backend" / "services"

VISUAL_PUBLIC_NAMES = {
    "BANK_PIPELINE_TEMPLATES",
    "BANK_TEMPLATES_MAP",
    "IMAGE_PRODUCING_STEP_TYPES",
    "PipelineLeaseGuard",
    "PROMOTION_SOURCE_ENVS",
    "ROLLBACKABLE_RUN_STATUSES",
    "STEP_CATALOG",
    "STEP_CATALOG_MAP",
    "STEP_CONFIG_SCHEMAS",
    "UNFINISHED_STEP_STATUSES",
    "VALID_EXECUTION_MODES",
    "abandon_pipeline_run",
    "app_role_member_ids",
    "cancel_pipeline_run",
    "create_pipeline_run",
    "dispatch_pipeline_run",
    "enforce_sod_for_ops",
    "enforce_sod_for_qa",
    "get_inflight_run_count",
    "get_pipeline_lease_manager",
    "list_pipeline_templates",
    "load_run_steps",
    "logger",
    "mark_interrupted_runs",
    "mask_prod_targets",
    "notify_users",
    "ops_approve_pipeline_run",
    "pipeline_live_enabled",
    "pipeline_lease_name",
    "qa_signoff_pipeline_run",
    "recover_expired_pipeline_runs",
    "release_run_slot",
    "reserve_run_slot",
    "resolve_stages_from_input",
    "rollback_pipeline_run",
    "run_link_path",
    "run_queue_limit",
    "serialize_pipeline",
    "serialize_pipeline_run",
    "serialize_step_run",
    "shutdown_pipeline_executor",
    "validate_and_normalize_stages",
}

REGISTRY_PUBLIC_NAMES = {
    "HarborRegistryAdapter",
    "SimulationRegistryAdapter",
    "VALID_ENVS",
    "build_ssl_context",
    "get_registry_adapter",
    "normalize_and_validate_digest",
    "promote_image",
    "register_dev_image",
    "serialize_image_promotion",
    "serialize_image_record",
}


def test_split_modules_stay_bounded_and_facades_stay_thin():
    pipeline_files = sorted((SERVICES / "pipeline").glob("*.py"))
    registry_files = sorted((SERVICES / "registry").glob("*.py"))
    assert len(pipeline_files) >= 8
    assert len(registry_files) >= 6
    for path in [*pipeline_files, *registry_files]:
        assert len(path.read_text(encoding="utf-8").splitlines()) <= 600, path.name
    for facade_name in ("visual_pipeline_service.py", "registry_service.py"):
        lines = len((SERVICES / facade_name).read_text(encoding="utf-8").splitlines())
        assert lines <= 200, (facade_name, lines)


def test_visual_facade_reexports_all_public_symbols_and_private_seams():
    from backend.services import visual_pipeline_service as facade
    from backend.services.pipeline import catalog, engine, lifecycle, records, runtime, serialization

    assert VISUAL_PUBLIC_NAMES.issubset(set(facade.__all__))
    assert all(hasattr(facade, name) for name in VISUAL_PUBLIC_NAMES)
    assert facade.STEP_CONFIG_SCHEMAS is catalog.STEP_CONFIG_SCHEMAS
    assert facade.STEP_CATALOG_MAP is catalog.STEP_CATALOG_MAP
    assert facade.BANK_TEMPLATES_MAP is catalog.BANK_TEMPLATES_MAP
    assert facade._execute_single_step is engine._execute_single_step
    assert facade._advance_pipeline_steps is engine._advance_pipeline_steps
    assert facade._fail_run is records._fail_run
    assert facade._safe_json_loads is records._safe_json_loads
    assert facade.PipelineLeaseGuard is runtime.PipelineLeaseGuard
    assert facade.dispatch_pipeline_run is runtime.dispatch_pipeline_run
    assert facade.recover_expired_pipeline_runs is runtime.recover_expired_pipeline_runs
    assert facade.create_pipeline_run is lifecycle.create_pipeline_run
    assert facade.qa_signoff_pipeline_run is lifecycle.qa_signoff_pipeline_run
    assert facade.serialize_pipeline_run is serialization.serialize_pipeline_run
    assert facade.get_executor is not None
    assert facade.state_backend_is_shared is not None


def test_registry_facade_preserves_all_contract_and_private_seams():
    from backend.services import registry_service as facade
    from backend.services.registry import harbor, service, transport, validation

    assert set(facade.__all__) == REGISTRY_PUBLIC_NAMES
    assert all(hasattr(facade, name) for name in REGISTRY_PUBLIC_NAMES)
    assert facade.HarborRegistryAdapter is harbor.HarborRegistryAdapter
    assert facade.SimulationRegistryAdapter is service.SimulationRegistryAdapter
    assert facade.get_registry_adapter is service.get_registry_adapter
    assert facade.promote_image is service.promote_image
    assert facade.register_dev_image is service.register_dev_image
    assert facade.build_ssl_context is validation.build_ssl_context
    assert facade.validate_registry_base is validation.validate_registry_base
    assert facade._PROMOTION_CONTEXT is validation._PROMOTION_CONTEXT
    assert facade.RegistryTransportError is transport.RegistryTransportError
    assert facade._RegistryClient is transport._RegistryClient
    assert facade.parse_www_authenticate is transport.parse_www_authenticate
    assert issubclass(harbor.HarborRegistryAdapter, harbor.BlobTransferMixin)
    assert facade.verify_bundle_integrity is not None


def test_visual_dispatch_uses_facade_monkeypatch_seams(monkeypatch):
    from backend.services import visual_pipeline_service as facade

    submitted: list[tuple] = []

    class _FakeExecutor:
        def submit(self, fn, *args):
            submitted.append((fn, args))
            return object()

    monkeypatch.setattr(settings, "USE_CELERY", False)
    monkeypatch.setattr(facade, "_get_run_executor", lambda: _FakeExecutor())
    assert facade.dispatch_pipeline_run(4242, 7, None) == "threadpool"
    assert submitted == [(facade._run_in_background, (4242, 7, None, False, None))]


def test_registry_adapter_factory_uses_facade_monkeypatch_seams(monkeypatch):
    from backend.services import registry_service as facade

    sentinel = object()
    monkeypatch.setattr(facade, "_current_registry_mode", lambda: "harbor")
    monkeypatch.setattr(facade, "_make_harbor_adapter", lambda *args, **kwargs: sentinel)
    token = facade._PROMOTION_CONTEXT.set(("dev", "preprod"))
    try:
        adapter = facade.get_registry_adapter("https://source.example.test", "https://target.example.test")
    finally:
        facade._PROMOTION_CONTEXT.reset(token)
    assert adapter is sentinel
