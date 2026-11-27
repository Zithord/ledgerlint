"""Explicitly opt-in DeepSeek HTTP adapter using only the standard library."""

import json
import logging
import os
from collections.abc import Callable
from urllib.request import Request, urlopen

_URL = "https://api.deepseek.com/chat/completions"
_TOKEN_FIELDS = ("prompt_tokens", "completion_tokens", "total_tokens")
_LOG = logging.getLogger(__name__)
_Transport = Callable[[Request, float], bytes]


class DeepSeekError(RuntimeError):
    """A request or response failure without sensitive provider details."""


def _send(request: Request, timeout: float) -> bytes:
    with urlopen(request, timeout=timeout) as response:
        return response.read()


class DeepSeekProvider:
    """Complete prompts through DeepSeek only when explicitly constructed and called."""

    __slots__ = ("_api_key", "_model", "_timeout", "_transport")

    def __init__(
        self,
        *,
        model: str = "deepseek-chat",
        timeout: float = 30.0,
        transport: _Transport = _send,
    ) -> None:
        """Read the API key from DEEPSEEK_API_KEY, without making a request."""
        key = os.environ.get("DEEPSEEK_API_KEY", "")
        if not key.strip():
            raise ValueError("DEEPSEEK_API_KEY must be set to use DeepSeekProvider.")
        self._api_key = key
        self._model = model
        self._timeout = timeout
        self._transport = transport

    def complete(self, prompt: str, *, temperature: float) -> str:
        """Return the model text and log only validated token counts, if present."""
        completion = self._request_completion(prompt, temperature)
        if completion is None:
            raise DeepSeekError(
                "DeepSeek request failed or returned an invalid response."
            )
        content, usage = completion
        if isinstance(usage, dict):
            counts = tuple(usage.get(field) for field in _TOKEN_FIELDS)
            if all(type(count) is int and count >= 0 for count in counts):
                _LOG.info("DeepSeek tokens: prompt=%d completion=%d total=%d", *counts)
        return content

    def _request_completion(
        self, prompt: str, temperature: float
    ) -> tuple[str, object] | None:
        try:
            request = Request(
                _URL,
                data=json.dumps(
                    {
                        "model": self._model,
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": temperature,
                        "response_format": {"type": "json_object"},
                    },
                    allow_nan=False,
                ).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            # Do not forward the authorization header on redirects.
            request.add_unredirected_header("Authorization", f"Bearer {self._api_key}")
            body = json.loads(self._transport(request, self._timeout))
            content = body["choices"][0]["message"]["content"]
            return (content, body.get("usage")) if isinstance(content, str) else None
        except Exception:  # noqa: BLE001
            # Never forward an exception (including its context) from the transport
            # or response decoder, where secrets or prompt text could appear.
            return None
