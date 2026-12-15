from backend.services.batch_service import TERMINAL_JOB_STATUSES


def test_terminal_job_status_set_matches_contract():
    """The SPA polls until one of these statuses; keep the backend contract explicit."""
    assert set(TERMINAL_JOB_STATUSES) == {"completed", "partial_failed", "failed"}
    assert "running" not in TERMINAL_JOB_STATUSES
    assert "pending" not in TERMINAL_JOB_STATUSES
