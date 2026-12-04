"""Extra filesystem tool component package."""

from magirunes.tools.fs_extra.component import apply
from magirunes.tools.fs_extra.handlers import (
    handle_delete_file,
    handle_list_directory,
)

__all__ = ["apply", "handle_delete_file", "handle_list_directory"]
