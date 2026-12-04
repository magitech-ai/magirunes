"""Settings forms component."""

from __future__ import annotations

from magirunes.settings.service import (
    SETTINGS_UPDATED,
    SettingsConflictError,
    SettingsService,
)

__all__ = ["SETTINGS_UPDATED", "SettingsConflictError", "SettingsService"]
