"""Runtime context shared by the steps of one pipeline run.

Later steps read what earlier steps produced (image name, tag, commit, digest, package media)
so that promotion and freezing refer to the artifacts the run actually built.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional


def safe_json_loads(raw: Optional[str], default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default


def build_runtime_context(run, app_obj, steps: List[Any]) -> Dict[str, Any]:
    """Start from the application defaults, then overlay each step's recorded output."""
    ctx: Dict[str, Any] = {
        "app_code": app_obj.code,
        "image_name": app_obj.code,
        "image_tag": run.version_ref,
        "git_commit": "",
        "image_digest": "",
        "package_media": [],
    }
    for step in steps:
        out = safe_json_loads(step.output_json, {})
        if not isinstance(out, dict):
            continue
        for key in ("image_name", "image_tag", "git_commit", "image_digest"):
            if out.get(key):
                ctx[key] = out[key]
        if out.get("pending_package_media"):
            ctx["package_media"] = out["pending_package_media"]
    return ctx
