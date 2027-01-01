"""Minimal async HTTP client for the Biblitide API. Never logs or echoes credentials."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from typing import Any

import httpx

TIMEOUT = 30.0

LEGACY_ENV_NOTICE = (
    "biblitide-mcp: BIBLIOFLOW_URL / BIBLIOFLOW_TOKEN are deprecated; "
    "rename them to BIBLITIDE_URL / BIBLITIDE_TOKEN."
)


def _read(env: dict[str, str], suffix: str) -> tuple[str, bool]:
    """Read BIBLITIDE_<suffix>, falling back to the old BIBLIOFLOW_<suffix>.

    Returns the stripped value and whether it came from the old name. The new name wins when both are set.
    """
    new = env.get(f"BIBLITIDE_{suffix}", "").strip()
    if new:
        return new, False
    old = env.get(f"BIBLIOFLOW_{suffix}", "").strip()
    return old, bool(old)


class ApiError(Exception):
    """An error with a message that is safe and useful to show to the model / user."""


@dataclass(frozen=True)
class Config:
    # Secrets are kept out of repr()/str() so printing or logging a Config never leaks them.
    url: str
    token: str = field(repr=False)
    cf_client_id: str | None = None
    cf_client_secret: str | None = field(default=None, repr=False)

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Config:
        env = dict(os.environ) if env is None else env
        url, url_legacy = _read(env, "URL")
        url = url.rstrip("/")
        token, token_legacy = _read(env, "TOKEN")
        if not url or not token:
            raise ApiError(
                "BIBLITIDE_URL and BIBLITIDE_TOKEN must be set "
                "(BIBLITIDE_URL と BIBLITIDE_TOKEN を環境変数で指定してください。"
                "旧名 BIBLIOFLOW_URL / BIBLIOFLOW_TOKEN も使えます)."
            )
        if not url.startswith(("http://", "https://")):
            raise ApiError("BIBLITIDE_URL must start with http:// or https://")
        if url_legacy or token_legacy:
            print(LEGACY_ENV_NOTICE, file=sys.stderr)
        cf_id = env.get("CF_ACCESS_CLIENT_ID", "").strip() or None
        cf_secret = env.get("CF_ACCESS_CLIENT_SECRET", "").strip() or None
        if bool(cf_id) != bool(cf_secret):
            raise ApiError("Set both CF_ACCESS_CLIENT_ID and CF_ACCESS_CLIENT_SECRET, or neither.")
        return cls(url=url, token=token, cf_client_id=cf_id, cf_client_secret=cf_secret)


def _detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return ""
    detail = body.get("detail") if isinstance(body, dict) else None
    return detail if isinstance(detail, str) else ""


class BiblioflowClient:
    def __init__(self, config: Config, transport: httpx.AsyncBaseTransport | None = None) -> None:
        headers = {"Authorization": f"Bearer {config.token}", "Accept": "application/json"}
        if config.cf_client_id and config.cf_client_secret:
            headers["CF-Access-Client-Id"] = config.cf_client_id
            headers["CF-Access-Client-Secret"] = config.cf_client_secret
        self._http = httpx.AsyncClient(
            base_url=config.url + "/api/v1",
            headers=headers,
            timeout=TIMEOUT,
            follow_redirects=False,  # an Access login redirect must not be followed (or sent credentials)
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _send(
        self, method: str, path: str, *, params: dict[str, Any] | None = None, json: Any = None, text: bool = False
    ) -> tuple[Any, httpx.Headers]:
        clean = {k: v for k, v in (params or {}).items() if v is not None}
        try:
            response = await self._http.request(method, path, params=clean, json=json)
        except httpx.TimeoutException:
            raise ApiError(
                "The Biblitide server did not answer in time (サーバーが時間内に応答しませんでした)."
            ) from None
        except httpx.HTTPError as exc:
            raise ApiError(
                f"Could not reach the Biblitide server: {type(exc).__name__} (サーバーに接続できません)."
            ) from None
        return self._check(response, text=text), response.headers

    async def request(self, method: str, path: str, *, params: dict[str, Any] | None = None, json: Any = None) -> Any:
        return (await self._send(method, path, params=params, json=json))[0]

    @staticmethod
    def _check(response: httpx.Response, *, text: bool = False) -> Any:
        status = response.status_code
        if 300 <= status < 400:
            raise ApiError(
                "Redirected to a login page: Cloudflare Access is blocking the request. Set CF_ACCESS_CLIENT_ID and "
                "CF_ACCESS_CLIENT_SECRET to a service token that the policy allows "
                "(Access のログイン画面に飛ばされました。サービストークンを CF_ACCESS_CLIENT_ID / "
                "CF_ACCESS_CLIENT_SECRET に設定してください)."
            )
        if status == 401:
            detail = _detail(response)
            if detail == "Token expired":
                raise ApiError(
                    "Authentication failed: the token has expired. Create a new token in Settings and update "
                    "BIBLITIDE_TOKEN (トークンの期限が切れています。設定画面で作り直してください)."
                )
            if detail == "Token revoked":
                raise ApiError(
                    "Authentication failed: the token has been revoked. Create a new token in Settings and update "
                    "BIBLITIDE_TOKEN (トークンは失効しています。設定画面で作り直してください)."
                )
            raise ApiError(
                "Authentication failed: the token is invalid, revoked or expired "
                "(認証に失敗しました。トークンが無効・失効・期限切れです)."
            )
        if status == 403:
            detail = _detail(response)
            hint = f" ({detail})" if detail else ""
            raise ApiError(
                f"Forbidden{hint}: the token lacks the required scope (read:papers or write:papers), or the "
                "request was blocked by Cloudflare Access "
                "(権限がありません。トークンのスコープ、または Cloudflare Access を確認してください)."
            )
        if status == 404:
            raise ApiError("Not found, or you have no access to it (見つからないか、アクセス権がありません).")
        if status == 429:
            retry = response.headers.get("retry-after")
            wait = f" Retry after {retry} s." if retry else ""
            raise ApiError(f"Rate limited.{wait} (リクエストが多すぎます。しばらく待ってください)")
        if status == 422:
            detail = _detail(response)
            raise ApiError(f"Invalid request: {detail or 'validation failed'} (リクエストが不正です).")
        if status >= 400:
            raise ApiError(f"Biblitide returned HTTP {status} (サーバーエラー).")
        if text:
            if not response.headers.get("content-type", "").startswith("text/plain"):
                raise ApiError(
                    "The server did not answer with text; check BIBLITIDE_URL "
                    "(テキストではない応答です。BIBLITIDE_URL を確認してください)."
                )
            return response.text
        if "json" not in response.headers.get("content-type", ""):
            raise ApiError(
                "The server did not answer with JSON; check BIBLITIDE_URL "
                "(JSON ではない応答です。BIBLITIDE_URL を確認してください)."
            )
        return response.json()

    async def get(self, path: str, **params: Any) -> Any:
        return await self.request("GET", path, params=params)

    async def get_with_headers(self, path: str, **params: Any) -> tuple[Any, httpx.Headers]:
        """Like ``get`` but also returns the response headers (search reports degraded mode there)."""
        return await self._send("GET", path, params=params)

    async def get_text(self, path: str, **params: Any) -> tuple[str, httpx.Headers]:
        """A ``text/plain`` answer (a formatted bibliography) and its headers."""
        return await self._send("GET", path, params=params, text=True)

    async def post(self, path: str, json: Any) -> Any:
        return await self.request("POST", path, json=json)
