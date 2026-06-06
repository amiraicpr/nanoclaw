"""Drop-in for `anthropic.Anthropic` that shells out to `claude -p`.

Why: Shakhruz's Mac Studio has Claude Code installed and logged in. Using
`claude -p` lets the analytics pipeline reuse the existing Claude Code
subscription (Pro/Max) instead of needing a separate ANTHROPIC_API_KEY
with paid credits.

Cost note: each call still loads ~25k tokens of Claude Code system prompt.
The 5-min ephemeral cache reuses it across consecutive calls so the
per-call cost-equivalent drops to ~$0.001 after the first. Rate limits
are bound to the Claude Code subscription, NOT direct-API limits.

Trade-offs vs direct API:
- ~5-6s wall-clock per call (vs ~0.5s direct)
- Subject to subscription rate limits (5-hour windows)
- Output sometimes wrapped in ```json fences (we strip them)
- No streaming, no tool-use (we don't need either)

Usage mirrors the Anthropic SDK enough that `analyze_post()` works
unmodified:

    client = ClaudeCliClient()
    response = client.messages.create(model=..., max_tokens=..., messages=[...])
    text = response.content[0].text
    response.stop_reason  # 'end_turn' or 'max_tokens'

Only the `messages.create()` shape and the response fields we actually
read are stubbed — this is not a complete SDK reimplementation.
"""
import json
import logging
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

# `claude -p` resolves the user's logged-in subscription via Claude Code's
# auth (macOS keychain or ~/.claude/). We don't need to inject anything;
# the binary picks it up.
def _resolve_claude_bin() -> str:
    """Resolve the `claude` binary to an absolute path.

    The analytics cron runs under launchd, whose PATH does NOT include the
    Claude Code install dir (`~/.local/bin`) or the cmux-bundled binary. A
    bare "claude" then fails with FileNotFoundError, silently killing the
    analysis step. Resolve explicitly: env override -> PATH -> known install
    locations.
    """
    override = os.environ.get("CLAUDE_BIN") or os.environ.get("CLAUDE_CLI_PATH")
    if override and os.path.exists(override):
        return override
    found = shutil.which("claude")
    if found:
        return found
    home = os.path.expanduser("~")
    for candidate in (
        os.path.join(home, ".local", "bin", "claude"),
        os.path.join(home, ".claude", "local", "claude"),
        "/opt/homebrew/bin/claude",
        "/usr/local/bin/claude",
        "/Applications/cmux.app/Contents/Resources/bin/claude",
    ):
        if os.path.exists(candidate):
            return candidate
    return "claude"  # last resort — errors clearly if truly missing


CLAUDE_BIN = _resolve_claude_bin()

# System prompt override — replaces Claude Code's default agentic system
# prompt with a minimal "JSON-only API" mode. Saves tokens and prevents
# the model from asking follow-up questions or wrapping output in fences.
SYSTEM_PROMPT = (
    "You are a structured-output API for a media-analytics pipeline. "
    "The user's message contains a JSON-shaped instruction; respond with "
    "ONLY the requested JSON object. No markdown fences, no prose, no "
    "follow-up questions, no tool calls."
)

# Strip ```json ... ``` or ``` ... ``` fences if the model still uses them.
_FENCE_RE = re.compile(r"^```(?:json)?\s*\n?(.*?)\n?```\s*$", re.DOTALL)


@dataclass
class _TextBlock:
    text: str


@dataclass
class _Response:
    content: list[_TextBlock]
    stop_reason: str


class ClaudeCliClient:
    """Mimics `anthropic.Anthropic` enough for `analyze_post()` to work."""

    def __init__(self, timeout_sec: int = 120):
        self._timeout = timeout_sec
        self.messages = _MessagesAPI(self)

    def _invoke(self, prompt: str, model: str, max_tokens: int) -> _Response:
        # `claude -p` returns one JSON envelope on stdout when
        # --output-format=json. The actual model output is in `result`.
        argv = [
            CLAUDE_BIN,
            "-p",
            "--output-format", "json",
            "--model", model,
            "--system-prompt", SYSTEM_PROMPT,
            "--disable-slash-commands",
            "--no-session-persistence",
            "--exclude-dynamic-system-prompt-sections",
            prompt,
        ]
        try:
            proc = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=self._timeout,
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"claude -p timed out after {self._timeout}s")

        if proc.returncode != 0:
            raise RuntimeError(
                f"claude -p exit={proc.returncode}: {proc.stderr[:300]}"
            )

        try:
            envelope = json.loads(proc.stdout)
        except json.JSONDecodeError as e:
            raise RuntimeError(f"claude -p stdout not JSON: {e}; raw={proc.stdout[:200]}")

        if envelope.get("is_error"):
            err = envelope.get("result") or envelope.get("api_error_status") or "unknown"
            raise RuntimeError(f"claude -p reported error: {err}")

        result_text = envelope.get("result", "")
        # Strip ```json``` fences if the model used them despite our system prompt.
        match = _FENCE_RE.match(result_text.strip())
        if match:
            result_text = match.group(1)

        stop_reason = envelope.get("stop_reason", "end_turn")
        # Claude Code uses "end_turn", "stop_sequence", "max_tokens", etc.
        # We only care about distinguishing max_tokens from successful end.
        return _Response(
            content=[_TextBlock(text=result_text)],
            stop_reason=stop_reason,
        )


class _MessagesAPI:
    """Stub for `client.messages.create(...)`."""

    def __init__(self, client: ClaudeCliClient):
        self._client = client

    def create(self, model: str, max_tokens: int, messages: list[dict], **_kwargs) -> _Response:
        # Anthropic SDK prefill semantics: when the last message is
        # `{"role": "assistant", "content": "{"}`, the SDK strips that "{"
        # from the response (the model continues from it). Callers re-add
        # the "{" before parsing.
        #
        # `claude -p` doesn't support prefill — it always returns the full
        # output starting with "{". To stay drop-in-compatible we strip
        # the prefill from the head of the response so the caller's
        # `"{" + text` concatenation still produces valid JSON.
        user_parts = []
        prefill = ""
        for m in messages:
            if m["role"] == "user":
                user_parts.append(m["content"])
            elif m["role"] == "assistant":
                prefill = m["content"]
        user_text = "\n\n".join(user_parts)

        resp = self._client._invoke(user_text, model=model, max_tokens=max_tokens)
        if prefill and resp.content[0].text.lstrip().startswith(prefill):
            stripped = resp.content[0].text.lstrip()
            resp.content[0].text = stripped[len(prefill):]
        return resp
