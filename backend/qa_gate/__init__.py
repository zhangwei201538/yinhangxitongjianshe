"""QA quality gates, UAT evidence, environment reservations and offline report parsers.

Model exports are lazy so pure parser/type checks do not import the complete ORM package.
"""
from typing import Any

__all__ = ["TestGateRecord", "UatSignoff", "TestEnvReservation", "QualityWaiver"]


def __getattr__(name: str) -> Any:
    if name in __all__:
        import importlib

        models = importlib.import_module("backend.qa_gate.models")
        return getattr(models, name)
    raise AttributeError(name)
