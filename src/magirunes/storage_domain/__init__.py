"""Domain data form for the storage hub."""

from __future__ import annotations

from magirunes.storage_domain.domain import DOMAIN_CHANGED, DomainImpl, KvTableImpl
from magirunes.storage_domain.error import DOMAIN_ERROR_CODES, DomainError
from magirunes.storage_domain.facility import DomainFacility, apply
from magirunes.storage_domain.spec import (
    Validator,
    define_domain,
    descriptor_of,
    domain_table,
)

__all__ = [
    "DOMAIN_CHANGED",
    "DOMAIN_ERROR_CODES",
    "DomainError",
    "DomainFacility",
    "DomainImpl",
    "KvTableImpl",
    "Validator",
    "apply",
    "define_domain",
    "descriptor_of",
    "domain_table",
]
