"""D-5: Celery configuration and dispatch selection without starting a worker."""

import pytest

pytest.importorskip("celery")


def test_celery_app_configuration_and_registered_tasks(monkeypatch):
    from backend.core.config import settings
    from backend.tasks import celery_app as module

    assert module.celery_app.conf.broker_url == settings.CELERY_BROKER_URL
    assert module.celery_app.conf.result_backend == settings.CELERY_RESULT_BACKEND
    assert "aether_ops.run_batch_job" in module.celery_app.tasks
    assert "aether_ops.cluster_health_patrol" in module.celery_app.tasks
    assert module.celery_app.conf.task_serializer == "json"


def test_batch_dispatch_uses_celery_when_enabled(monkeypatch):
    from backend.core.config import settings
    from backend.services import batch_service
    from backend.tasks import celery_app as module

    calls = []
    monkeypatch.setattr(settings, "USE_CELERY", True)
    monkeypatch.setattr(module.run_batch_job_task, "delay", lambda job_id: calls.append(job_id))
    assert batch_service.dispatch_batch_job(4242, slot_reserved=True) == "celery"
    assert calls == [4242]


def test_batch_dispatch_falls_back_to_pool_when_celery_delay_fails(monkeypatch):
    from backend.core.config import settings
    from backend.services import batch_service
    from backend.tasks import celery_app as module

    class FakeFuture:
        pass

    submitted = []

    class FakeExecutor:
        def submit(self, fn, *args):
            submitted.append((fn, args))
            return FakeFuture()

    monkeypatch.setattr(settings, "USE_CELERY", True)

    def boom(job_id):
        raise RuntimeError("broker down")

    monkeypatch.setattr(module.run_batch_job_task, "delay", boom)
    monkeypatch.setattr(batch_service, "_get_job_executor", lambda: FakeExecutor())
    result = batch_service.dispatch_batch_job(4243, slot_reserved=True)
    assert result == "async_pool"
    assert submitted and submitted[0][1] == (4243,)
