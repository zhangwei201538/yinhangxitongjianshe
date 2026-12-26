"""Strict request/response DTOs for the D-88 master-data registry.

Inbound models forbid unknown fields, trim strings and normalize master codes to
canonical uppercase. Status and level fields are closed enums. PATCH bodies may update
only mutable business fields; ``code`` is distinct from the immutable integer ``id``.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Annotated, Optional

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

MASTER_CODE_MAX_LENGTH = 64
MASTER_NAME_MAX_LENGTH = 200
MASTER_DESCRIPTION_MAX_LENGTH = 4000
MASTER_OWNER_MAX_LENGTH = 128
MASTER_CONTACT_REF_MAX_LENGTH = 256
MASTER_OWNER_USERNAME_MAX_LENGTH = 128

_CODE_RE = re.compile(r"^[A-Z][A-Z0-9]*(?:[._-][A-Z0-9]+)*$")


class MasterStatus(StrEnum):
    active = "active"
    inactive = "inactive"


class RiskLevel(StrEnum):
    low = "low"
    medium = "medium"
    high = "high"
    critical = "critical"


class ServiceCriticality(StrEnum):
    low = "low"
    medium = "medium"
    high = "high"
    critical = "critical"


def normalize_master_code(value: object) -> str:
    """Trim, uppercase and validate a master-data code.

    Codes start with an ASCII letter and use uppercase letters, digits and single
    ``.``/``_``/``-`` separators between alphanumeric segments.
    """

    if not isinstance(value, str):
        raise ValueError("code 必须是字符串")
    normalized = value.strip().upper()
    if not 2 <= len(normalized) <= MASTER_CODE_MAX_LENGTH:
        raise ValueError(f"code 长度必须为 2..{MASTER_CODE_MAX_LENGTH}")
    if not _CODE_RE.fullmatch(normalized):
        raise ValueError("code 须以字母开头，仅含字母、数字及单个 . _ - 分隔符")
    return normalized


MasterCode = Annotated[str, BeforeValidator(normalize_master_code)]
PositiveId = Annotated[int, Field(strict=True, ge=1)]

_STRICT_CONFIG = ConfigDict(extra="forbid", str_strip_whitespace=True)
_RESPONSE_CONFIG = ConfigDict(extra="forbid")


class OrganizationCreate(BaseModel):
    model_config = _STRICT_CONFIG

    code: MasterCode
    name: str = Field(..., min_length=1, max_length=MASTER_NAME_MAX_LENGTH)
    parent_id: Optional[PositiveId] = None
    status: MasterStatus = MasterStatus.active
    owner: str = Field("", max_length=MASTER_OWNER_MAX_LENGTH)
    description: str = Field("", max_length=MASTER_DESCRIPTION_MAX_LENGTH)


class OrganizationUpdate(BaseModel):
    model_config = _STRICT_CONFIG

    code: Optional[MasterCode] = None
    name: Optional[str] = Field(None, min_length=1, max_length=MASTER_NAME_MAX_LENGTH)
    parent_id: Optional[PositiveId] = None
    status: Optional[MasterStatus] = None
    owner: Optional[str] = Field(None, max_length=MASTER_OWNER_MAX_LENGTH)
    description: Optional[str] = Field(None, max_length=MASTER_DESCRIPTION_MAX_LENGTH)

    @model_validator(mode="after")
    def _validate_patch_shape(self) -> OrganizationUpdate:
        if not self.model_fields_set:
            raise ValueError("至少提供一个可更新字段")
        for field_name in ("code", "name", "status", "owner", "description"):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} 不能为 null；清空文本请传空字符串")
        return self


class VendorCreate(BaseModel):
    model_config = _STRICT_CONFIG

    code: MasterCode
    name: str = Field(..., min_length=1, max_length=MASTER_NAME_MAX_LENGTH)
    status: MasterStatus = MasterStatus.active
    risk_level: RiskLevel = RiskLevel.medium
    contact_ref: str = Field("", max_length=MASTER_CONTACT_REF_MAX_LENGTH)
    description: str = Field("", max_length=MASTER_DESCRIPTION_MAX_LENGTH)


class VendorUpdate(BaseModel):
    model_config = _STRICT_CONFIG

    code: Optional[MasterCode] = None
    name: Optional[str] = Field(None, min_length=1, max_length=MASTER_NAME_MAX_LENGTH)
    status: Optional[MasterStatus] = None
    risk_level: Optional[RiskLevel] = None
    contact_ref: Optional[str] = Field(None, max_length=MASTER_CONTACT_REF_MAX_LENGTH)
    description: Optional[str] = Field(None, max_length=MASTER_DESCRIPTION_MAX_LENGTH)

    @model_validator(mode="after")
    def _validate_patch_shape(self) -> VendorUpdate:
        if not self.model_fields_set:
            raise ValueError("至少提供一个可更新字段")
        for field_name in ("code", "name", "status", "risk_level", "contact_ref", "description"):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} 不能为 null；清空文本请传空字符串")
        return self


class ServiceCatalogCreate(BaseModel):
    model_config = _STRICT_CONFIG

    code: MasterCode
    name: str = Field(..., min_length=1, max_length=MASTER_NAME_MAX_LENGTH)
    description: str = Field("", max_length=MASTER_DESCRIPTION_MAX_LENGTH)
    criticality: ServiceCriticality = ServiceCriticality.medium
    status: MasterStatus = MasterStatus.active
    owning_org_id: PositiveId
    vendor_id: PositiveId
    owner_username: str = Field("", max_length=MASTER_OWNER_USERNAME_MAX_LENGTH)


class ServiceCatalogUpdate(BaseModel):
    model_config = _STRICT_CONFIG

    code: Optional[MasterCode] = None
    name: Optional[str] = Field(None, min_length=1, max_length=MASTER_NAME_MAX_LENGTH)
    description: Optional[str] = Field(None, max_length=MASTER_DESCRIPTION_MAX_LENGTH)
    criticality: Optional[ServiceCriticality] = None
    status: Optional[MasterStatus] = None
    owning_org_id: Optional[PositiveId] = None
    vendor_id: Optional[PositiveId] = None
    owner_username: Optional[str] = Field(None, max_length=MASTER_OWNER_USERNAME_MAX_LENGTH)

    @model_validator(mode="after")
    def _validate_patch_shape(self) -> ServiceCatalogUpdate:
        if not self.model_fields_set:
            raise ValueError("至少提供一个可更新字段")
        for field_name in (
            "code",
            "name",
            "description",
            "criticality",
            "status",
            "owning_org_id",
            "vendor_id",
            "owner_username",
        ):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} 不能为 null")
        return self


class OrganizationOut(BaseModel):
    model_config = _RESPONSE_CONFIG

    id: int
    code: str
    name: str
    parent_id: Optional[int]
    status: MasterStatus
    owner: str
    description: str
    created_by: str
    created_at: str
    updated_at: str


class OrganizationListOut(BaseModel):
    model_config = _RESPONSE_CONFIG

    items: list[OrganizationOut]
    total: int
    page: int
    page_size: int


class VendorOut(BaseModel):
    model_config = _RESPONSE_CONFIG

    id: int
    code: str
    name: str
    status: MasterStatus
    risk_level: RiskLevel
    contact_ref: str
    description: str
    created_by: str
    created_at: str
    updated_at: str


class VendorListOut(BaseModel):
    model_config = _RESPONSE_CONFIG

    items: list[VendorOut]
    total: int
    page: int
    page_size: int


class ServiceCatalogOut(BaseModel):
    model_config = _RESPONSE_CONFIG

    id: int
    code: str
    name: str
    description: str
    criticality: ServiceCriticality
    status: MasterStatus
    owning_org_id: int
    vendor_id: int
    owner_username: str
    created_by: str
    created_at: str
    updated_at: str


class ServiceCatalogListOut(BaseModel):
    model_config = _RESPONSE_CONFIG

    items: list[ServiceCatalogOut]
    total: int
    page: int
    page_size: int


# Explicit aliases keep imports readable for callers that prefer the ``Master*`` prefix.
MasterOrganizationCreate = OrganizationCreate
MasterOrganizationUpdate = OrganizationUpdate
MasterOrganizationOut = OrganizationOut
MasterOrganizationListOut = OrganizationListOut
MasterVendorCreate = VendorCreate
MasterVendorUpdate = VendorUpdate
MasterVendorOut = VendorOut
MasterVendorListOut = VendorListOut
MasterServiceCatalogCreate = ServiceCatalogCreate
MasterServiceCatalogUpdate = ServiceCatalogUpdate
MasterServiceCatalogOut = ServiceCatalogOut
MasterServiceCatalogListOut = ServiceCatalogListOut
EntityStatus = MasterStatus
VendorRiskLevel = RiskLevel
CriticalityLevel = ServiceCriticality

__all__ = [
    "MASTER_CODE_MAX_LENGTH",
    "MASTER_NAME_MAX_LENGTH",
    "MASTER_DESCRIPTION_MAX_LENGTH",
    "MASTER_OWNER_MAX_LENGTH",
    "MASTER_CONTACT_REF_MAX_LENGTH",
    "MASTER_OWNER_USERNAME_MAX_LENGTH",
    "MasterStatus",
    "RiskLevel",
    "ServiceCriticality",
    "EntityStatus",
    "VendorRiskLevel",
    "CriticalityLevel",
    "normalize_master_code",
    "OrganizationCreate",
    "OrganizationUpdate",
    "OrganizationOut",
    "OrganizationListOut",
    "VendorCreate",
    "VendorUpdate",
    "VendorOut",
    "VendorListOut",
    "ServiceCatalogCreate",
    "ServiceCatalogUpdate",
    "ServiceCatalogOut",
    "ServiceCatalogListOut",
    "MasterOrganizationCreate",
    "MasterOrganizationUpdate",
    "MasterOrganizationOut",
    "MasterOrganizationListOut",
    "MasterVendorCreate",
    "MasterVendorUpdate",
    "MasterVendorOut",
    "MasterVendorListOut",
    "MasterServiceCatalogCreate",
    "MasterServiceCatalogUpdate",
    "MasterServiceCatalogOut",
    "MasterServiceCatalogListOut",
]
