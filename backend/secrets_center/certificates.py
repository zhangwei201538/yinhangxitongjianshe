"""Public-certificate parsing (PEM, no private keys) for the secrets ledger.

Only the public certificate part is accepted. Any ``PRIVATE KEY`` block in the input is
rejected outright, and error messages never echo the supplied PEM.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import List, cast

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.x509.oid import ExtensionOID, NameOID

MAX_PEM_BYTES = 65536


class CertificateInputError(ValueError):
    """The supplied material is not an acceptable public certificate PEM."""


@dataclass(frozen=True)
class ParsedCertificate:
    subject_cn: str
    san: List[str]
    serial_hex: str
    serial_decimal: str
    not_before: datetime  # naive UTC
    not_after: datetime  # naive UTC
    fingerprint_sha256: str
    public_pem: str

    def labels(self) -> dict[str, str]:
        """Non-secret metadata merged into ``labels`` (never the PEM itself)."""
        return {
            "cert_cn": self.subject_cn,
            "cert_san": ",".join(self.san),
            "cert_serial": self.serial_hex,
        }


def _to_naive_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


def _cert_time(cert: x509.Certificate, name: str) -> datetime:
    aware = getattr(cert, f"{name}_utc", None)
    if aware is None:  # older cryptography without the *_utc accessors
        legacy = getattr(cert, name)
        aware = legacy if legacy.tzinfo is not None else legacy.replace(tzinfo=UTC)
    return _to_naive_utc(aware)


def parse_public_certificate(pem: str) -> ParsedCertificate:
    """Parse a PEM public certificate into CN/SAN/serial/validity/fingerprint.

    Raises :class:`CertificateInputError` for empty input, any private-key material,
    non-PEM input, invalid certificates, or oversized payloads. The input is never echoed.
    """
    if not isinstance(pem, str) or not pem.strip():
        raise CertificateInputError("证书 PEM 不能为空")
    raw = pem.encode("utf-8", errors="strict")
    if len(raw) > MAX_PEM_BYTES:
        raise CertificateInputError("证书 PEM 超过大小上限")
    upper = pem.upper()
    if "PRIVATE KEY" in upper:
        raise CertificateInputError("输入包含私钥材料（PRIVATE KEY），仅接受公共证书 PEM")
    if "-----BEGIN CERTIFICATE-----" not in pem or "-----END CERTIFICATE-----" not in pem:
        raise CertificateInputError("仅接受 PEM 编码的 X.509 公共证书")
    try:
        cert = x509.load_pem_x509_certificate(raw)
    except Exception as exc:  # noqa: BLE001 - normalize every parse failure to a safe message
        raise CertificateInputError("PEM 公共证书解析失败") from exc

    subjects = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    subject_cn = str(subjects[0].value) if subjects else ""
    sans: List[str] = []
    try:
        san_ext = cast(
            x509.SubjectAlternativeName,
            cert.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME).value,
        )
        sans.extend(str(v) for v in san_ext.get_values_for_type(x509.DNSName))
        sans.extend(str(v) for v in san_ext.get_values_for_type(x509.IPAddress))
        sans.extend(str(v) for v in san_ext.get_values_for_type(x509.RFC822Name))
    except x509.ExtensionNotFound:
        pass

    der = cert.public_bytes(serialization.Encoding.DER)
    public_pem = cert.public_bytes(serialization.Encoding.PEM).decode("ascii")
    return ParsedCertificate(
        subject_cn=subject_cn,
        san=sans,
        serial_hex=format(cert.serial_number, "X"),
        serial_decimal=str(cert.serial_number),
        not_before=_cert_time(cert, "not_valid_before"),
        not_after=_cert_time(cert, "not_valid_after"),
        fingerprint_sha256=hashlib.sha256(der).hexdigest(),
        public_pem=public_pem,
    )
