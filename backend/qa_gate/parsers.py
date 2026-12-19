"""Offline, dependency-free parsers for SARIF 2.1, CycloneDX JSON and Trivy JSON."""

from __future__ import annotations

import json
from typing import Any


def _loads(payload: str | bytes | dict[str, Any]) -> dict[str, Any]:
    if isinstance(payload, dict):
        return payload
    try:
        data = json.loads(payload)
    except (TypeError, ValueError, UnicodeDecodeError) as exc:
        raise ValueError("报告不是合法 JSON") from exc
    if not isinstance(data, dict):
        raise ValueError("报告顶层必须是 JSON 对象")
    return data


def _severity(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text in {"critical", "crit", "5"}:
        return "critical"
    if text in {"high", "error", "4"}:
        return "high"
    if text in {"medium", "moderate", "warning", "3", "2"}:
        return "medium"
    if text in {"low", "note", "minor", "1"}:
        return "low"
    return "unknown"


def _counts(keys: tuple[str, ...] = ("critical", "high", "medium", "low", "unknown")) -> dict[str, int]:
    return {key: 0 for key in keys}


def parse_sarif(payload: str | bytes | dict[str, Any]) -> dict[str, Any]:
    """Parse a standard SARIF 2.1 log and normalize severity/finding identifiers."""
    data = _loads(payload)
    version = str(data.get("version") or "")
    if version and not version.startswith("2."):
        raise ValueError(f"不支持的 SARIF 版本: {version}")
    runs = data.get("runs")
    if not isinstance(runs, list):
        raise ValueError("SARIF 缺少 runs 数组")
    counts = _counts()
    findings: list[dict[str, Any]] = []
    for run in runs:
        if not isinstance(run, dict):
            raise ValueError("SARIF run 必须为对象")
        tool_section = run.get("tool")
        tool = tool_section.get("driver") if isinstance(tool_section, dict) else {}
        if not isinstance(tool, dict):
            tool = {}
        results = run.get("results") or []
        if not isinstance(results, list):
            raise ValueError("SARIF results 必须为数组")
        for result in results:
            if not isinstance(result, dict):
                raise ValueError("SARIF result 必须为对象")
            props_raw = result.get("properties")
            props: dict[str, Any] = props_raw if isinstance(props_raw, dict) else {}
            raw_level = result.get("level") or props.get("severity") or "warning"
            score = props.get("security-severity")
            severity = _severity(raw_level)
            try:
                numeric = float(score) if score is not None else None
            except (TypeError, ValueError):
                numeric = None
            if numeric is not None:
                severity = (
                    "critical"
                    if numeric >= 9.0
                    else "high"
                    if numeric >= 7.0
                    else "medium"
                    if numeric >= 4.0
                    else "low"
                )
            counts[severity] += 1
            location = ""
            locations = result.get("locations") or []
            if locations and isinstance(locations[0], dict):
                physical = locations[0].get("physicalLocation") or {}
                artifact = physical.get("artifactLocation") or {}
                region = physical.get("region") or {}
                location = str(artifact.get("uri") or "")
                if region.get("startLine") is not None:
                    location += f":{region.get('startLine')}"
            message = result.get("message")
            findings.append(
                {
                    "rule_id": str(result.get("ruleId") or result.get("ruleIndex") or ""),
                    "severity": severity,
                    "message": str(message.get("text") if isinstance(message, dict) else message or ""),
                    "location": location,
                    "tool": str(tool.get("name") or ""),
                }
            )
    counts["total"] = len(findings)
    return {"format": "sarif", "version": version or "2.1.0", "summary": counts, "findings": findings}


def parse_cyclonedx(payload: str | bytes | dict[str, Any]) -> dict[str, Any]:
    """Parse a CycloneDX JSON SBOM and summarize components/dependency links."""
    data = _loads(payload)
    if data.get("bomFormat") != "CycloneDX":
        raise ValueError("不是 CycloneDX JSON 报告（bomFormat 必须为 CycloneDX）")
    spec = str(data.get("specVersion") or "")
    if not spec:
        raise ValueError("CycloneDX 缺少 specVersion")
    components = data.get("components") or []
    if not isinstance(components, list):
        raise ValueError("CycloneDX components 必须为数组")
    normalized: list[dict[str, Any]] = []
    for component in components:
        if not isinstance(component, dict) or not str(component.get("name") or "").strip():
            raise ValueError("CycloneDX component 缺少 name")
        normalized.append(
            {
                "bom_ref": str(component.get("bom-ref") or component.get("purl") or component.get("name")),
                "type": str(component.get("type") or "library"),
                "name": str(component.get("name")),
                "version": str(component.get("version") or ""),
                "purl": str(component.get("purl") or ""),
            }
        )
    dependencies = data.get("dependencies") or []
    if not isinstance(dependencies, list):
        raise ValueError("CycloneDX dependencies 必须为数组")
    edges = 0
    for dependency in dependencies:
        if isinstance(dependency, dict) and isinstance(dependency.get("dependsOn"), list):
            edges += len(dependency["dependsOn"])
    metadata_raw = data.get("metadata")
    metadata: dict[str, Any] = metadata_raw if isinstance(metadata_raw, dict) else {}
    root_raw = metadata.get("component")
    root: dict[str, Any] = root_raw if isinstance(root_raw, dict) else {}
    return {
        "format": "cyclonedx",
        "spec_version": spec,
        "root_component": {"name": str(root.get("name") or ""), "version": str(root.get("version") or "")},
        "component_count": len(normalized),
        "dependency_count": edges,
        "components": normalized,
    }


def parse_trivy(payload: str | bytes | dict[str, Any]) -> dict[str, Any]:
    """Parse Trivy's JSON vulnerability report (container/filesystem/SCA)."""
    data = _loads(payload)
    if "Results" not in data:
        raise ValueError("Trivy JSON 报告缺少 Results")
    results = data.get("Results")
    if not isinstance(results, list):
        raise ValueError("Trivy Results 必须为数组")
    counts = _counts()
    vulnerabilities: list[dict[str, Any]] = []
    for result in results:
        if not isinstance(result, dict):
            raise ValueError("Trivy Result 必须为对象")
        items = result.get("Vulnerabilities") or []
        if not isinstance(items, list):
            raise ValueError("Trivy Vulnerabilities 必须为数组")
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("Trivy 漏洞条目必须为对象")
            severity = _severity(item.get("Severity"))
            counts[severity] += 1
            vulnerabilities.append(
                {
                    "id": str(item.get("VulnerabilityID") or ""),
                    "severity": severity,
                    "package": str(item.get("PkgName") or ""),
                    "installed_version": str(item.get("InstalledVersion") or ""),
                    "fixed_version": str(item.get("FixedVersion") or ""),
                    "title": str(item.get("Title") or ""),
                    "target": str(result.get("Target") or ""),
                }
            )
    counts["total"] = len(vulnerabilities)
    return {
        "format": "trivy",
        "schema_version": data.get("SchemaVersion"),
        "artifact": str(data.get("ArtifactName") or ""),
        "summary": counts,
        "vulnerabilities": vulnerabilities,
    }
