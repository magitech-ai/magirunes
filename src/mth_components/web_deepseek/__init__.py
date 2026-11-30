"""DeepSeek Web search and fetch providers (opt-in marketplace components).

Rows 89 and 90 of the parity ledger: ``web-search-deepseek`` and
``web-deepseek-api``. The harness ``ctx.web`` seam stays provider-neutral;
these providers mount only through an opt-in component row.
"""

from __future__ import annotations

from mth_components.web_deepseek.component import apply
from mth_components.web_deepseek.fetch_api import (
    DEEPSEEK_FETCH_API_PROVIDER_ID,
    DeepSeekFetchApiProvider,
)
from mth_components.web_deepseek.native_search import (
    DEEPSEEK_PROVIDER_ID,
    DeepSeekSearchProvider,
    citation_snippets,
    map_anthropic_response,
)
from mth_components.web_deepseek.search_api import (
    DEEPSEEK_SEARCH_API_PROVIDER_ID,
    DeepSeekSearchApiProvider,
    map_search_response,
)
from mth_components.web_deepseek.transport import (
    DeepSeekWebAuth,
    DeepSeekWebGuidance,
    HttpResponse,
    MisconfiguredSource,
    dispatch_deepseek_web,
    has_deepseek_web_credential,
    is_deepseek_web_auth_ready,
)

__all__ = [
    "DEEPSEEK_FETCH_API_PROVIDER_ID",
    "DEEPSEEK_PROVIDER_ID",
    "DEEPSEEK_SEARCH_API_PROVIDER_ID",
    "DeepSeekFetchApiProvider",
    "DeepSeekSearchApiProvider",
    "DeepSeekSearchProvider",
    "DeepSeekWebAuth",
    "DeepSeekWebGuidance",
    "HttpResponse",
    "MisconfiguredSource",
    "apply",
    "citation_snippets",
    "dispatch_deepseek_web",
    "has_deepseek_web_credential",
    "is_deepseek_web_auth_ready",
    "map_anthropic_response",
    "map_search_response",
]
