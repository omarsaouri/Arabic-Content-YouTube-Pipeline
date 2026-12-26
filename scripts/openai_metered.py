"""In-process HTTPS transport and usage pricing for the paid text fallback."""
from __future__ import annotations

from contextlib import closing
from decimal import Decimal, ROUND_CEILING
from http.client import HTTPException, HTTPSConnection
import json
from pathlib import Path
import re
import shlex

from config import (CLI_TIMEOUT, OPENAI_CACHED_PRICE, OPENAI_INPUT_PRICE,
                    OPENAI_MAX_OUTPUT_TOKENS, OPENAI_MODEL, OPENAI_OUTPUT_PRICE)

HOST = "api.openai.com"
# Reserve at the full uncached input threshold. Limit plain text to well below
# it even at one token per byte, leaving room for server framing.
INPUT_TOKEN_CEILING = 272_000
MAX_PROMPT_BYTES = 128_000
CENT = Decimal("0.01")
INSTRUCTIONS = "Return only the requested JSON object."


class OpenAIHTTPError(RuntimeError):
    def __init__(self, status: int):
        super().__init__("openai_http_failure")
        self.status = status


def _read_key(path: Path) -> str | None:
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            match = re.fullmatch(r"\s*(?:export\s+)?OPENAI_API_KEY=(.*)", line)
            if match:
                values = shlex.split(match[1], comments=True)
                if len(values) == 1 and re.fullmatch(r"[A-Za-z0-9_-]+", values[0]):
                    return values[0]
                return None
    except (OSError, ValueError):
        return None
    return None


def _request(method: str, path: str, key: str, body: dict | None = None) -> dict:
    # Fixed origin, TLS validation, no redirects, proxies or transport retries.
    with closing(HTTPSConnection(HOST, timeout=CLI_TIMEOUT if body else 20)) as connection:
        connection.request(method, path, json.dumps(body) if body else None, {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        })
        response = connection.getresponse()
        if response.status != 200:
            raise OpenAIHTTPError(response.status)
        data = json.loads(response.read())
        if not isinstance(data, dict):
            raise ValueError("openai_invalid_response")
        return data


def _usage_cost(data: dict) -> Decimal | None:
    if data.get("model") != OPENAI_MODEL or data.get("service_tier") != "default":
        return None
    try:
        usage = data["usage"]
        input_tokens = usage["input_tokens"]
        output_tokens = usage["output_tokens"]
        cached_tokens = usage["input_tokens_details"]["cached_tokens"]
        total_tokens = usage["total_tokens"]
    except (KeyError, TypeError):
        return None
    if (any(type(count) is not int for count in (input_tokens, output_tokens, cached_tokens, total_tokens))
            or not 0 <= cached_tokens <= input_tokens <= INPUT_TOKEN_CEILING
            or not 0 <= output_tokens <= OPENAI_MAX_OUTPUT_TOKENS
            or total_tokens != input_tokens + output_tokens):
        return None
    return ((input_tokens - cached_tokens) * OPENAI_INPUT_PRICE
            + cached_tokens * OPENAI_CACHED_PRICE
            + output_tokens * OPENAI_OUTPUT_PRICE) / 1_000_000


def _payload(data: dict, key: str) -> dict | None:
    if data.get("status") != "completed":
        return None
    try:
        parts = [part for item in data["output"] if item["type"] == "message"
                 for part in item["content"]]
        if any(part["type"] != "output_text" for part in parts):
            return None
        value = json.loads("".join(part["text"] for part in parts))
        if isinstance(value, dict) and key not in json.dumps(value):
            return value
    except (KeyError, TypeError, ValueError):
        pass
    return None


class OpenAIMetered:
    maximum_usd = str(((INPUT_TOKEN_CEILING * OPENAI_INPUT_PRICE
                        + OPENAI_MAX_OUTPUT_TOKENS * OPENAI_OUTPUT_PRICE) / 1_000_000)
                      .quantize(CENT, rounding=ROUND_CEILING))

    def __init__(self, env_file: Path):
        self._key = _read_key(env_file)
        self.verified = False

    def verify(self) -> str | None:
        """Check model metadata and return a safe diagnostic on failure."""
        self.verified = False
        if self._key is None:
            return "missing or invalid OPENAI_API_KEY in local .env"
        try:
            model = _request("GET", f"/v1/models/{OPENAI_MODEL}", self._key)
        except OpenAIHTTPError as exc:
            if exc.status == 401:
                return "HTTP 401: OpenAI rejected the key"
            if exc.status in (403, 404):
                return f"HTTP {exc.status}: pinned model is not accessible to this key"
            return f"HTTP {exc.status}: OpenAI model lookup failed"
        except (OSError, HTTPException):
            return "network or TLS failure contacting api.openai.com"
        except ValueError:
            return "invalid model metadata response"
        if model.get("id") != OPENAI_MODEL or model.get("object") != "model":
            return "invalid model metadata response"
        self.verified = True
        return None

    def supports(self, prompt: str, research: bool) -> bool:
        # Web search carries separate charges and has no verified ceiling here.
        return (self._key is not None and not research
                and len(prompt.encode("utf-8")) <= MAX_PROMPT_BYTES
                and self._key not in prompt)

    def invoke(self, prompt: str, *, research: bool) -> dict:
        if not self.verified or not self.supports(prompt, research):
            raise RuntimeError("openai_request_unverified")
        try:
            data = _request("POST", "/v1/responses", self._key, {
                "model": OPENAI_MODEL,
                "input": prompt,
                "instructions": INSTRUCTIONS,
                "max_output_tokens": OPENAI_MAX_OUTPUT_TOKENS,
                "service_tier": "default",
                "store": False,
                "text": {"format": {"type": "json_object"}},
            })
        except Exception:
            raise RuntimeError("openai_response_unavailable") from None
        actual = _usage_cost(data)
        if actual is None:
            return {"actual_usd": None}
        return {
            "actual_usd": str(actual.quantize(CENT, rounding=ROUND_CEILING)),
            "exact_usd": str(actual),
            "payload": _payload(data, self._key),
        }


def check_model_access(env_file: Path) -> int:
    failure = OpenAIMetered(env_file).verify()
    if failure is not None:
        print(f"FAIL: OpenAI model access ({OPENAI_MODEL}): {failure}")
        return 1
    print(f"PASS: OpenAI model access ({OPENAI_MODEL})")
    return 0


if __name__ == "__main__":
    raise SystemExit(check_model_access(Path(__file__).resolve().parents[1] / ".env"))
