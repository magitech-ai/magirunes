# ruff: noqa: E501, RUF001
"""DeepSeek Fetch API provider: page Markdown in one direct request.

Ports ``packages/web/web-deepseek-api/src/fetch.ts`` from the pinned dsh
reference.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast

from mth_components.web_deepseek.transport import (
    DeepSeekWebAuth,
    DeepSeekWebGuidance,
    WebRequest,
    default_http_post,
    dispatch_deepseek_web,
    has_deepseek_web_credential,
    invalid_response,
    is_deepseek_web_auth_ready,
    is_record,
)

DEEPSEEK_FETCH_API_PROVIDER_ID = "deepseek-fetch-api"

DESCRIPTION: dict[str, str] = {
    "en": "Can't reach intranet or local addresses. Incurs charges, paid by the account or API key chosen under Billing.",
    "zh": "无法访问内网和本机。会产生费用，由「计费方式」选定的账号或 API Key 支付。",
    "ja": "イントラネットやローカルのアドレスにはアクセスできません。料金が発生し、「課金方法」で選んだアカウントまたは API キーに請求されます。",
    "es": "No puede acceder a direcciones de la intranet ni locales. Genera cargos, que paga la cuenta o la clave de API elegida en Facturación.",
    "fr": "N'accède pas aux adresses intranet ou locales. Entraîne des frais, payés par le compte ou la clé API choisi dans Facturation.",
    "de": "Erreicht keine Intranet- oder lokalen Adressen. Verursacht Kosten, die das unter Abrechnung gewählte Konto oder der API-Schlüssel trägt.",
    "ru": "Адреса интрасети и локальные адреса недоступны. Услуга платная: оплата идёт с аккаунта или ключа API, выбранного в разделе «Оплата».",
    "pt": "Não acessa endereços da intranet nem locais. Gera cobranças, pagas pela conta ou chave de API escolhida em Cobrança.",
}


def _decode(payload: Any, url: str) -> dict[str, Any]:
    if not is_record(payload) or not isinstance(payload.get("content"), str):
        raise invalid_response()
    return {
        "url": url,
        "statusCode": 200,
        "body": {"kind": "text", "content": payload["content"]},
        "truncated": False,
    }


class DeepSeekFetchApiProvider:
    """Fetch provider over the DeepSeek Fetch API."""

    id = DEEPSEEK_FETCH_API_PROVIDER_ID
    description = DESCRIPTION
    title: str | None = None

    def __init__(self, resolve_options: Callable[[], dict[str, Any]]) -> None:
        self._resolve_options = resolve_options

    def available(self) -> bool:
        """Whether a credential can serve a fetch."""
        return has_deepseek_web_credential(self._resolve_options()["auth"])

    async def ready(self, llm_provider: str | None = None) -> bool:
        """Whether the next fetch would find a credential."""
        return await is_deepseek_web_auth_ready(self._resolve_options()["auth"])

    async def fetch(
        self, request: dict[str, Any], signal: Any = None
    ) -> dict[str, Any]:
        """Fetch one page's Markdown with a single settings snapshot."""
        options = self._resolve_options()
        url = request["url"]
        auth: DeepSeekWebAuth = options["auth"]
        guidance: DeepSeekWebGuidance = options["guidance"]
        return cast(
            "dict[str, Any]",
            await dispatch_deepseek_web(
                auth,
                WebRequest(
                    body={"url": url},
                    decode=lambda payload: _decode(payload, url),
                    guidance=guidance,
                    http_post=options.get("http_post") or default_http_post,
                ),
                signal,
            ),
        )


__all__ = ["DEEPSEEK_FETCH_API_PROVIDER_ID", "DESCRIPTION", "DeepSeekFetchApiProvider"]
