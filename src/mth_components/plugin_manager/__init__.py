"""Core profile plugin and bundle management (Python + uv)."""

from __future__ import annotations

from mth_components.plugin_manager.catalog import (
    EXPERIMENTAL_BUNDLES,
    FEATURED_BUNDLES,
    PROTECTED_ENTRY_IDS,
    BundleRecord,
    bundle_catalog_entry,
    human_title,
    official_artifacts,
    official_bundles,
)
from mth_components.plugin_manager.service import PluginManager
from mth_components.plugin_manager.types import (
    PLUGIN_MANAGER_ERROR_CODES,
    InvalidInstallSpecError,
    ManagementFailure,
    PluginManagerError,
    RemoteError,
)
from mth_components.plugin_manager.uv_runner import (
    classify_spec,
    classify_uv_failure,
    load_component_manifest,
    run_uv_install,
)

__all__ = [
    "EXPERIMENTAL_BUNDLES",
    "FEATURED_BUNDLES",
    "PLUGIN_MANAGER_ERROR_CODES",
    "PROTECTED_ENTRY_IDS",
    "BundleRecord",
    "InvalidInstallSpecError",
    "ManagementFailure",
    "PluginManager",
    "PluginManagerError",
    "RemoteError",
    "bundle_catalog_entry",
    "classify_spec",
    "classify_uv_failure",
    "human_title",
    "load_component_manifest",
    "official_artifacts",
    "official_bundles",
    "run_uv_install",
]
