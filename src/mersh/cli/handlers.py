"""CLI command handlers for mersh."""

from __future__ import annotations

import inspect
import json
from importlib import resources
from typing import Any, Callable, Dict, List, Optional

_OPS: Optional[Dict[str, dict]] = None

_SESSION_PARAM_MAP = {
    "organizationId": "organizationId",
    "networkId": "networkId",
    "serial": "serial",
}


def _load_operations() -> Dict[str, dict]:
    global _OPS
    if _OPS is not None:
        return _OPS
    ref = resources.files("mersh").joinpath("data/operations.json")
    if not ref.is_file():
        _OPS = {}
        return _OPS
    data = json.loads(ref.read_text(encoding="utf-8"))
    _OPS = {}
    if isinstance(data, list):
        for item in data:
            key = f"{item['scope']}.{item['operation']}"
            _OPS[key] = item
    elif isinstance(data, dict):
        _OPS = data
    return _OPS


def _parse_kwargs(leftover: List[str]) -> dict:
    out = {}
    for tok in leftover:
        if "=" not in tok:
            raise ValueError(f"Expected key=value, got '{tok}'")
        k, v = tok.split("=", 1)
        k = k.strip()
        v = v.strip()
        if not k:
            raise ValueError(f"Empty key in '{tok}'")
        out[k] = _coerce_value(v)
    return out


def _coerce_value(v: str) -> Any:
    if v.lower() in ("true", "false"):
        return v.lower() == "true"
    if v.lower() == "null":
        return None
    try:
        return json.loads(v)
    except json.JSONDecodeError:
        return v


