"""Verified subscription text calls. Never log raw process output or prompts.

Each call probes the preferred subscription again so a reset takes effect on
the very next call. The paid API route has no authenticated production adapter;
exhausting both subscriptions fails closed instead of silently billing an API.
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

from config import CLI_BACKOFF, CLI_TIMEOUT, SUBSCRIPTIONS, WORK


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


def ask_json(prompt: str, *, research: bool = False, exclude: str | None = None, record_writer: bool = False) -> dict:
    """At most two primary attempts and one fallback. A judge may exclude the writer."""
    if not prompt.strip() or any(p not in ("claude", "codex") for p in SUBSCRIPTIONS):
        raise ModelError("invalid request or paid provider disabled")
    WORK.mkdir(exist_ok=True)
    providers = [p for p in SUBSCRIPTIONS if p != exclude]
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
            if reason not in ("timeout", "network", "service", "invalid_json", "empty") or n == attempts:
                break
            time.sleep(CLI_BACKOFF)
    raise ModelError("subscription_accounts_exhausted; paid_api_adapter_unverified")
