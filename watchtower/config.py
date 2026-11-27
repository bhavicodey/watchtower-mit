"""Settings, loaded from a local .env file and the process environment.

Keys are never logged or sent to the browser. The browser only learns
whether each key is present (True/False).
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# The original watchtowerV2 used these names; accept them too so an old
# .env keeps working.
_ALIASES = {
    "FIRMS_MAP_KEY": ("FIRMS_MAP_KEY", "FIRMS_API_KEY", "MAP_KEY"),
    "CEREBRAS_API_KEY": ("CEREBRAS_API_KEY", "CERBRAS_API_KEY"),
    "ANTHROPIC_API_KEY": ("ANTHROPIC_API_KEY",),
}

PLACEHOLDER_HINTS = ("replace-with", "your_", "your-", "xxxx", "<")


def parse_env(text: str) -> dict:
    """Parse KEY=VALUE lines. Supports comments, blank lines, `export`, quotes."""
    out = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        if key:
            out[key] = value
    return out


def load_env_file(path: Path | None = None) -> None:
    path = path or ROOT / ".env"
    if not path.exists():
        return
    for key, value in parse_env(path.read_text(encoding="utf-8-sig")).items():
        os.environ.setdefault(key, value)


def _clean(value: str | None) -> str | None:
    if not value:
        return None
    v = value.strip()
    if not v or any(h in v.lower() for h in PLACEHOLDER_HINTS):
        return None
    return v


def get_key(name: str) -> str | None:
    for alias in _ALIASES.get(name, (name,)):
        v = _clean(os.environ.get(alias))
        if v:
            return v
    return None


class Settings:
    def __init__(self) -> None:
        load_env_file()
        env = lambda k, d="": (os.environ.get(k, "") or "").strip() or d
        self.firms_key = get_key("FIRMS_MAP_KEY")

        # AI provider: claude (default) or cerebras
        self.provider = env("AI_PROVIDER", "claude").lower()
        self.anthropic_key = get_key("ANTHROPIC_API_KEY")
        self.model = env("AI_MODEL", "claude-opus-5-5")
        self.effort = env("AI_EFFORT", "low").lower()          # low | medium | high
        if self.effort in ("default", "none", "off"):
            self.effort = ""
        self.show_thinking = env("AI_SHOW_THINKING", "true").lower() not in ("0", "false", "no", "off")

        # Optional Cerebras provider
        self.cerebras_key = get_key("CEREBRAS_API_KEY")
        self.cerebras_model = env("CEREBRAS_MODEL", "qwen-3.8-27b")
        self.cerebras_reasoning_effort = env("CEREBRAS_REASONING_EFFORT", "low")
        if self.cerebras_reasoning_effort.lower() in ("off", "none-sent"):
            self.cerebras_reasoning_effort = ""
        self.cerebras_base_url = env("CEREBRAS_BASE_URL", "https://api.cerebras.ai/v1").rstrip("/")

        try:
            self.port = int(env("PORT", "8000"))
        except ValueError:
            self.port = 8000

    @property
    def ai_ready(self) -> bool:
        return bool(self.cerebras_key if self.provider == "cerebras" else self.anthropic_key)

    @property
    def active_model(self) -> str:
        return self.cerebras_model if self.provider == "cerebras" else self.model

    @property
    def ai_key_name(self) -> str:
        return "CEREBRAS_API_KEY" if self.provider == "cerebras" else "ANTHROPIC_API_KEY"

    def public(self) -> dict:
        """Safe to send to the browser: no key material."""
        return {
            "firms_ready": bool(self.firms_key),
            "ai_ready": self.ai_ready,
            "ai_provider": self.provider,
            "ai_key_name": self.ai_key_name,
            "model": self.active_model,
        }