def _redact_key(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 8:
        return "****"
    return key[:4] + "…" + key[-4:]


def _cli(ctx):
    return getattr(ctx, "cli", None)


def exec_quit(ctx, clitext, argv, log):
    raise SystemExit


def exec_exit(ctx, clitext, argv, log):
    raise SystemExit


def exec_save(ctx, clitext, argv, log):
    from mersh.session import config_path

    ctx.save()
    log(f"Configuration saved to {config_path()}")


def exec_set_api_key(ctx, clitext, argv, log):
    value = argv[-1] if argv else ""
    if not value or value in ("set", "api-key"):
        log("% Incomplete command")
        return
    ctx.config["api_key"] = value
    ctx.reset_dashboard()
    log("API key set")


def exec_show_context(ctx, clitext, argv, log):
    log(f"  organizationId  {ctx.config.get('organizationId') or '(not set)'}")
    log(f"  networkId       {ctx.config.get('networkId') or '(not set)'}")
    log(f"  serial          {ctx.config.get('serial') or '(not set)'}")
    cli = _cli(ctx)
    if cli:
        log(f"  mode            {cli.context_name}")


def exec_show_config(ctx, clitext, argv, log):
    cfg = dict(ctx.config)
    if cfg.get("api_key"):
        cfg["api_key"] = _redact_key(cfg["api_key"])
    log(json.dumps(cfg, indent=2))


def exec_context_org(ctx, clitext, argv, log):
    org_id = argv[-1] if argv else ""
    if not org_id or org_id == "org":
        log("% Incomplete command")
        return
    ctx.config["organizationId"] = org_id
    # Leaving org clears deeper context
    ctx.config["networkId"] = ""
    ctx.config["serial"] = ""
    cli = _cli(ctx)
    if cli:
        cli.reset_context()
        cli.push_context("org")
    log(f"Entered organization context {org_id}")


def exec_context_network(ctx, clitext, argv, log):
    net_id = argv[-1] if argv else ""
    if not net_id or net_id == "network":
        log("% Incomplete command")
        return
    if not ctx.config.get("organizationId"):
        log("% No organization context. Use 'org <id>' first")
        return
    ctx.config["networkId"] = net_id
    ctx.config["serial"] = ""
    cli = _cli(ctx)
    if cli:
        # Ensure we're in org then network
        if cli.context_name == "root":
            cli.push_context("org")
        if cli.context_name == "org":
            cli.push_context("network")
        elif cli.context_name != "network":
            cli.reset_context()
            cli.push_context("org")
            cli.push_context("network")
    log(f"Entered network context {net_id}")


def exec_context_device(ctx, clitext, argv, log):
    serial = argv[-1] if argv else ""
    if not serial or serial == "device":
        log("% Incomplete command")
        return
    ctx.config["serial"] = serial
    cli = _cli(ctx)
    if cli:
        if cli.context_name == "device":
            pass
        else:
            cli.push_context("device")
    log(f"Entered device context {serial}")


def exec_up_context(ctx, clitext, argv, log):
    cli = _cli(ctx)
    if not cli or len(cli.context_stack) <= 1:
        raise SystemExit
    prev = cli.context_name
    cli.pop_context()
    # Clear context values for the level we left
    if prev == "device":
        ctx.config["serial"] = ""
    elif prev == "network":
        ctx.config["networkId"] = ""
        ctx.config["serial"] = ""
    elif prev == "org":
        ctx.config["organizationId"] = ""
        ctx.config["networkId"] = ""
        ctx.config["serial"] = ""
    log(f"Returned to {cli.context_name} context")


def exec_root_context(ctx, clitext, argv, log):
    cli = _cli(ctx)
    if cli:
        cli.reset_context()
    ctx.config["organizationId"] = ""
    ctx.config["networkId"] = ""
    ctx.config["serial"] = ""
    log("Returned to root context")


def exec_api(ctx, clitext, argv, log):
    """Generic dispatcher using api_scope/api_operation from the resolved leaf node."""
    node = getattr(ctx, "last_node", None)
    leftover = getattr(ctx, "last_leftover", []) or []
    captures = list(getattr(ctx, "last_captures", []) or [])

    scope = getattr(node, "api_scope", None) if node else None
    operation = getattr(node, "api_operation", None) if node else None

    # Fallback: old-style tokens [scope, operation, ...] for non-show trees
    if not scope or not operation:
        if len(argv) >= 2 and not argv[0] == "show":
            scope = argv[0]
            operation = argv[1]
            captures = [t for t in argv[2:] if "=" not in t]
        else:
            log("% No API operation bound to this command")
            return

    ops = _load_operations()
    meta = ops.get(f"{scope}.{operation}")
    if not meta:
        log(f"% Unknown operation {scope}.{operation} (regenerate CLI data?)")
        return

    path_params: List[str] = list(meta.get("path_params") or [])
    kwargs: Dict[str, Any] = {}

    # Remaining path params (not owned by context) come from captures
    context = meta.get("context") or "root"
    remaining = []
    owned = set()
    if context in ("org", "network", "device"):
        owned.add("organizationId")
    if context in ("network", "device"):
        owned.add("networkId")
    if context == "device":
        owned.add("serial")
    remaining = [p for p in path_params if p not in owned]

    for i, name in enumerate(remaining):
        if i < len(captures):
            kwargs[name] = captures[i]

    # Context-owned params from session
    defaults = ctx.context_defaults()
    for name in path_params:
        if name in owned or name not in kwargs or kwargs[name] in (None, ""):
            session_key = _SESSION_PARAM_MAP.get(name, name)
            if session_key in defaults:
                kwargs[name] = defaults[session_key]

    missing = [n for n in path_params if n not in kwargs or kwargs[n] in (None, "")]
    if missing:
        log(f"% Missing path parameter(s): {', '.join(missing)}")
        if any(m in ("organizationId", "networkId", "serial") for m in missing):
            log("% Enter context with 'org|network|device <id>' or pass remaining path args")
        return

    try:
        kwargs.update(_parse_kwargs(leftover))
    except ValueError as e:
        log(f"% {e}")
        return

    try:
        api = getattr(ctx.dashboard, scope)
    except Exception as e:
        log(f"% Error: {e}")
        return

    fn = getattr(api, operation, None)
    if fn is None:
        log(f"% SDK has no {scope}.{operation}")
        return

    try:
        result = fn(**kwargs)
    except TypeError as e:
        log(f"% Error: {e}")
        return
    except Exception as e:
        log(f"% Error: {e}")
        return

    if result is None:
        log("(no content)")
        return
    if isinstance(result, (dict, list)):
        log(json.dumps(result, indent=2, default=str))
    else:
        log(str(result))


def _is_exec_handler(name, obj):
    if not (name.startswith("exec_") and inspect.isfunction(obj)):
        return False
    if getattr(obj, "__module__", None) != __name__:
        return False
    try:
        params = list(inspect.signature(obj).parameters.values())
        return len(params) == 4
    except Exception:
        return True


FUNCTIONS: Dict[str, Callable] = {
    name: obj for name, obj in globals().items() if _is_exec_handler(name, obj)
}
