"""Meraki Dashboard session / context for the CLI."""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any, Optional

MESSAGE = 25
logging.addLevelName(MESSAGE, "MESSAGE")


def _logger_message(self, msg, *args, **kwargs):
    if self.isEnabledFor(MESSAGE):
        self._log(MESSAGE, msg, args, **kwargs)


logging.Logger.message = _logger_message  # type: ignore[attr-defined]


def config_path() -> Path:
    override = os.environ.get("MERSH_CONFIG")
    if override:
        return Path(override)
    return Path.home() / ".mersh" / "config.json"


class MerakiSession:
    """Holds API credentials, optional DashboardAPI client, and context defaults."""

    CONTEXT_KEYS = ("organizationId", "networkId", "serial")

    def __init__(self, logger: Optional[logging.Logger] = None):
        self.logger = logger or logging.getLogger("mersh")
        self.stop_event = threading.Event()
        self.last_leftover: list[str] = []
        self.last_captures: list[str] = []
        self.last_node = None
        self.cli = None
        self._dashboard = None
        self._api_key: Optional[str] = None
        self.config: dict[str, Any] = {
            "api_key": "",
            "organizationId": "",
            "networkId": "",
            "serial": "",
            "suppress_logging": True,
        }
        self.load()
        env_key = os.environ.get("MERAKI_DASHBOARD_API_KEY")
        if env_key and not self.config.get("api_key"):
            self.config["api_key"] = env_key
        self._api_key = self.config.get("api_key") or None

    def log(self, msg: str) -> None:
        self.logger.message(msg)  # type: ignore[attr-defined]

    def prompt_str(self) -> str:
        """Build Cisco-style prompt from current context stack."""
        org = self.config.get("organizationId") or ""
        net = self.config.get("networkId") or ""
        serial = self.config.get("serial") or ""
        cli = self.cli
        mode = cli.context_name if cli else "root"

        if mode == "device" and serial:
            parts = ["mersh"]
            if org:
                parts.append(f"Org-{org}")
            if net:
                parts.append(f"Net-{net}")
            parts.append(f"Dev-{serial}")
            return "-".join(parts) + "# "
        if mode == "network" and net:
            if org:
                return f"mersh-Org-{org}-Net-{net}# "
            return f"mersh-Net-{net}# "
        if mode == "org" and org:
            return f"mersh-Org-{org}# "
        return "mersh# "

    @property
    def dashboard(self):
        self._ensure_dashboard()
        return self._dashboard

    def _ensure_dashboard(self) -> None:
        key = self.config.get("api_key") or os.environ.get("MERAKI_DASHBOARD_API_KEY")
        if not key:
            raise RuntimeError(
                "No API key. Use 'set api-key <key>' or set MERAKI_DASHBOARD_API_KEY"
            )
        import meraki

        if self._dashboard is not None and key == self._api_key:
            return
        self._api_key = key
        self._dashboard = meraki.DashboardAPI(
            api_key=key,
            suppress_logging=bool(self.config.get("suppress_logging", True)),
        )

    def reset_dashboard(self) -> None:
        self._dashboard = None

    def context_defaults(self) -> dict[str, str]:
        out = {}
        for k in self.CONTEXT_KEYS:
            v = self.config.get(k) or ""
            if v:
                out[k] = v
        return out

    def save(self) -> None:
        path = config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.config, indent=2) + "\n", encoding="utf-8")

    def load(self) -> None:
        path = config_path()
        if not path.is_file():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self.config.update(data)
        except (OSError, json.JSONDecodeError):
            pass
