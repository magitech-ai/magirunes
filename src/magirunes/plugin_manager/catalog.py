"""Official magirunes bundle and component catalog (DSH parity).

A *Component* is one atomic Animas unit (`manifest.json` + `apply(ctx)`).
A *Bundle* (`bundle.yaml`) is a user-facing feature that composes one or more
components atomically (e.g., `liveshare` owns `liveshare-owner`,
`liveshare-protocol`, `liveshare-relay`, `liveshare-share-model`). Standalone
components not owned by a multi-component bundle project as 1-component bundles.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from animas.profile_yaml import load_yaml
from magimoire.components.manifest import ComponentManifest

from magirunes.index import REPO_ROOT, ComponentArtifact, scan_components

#: Core profile entry IDs that plugin management itself depends on.
PROTECTED_ENTRY_IDS: frozenset[str] = frozenset(
    {
        "commands",
        "components",
        "credentials",
        "fs",
        "hmr",
        "llm",
        "llm-conduit",
        "loader",
        "plugin-manager",
        "sessions",
        "subprocess",
        "tools",
    }
)

#: Official standalone bundles marked with the Experimental badge.
EXPERIMENTAL_BUNDLES: frozenset[str] = frozenset(
    {
        "codeact-tool",
        "jev-goal-verifier",
        "jev-injection-screen",
        "jev-loop-detector",
        "jev-safety-gate",
        "liveshare",
    }
)

#: Primary optional bundles ranked first on the main Plugins list.
FEATURED_BUNDLES: tuple[str, ...] = (
    "kilo-provider",
    "web-search-tool",
    "mcp-manager",
    "codeact-tool",
    "redaction-guard",
    "truncation-guard",
    "workspace-trust-gate",
)

#: Infrastructure/internal components excluded from end-user Plugins cards.
INTERNAL_BUNDLES: frozenset[str] = frozenset(
    {
        "hmr",
        "plugin-manager",
        "plugin-manager-tool",
    }
)


@dataclass(frozen=True)
class BundleRecord:
    """One user-facing bundle composing one or more Animas components."""

    name: str
    title: str
    version: str
    description: str
    kind: str
    experimental: bool
    listed_by_default: bool
    components: tuple[ComponentManifest, ...]
    path: Path | None = None


def human_title(name: str) -> str:
    """Turn a kebab-case component name into a readable card title."""
    parts = [part for part in name.replace("_", "-").split("-") if part]
    acronyms = {"mcp": "MCP", "okf": "OKF", "otel": "OTel", "fs": "FS", "jev": "Jev"}
    return " ".join(acronyms.get(part.lower(), part.capitalize()) for part in parts)


def official_artifacts(root: Path | None = None) -> dict[str, ComponentArtifact]:
    """Return official shipped magirunes indexed by manifest name."""
    artifacts = scan_components(root or REPO_ROOT)
    return {art.name: art for art in artifacts if art.name not in INTERNAL_BUNDLES}


def official_bundles(root: Path | None = None) -> dict[str, BundleRecord]:
    """Return official Bundles (multi-row bundle.yaml plus 1-row components)."""
    search_root = root or REPO_ROOT
    artifacts = official_artifacts(search_root)
    bundles: dict[str, BundleRecord] = {}
    owned_components: set[str] = set()

    for bundle_file in sorted(search_root.glob("**/bundle.yaml")):
        rel_parts = bundle_file.relative_to(search_root).parts
        if any(p.startswith(".") for p in rel_parts):
            continue
        with bundle_file.open(encoding="utf-8") as stream:
            raw = load_yaml(stream)
        if not isinstance(raw, dict) or not isinstance(raw.get("name"), str):
            continue
        bname = str(raw["name"])
        comp_names = [
            str(c) for c in (raw.get("components") or []) if isinstance(c, str)
        ]
        owns = [str(c) for c in (raw.get("owns") or comp_names) if isinstance(c, str)]
        resolved = tuple(artifacts[c].manifest for c in comp_names if c in artifacts)
        owned_components.update(owns)
        bundles[bname] = BundleRecord(
            name=bname,
            title=str(raw.get("title") or human_title(bname)),
            version=str(raw.get("version") or "0.1.0"),
            description=str(raw.get("description") or ""),
            kind=str(raw.get("kind") or "extension"),
            experimental=bool(raw.get("experimental", bname in EXPERIMENTAL_BUNDLES)),
            listed_by_default=bool(raw.get("listed_by_default", True)),
            components=resolved,
            path=bundle_file.parent,
        )

    for name, art in artifacts.items():
        if name in owned_components or name in bundles:
            continue
        bundles[name] = BundleRecord(
            name=name,
            title=human_title(name),
            version=art.manifest.version,
            description=art.manifest.description,
            kind=art.kind,
            experimental=(
                name in EXPERIMENTAL_BUNDLES or art.manifest.stability == "experimental"
            ),
            listed_by_default=art.manifest.stability != "experimental",
            components=(art.manifest,),
            path=art.path,
        )
    return bundles


def bundle_catalog_entry(bundle: Mapping[str, Any]) -> dict[str, Any]:
    """Project one bundle dict into a compact catalog row."""
    return {
        "name": str(bundle["name"]),
        "title": str(bundle.get("title") or human_title(str(bundle["name"]))),
        "description": str(bundle.get("description") or ""),
        "enabled": bool(bundle.get("enabled", False)),
    }


__all__ = [
    "EXPERIMENTAL_BUNDLES",
    "FEATURED_BUNDLES",
    "INTERNAL_BUNDLES",
    "PROTECTED_ENTRY_IDS",
    "BundleRecord",
    "bundle_catalog_entry",
    "human_title",
    "official_artifacts",
    "official_bundles",
]
