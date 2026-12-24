"""Verified subscription and metered text calls.

Each call probes the preferred subscription again so a reset takes effect on
the very next call. Never log raw process output or prompts.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import uuid

from accounts import LEDGER, Ledger, SpendingUnavailable, cents, month_now
from config import CLI_BACKOFF, CLI_TIMEOUT, SUBSCRIPTIONS, WORK
from openai_metered import OpenAIMetered

_METERED_ADAPTER = None
_LEDGER_PATH = LEDGER
_DOTENV_PATH = Path(__file__).resolve().parent.parent / ".env"


class ModelError(RuntimeError):
    pass


def classify(message: str) -> str:
    for category, markers in (
        ("limit", ("429", "rate limit", "usage limit", "quota", "hit your limit", "usage_limit")),
        ("auth", ("401", "403", "login", "log in", "sign in", "logged in", "unauthorized",
                  "authenticat", "invalid token", "api key", "expired")),
        ("network", ("network", "econn", "enotfound", "dns", "connection", "fetch failed", "timeout")),
        ("service", ("overloaded", "502", "503", "504", "internal server error")),
    ):
        if any(marker in message.lower() for marker in markers):
            return category
    return "cli"


def invoke(cmd: list[str], cwd: Path, prompt: str = "") -> str:
    # Allowlist excludes API keys, endpoint overrides, cloud credentials and webhooks.
    env = {k: os.environ[k] for k in ("HOME", "PATH", "LANG", "USER", "TMPDIR") if k in os.environ}
    result = subprocess.run(cmd, cwd=cwd, env=env, input=prompt, encoding="utf-8",
                            capture_output=True, timeout=CLI_TIMEOUT if prompt else 20)
    if result.returncode:
        raise ModelError(classify(result.stderr + "\n" + result.stdout))
    if not result.stdout.strip() and cmd[0] == "claude":
        category = classify(result.stderr)
        raise ModelError("empty" if category == "cli" else category)
    return result.stdout if result.stdout.strip() else result.stderr


def attempt(provider: str, prompt: str, research: bool, cwd: Path) -> dict:
    if provider == "claude":
        auth = json.loads(invoke(["claude", "auth", "status", "--json"], cwd))
        if (auth.get("loggedIn") is not True or auth.get("authMethod") != "claude.ai"
                or auth.get("subscriptionType") not in ("pro", "max")
                or auth.get("apiKeySource") not in (None, "none")):
            raise ModelError("auth")
        tools = "WebSearch,WebFetch" if research else ""
        cmd = ["claude", "-p", "--output-format", "json", "--tools", tools,
               "--no-session-persistence"]
        if research:
            cmd += ["--allowedTools", tools]
        envelope = json.loads(invoke(cmd, cwd, prompt))
        if envelope.get("is_error") or envelope.get("subtype", "success") != "success":
            raise ModelError(classify(str(envelope.get("result", ""))))
        raw = envelope["result"]
    elif provider == "codex":
        if invoke(["codex", "login", "status"], cwd).strip().lower() != "logged in using chatgpt":
            raise ModelError("auth")
        output = cwd / "answer.json"
        cmd = ["codex", "-c", 'forced_login_method="chatgpt"', "-c", 'model_provider="openai"']
        if research:
            cmd.append("--search")
        cmd += ["exec", "--ephemeral", "--skip-git-repo-check", "--sandbox", "read-only",
                "--output-last-message", str(output), "-"]
        invoke(cmd, cwd, prompt)
        raw = output.read_text(encoding="utf-8")
    else:
        raise ModelError("paid or unknown provider disabled")
    payload = json.loads(re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", raw.strip()))
    if not isinstance(payload, dict):
        raise ModelError("invalid_json")
    return payload


def _paid_fallback(prompt: str, research: bool, record_writer: bool) -> dict:
    adapter = _METERED_ADAPTER
    if adapter is None:
        if research:
            raise ModelError("paid_api_research_unmetered")
        adapter = OpenAIMetered(_DOTENV_PATH)
        adapter.verify()
        if adapter.verified and not adapter.supports(prompt, research):
            raise ModelError("paid_api_request_unsupported")
    if getattr(adapter, "verified", False) is not True:
        raise ModelError("subscription_accounts_exhausted; paid_api_adapter_unverified")
    event_id, month = uuid.uuid4().hex, month_now()
    try:
        with Ledger(_LEDGER_PATH) as ledger:
            if not ledger.reserve(event_id, month, adapter.maximum_usd):
                raise SpendingUnavailable("existing_reservation")
            try:
                response = adapter.invoke(prompt, research=research)
            except KeyboardInterrupt:
                ledger.settle(event_id, month, "production", None)
                raise
            except Exception:
                ledger.settle(event_id, month, "production", None)
                raise ModelError("paid_api_attempt_unknown_cost") from None
            actual = response.get("actual_usd") if isinstance(response, dict) else None
            try:
                if actual is not None:
                    cents(actual)
            except ValueError:
                actual = None
            exact = response.get("exact_usd") if actual is not None else None
            ledger.settle(event_id, month, "production", actual, exact_usd=exact)
    except SpendingUnavailable as exc:
        raise ModelError(str(exc)) from None
    if actual is None:
        raise ModelError("paid_api_cost_unknown")
    payload = response.get("payload")
    if not isinstance(payload, dict):
        raise ModelError("invalid_paid_api_payload")
    print("model provider=openai-api fallback=True")
    if record_writer:
        (WORK / "writer.txt").write_text("openai-api", encoding="utf-8")
    return payload


def ask_json(prompt: str, *, research: bool = False, exclude: str | None = None, record_writer: bool = False) -> dict:
    """At most two primary attempts and one fallback. A judge may exclude the writer."""
    if not prompt.strip() or any(p not in ("claude", "codex") for p in SUBSCRIPTIONS):
        raise ModelError("invalid request or paid provider disabled")
    WORK.mkdir(exist_ok=True)
    providers = [p for p in SUBSCRIPTIONS if p != exclude and
                 not (exclude == "openai-api" and p == "codex")]
    limited = set()
    for pos, provider in enumerate(providers):
        attempts = 1 if pos else 2
        for n in range(1, attempts + 1):
            try:
                with tempfile.TemporaryDirectory(dir=WORK.resolve()) as folder:
                    answer = attempt(provider, prompt, research, Path(folder))
                print(f"model provider={provider} fallback={bool(pos)}")
                if record_writer:
                    (WORK / "writer.txt").write_text(provider, encoding="utf-8")
                return answer
            except ModelError as exc:
                reason = str(exc)
            except subprocess.TimeoutExpired:
                reason = "timeout"
            except FileNotFoundError:
                reason = "missing"
            except (ValueError, KeyError, AttributeError, TypeError):
                reason = "invalid_json"
            except OSError:
                reason = "local_io"
            print(f"model provider={provider} attempt={n} failure={reason}", file=sys.stderr)
            if reason == "limit":
                limited.add(provider)
            if reason not in ("timeout", "network", "service", "invalid_json", "empty") or n == attempts:
                break
            time.sleep(CLI_BACKOFF)
    if providers and limited == set(providers) and exclude not in ("codex", "openai-api"):
        return _paid_fallback(prompt, research, record_writer)
    raise ModelError("subscription_model_attempts_exhausted")
