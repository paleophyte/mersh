"""Generate mersh multi-context CLI trees from Meraki OpenAPI v3.

GET operations become `show ...` commands in the appropriate context
(root / org / network / device). Context path params are stripped and
supplied from the session when the user enters that context.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

SUPPORTED_SCOPES = [
    "organizations",
    "networks",
    "devices",
    "appliance",
    "camera",
    "cellularGateway",
    "insight",
    "sm",
    "switch",
    "wireless",
    "sensor",
    "administered",
    "licensing",
    "secureConnect",
    "wirelessController",
    "campusGateway",
    "spaces",
    "nac",
    "users",
]

OPENAPI_PUBLIC = "https://api.meraki.com/api/v1/openapiSpec"

# Context hierarchy and which path params each context owns
CONTEXT_PARAM = {
    "org": "organizationId",
    "network": "networkId",
    "device": "serial",
}

CONTEXT_PREFIX_STRIP = {
    "root": "",
    "org": "Organization",
    "network": "Network",
    "device": "Device",
}


def _scope_for_tags(tags: List[str]) -> Optional[str]:
    if not tags:
        return None
    if len(tags) > 2 and tags[2] == "spaces":
        scope = "spaces"
    else:
        scope = tags[0]
    if scope not in SUPPORTED_SCOPES:
        return None
    return scope


def _path_param_names(path: str) -> List[str]:
    return re.findall(r"\{([^}]+)\}", path)


def _short_help(summary: str, max_len: int = 72) -> str:
    s = (summary or "").strip().replace("\n", " ")
    if len(s) <= max_len:
        return s
    return s[: max_len - 1] + "…"


def _camel_to_kebab(name: str) -> str:
    if not name:
        return ""
    s1 = re.sub(r"(.)([A-Z][a-z]+)", r"\1-\2", name)
    s2 = re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", s1)
    return s2.replace("_", "-").lower().strip("-")


def _context_for_path_params(path_params: List[str]) -> str:
    """Pick the deepest applicable context for an operation."""
    names = set(path_params)
    if "serial" in names:
        return "device"
    if "networkId" in names:
        return "network"
    if "organizationId" in names:
        return "org"
    return "root"


def _strip_context_params(path_params: List[str], context: str) -> List[str]:
    """Remove params owned by this context and its parents."""
    owned = set()
    if context in ("org", "network", "device"):
        owned.add("organizationId")
    if context in ("network", "device"):
        owned.add("networkId")
    if context == "device":
        owned.add("serial")
    return [p for p in path_params if p not in owned]


def _show_command_name(operation_id: str, context: str) -> Optional[str]:
    """
    Map getOrganizationNetworks + org context → 'networks'
    Map getOrganizations + root → 'organizations'
    Map getOrganization + org → None (means bare `show`)
    """
    if not operation_id.startswith("get"):
        return None
    rest = operation_id[3:]  # strip 'get'
    prefix = CONTEXT_PREFIX_STRIP.get(context, "")
    if prefix and rest.startswith(prefix):
        rest = rest[len(prefix) :]
    if not rest:
        return None  # bare show
    return _camel_to_kebab(rest)


def _param_meta_from_openapi(endpoint: dict, path: str) -> Tuple[List[str], Dict[str, dict], Dict[str, dict]]:
    path_names = _path_param_names(path)
    query: Dict[str, dict] = {}
    body: Dict[str, dict] = {}

    for p in endpoint.get("parameters") or []:
        name = p.get("name")
        if not name:
            continue
        loc = p.get("in")
        schema = p.get("schema") or {}
        info = {
            "required": bool(p.get("required", False)),
            "in": loc,
            "type": schema.get("type", p.get("type", "string")),
            "description": (p.get("description") or "")[:200],
        }
        if "enum" in schema:
            info["enum"] = schema["enum"]
        if loc == "query":
            query[name] = info

    rb = endpoint.get("requestBody") or {}
    content = rb.get("content") or {}
    for _ctype, media in content.items():
        schema = media.get("schema") or {}
        props = schema.get("properties") or {}
        required = set(schema.get("required") or [])
        for k, v in props.items():
            body[k] = {
                "required": k in required,
                "in": "body",
                "type": v.get("type", "object"),
                "description": (v.get("description") or "")[:200],
            }
        break

    return path_names, query, body


def _ensure_show_tree(commands: List[dict]) -> dict:
    """Get or create the root `show` command node in a context command list."""
    for cmd in commands:
        if cmd.get("command") == "show":
            return cmd
    show = {
        "command": "show",
        "help": "Show information for a given object",
        "subcommands": [],
    }
    commands.append(show)
    return show


def _add_show_path(show_node: dict, kebab_name: Optional[str], meta: dict, remaining_params: List[str]) -> None:
    """
    Add a show subcommand.
    kebab_name=None → attach function to `show` itself (context detail).
    kebab_name='networks' → show networks
    kebab_name='adaptive-policy-acls' → show adaptive-policy-acls
    """
    if kebab_name is None:
        # Bare `show` in this context
        show_node["function"] = "exec_api"
        show_node["api_scope"] = meta["scope"]
        show_node["api_operation"] = meta["operation"]
        if remaining_params:
            _attach_path_params(show_node, remaining_params, meta)
        return

    # Nested under show: support multi-segment kebab by nesting on '-'
    # Use single kebab token for clarity with 900+ ops
    subs = show_node.setdefault("subcommands", [])
    existing = next((s for s in subs if s.get("command") == kebab_name), None)
    if existing is None:
        existing = {
            "command": kebab_name,
            "help": meta["help"],
            "api_scope": meta["scope"],
            "api_operation": meta["operation"],
            "function": "exec_api",
        }
        subs.append(existing)
    else:
        # Prefer shorter help / first wins for function binding; keep first binding
        if not existing.get("api_operation"):
            existing["api_scope"] = meta["scope"]
            existing["api_operation"] = meta["operation"]
            existing["function"] = "exec_api"
            existing["help"] = existing.get("help") or meta["help"]

    if remaining_params:
        _attach_path_params(existing, remaining_params, meta)


def _attach_path_params(node: dict, path_params: List[str], meta: dict) -> None:
    cursor = node
    for i, pname in enumerate(path_params):
        child = {
            "command": "%W",
            "help": pname,
            "optional": True,
        }
        if i == len(path_params) - 1:
            child["function"] = "exec_api"
            child["api_scope"] = meta["scope"]
            child["api_operation"] = meta["operation"]
        cursor.setdefault("subcommands", [])
        # Only one %W chain
        if cursor["subcommands"] and cursor["subcommands"][0].get("command") == "%W":
            cursor = cursor["subcommands"][0]
            continue
        cursor["subcommands"] = [child]
        cursor = child


def _add_mutation(commands: List[dict], meta: dict, remaining_params: List[str]) -> None:
    """Non-GET operations stay as camelCase operationId under the context."""
    node: dict = {
        "command": meta["operation"],
        "help": f"[{meta['method']}] {meta['help']}",
        "api_scope": meta["scope"],
        "api_operation": meta["operation"],
        "function": "exec_api",
    }
    if remaining_params:
        _attach_path_params(node, remaining_params, meta)
    commands.append(node)


def build_from_spec(spec: dict) -> Tuple[Dict[str, List[dict]], Dict[str, dict]]:
    """
    Returns (contexts dict, operations dict keyed by scope.operation).
    contexts: root / org / network / device
    """
    ops_by_scope: Dict[str, Dict[str, dict]] = {s: {} for s in SUPPORTED_SCOPES}

    paths = spec.get("paths") or {}
    for path, methods in paths.items():
        if not isinstance(methods, dict):
            continue
        for method, endpoint in methods.items():
            if method.startswith("x-") or not isinstance(endpoint, dict):
                continue
            if "operationId" not in endpoint:
                continue
            tags = endpoint.get("tags") or []
            scope = _scope_for_tags(tags)
            if not scope:
                continue
            operation = endpoint["operationId"]
            path_params, query_params, body_params = _param_meta_from_openapi(endpoint, path)
            summary = endpoint.get("summary") or endpoint.get("description") or operation
            meta = {
                "scope": scope,
                "operation": operation,
                "method": method.upper(),
                "path": path,
                "path_params": path_params,
                "query_params": query_params,
                "body_params": body_params,
                "help": _short_help(summary),
                "context": _context_for_path_params(path_params),
            }
            ops_by_scope[scope][operation] = meta

    operations: Dict[str, dict] = {}
    contexts: Dict[str, List[dict]] = {
        "root": [],
        "org": [],
        "network": [],
        "device": [],
    }

    for scope in SUPPORTED_SCOPES:
        for operation, meta in sorted((ops_by_scope.get(scope) or {}).items()):
            key = f"{scope}.{operation}"
            operations[key] = meta
            ctx_name = meta["context"]
            remaining = _strip_context_params(meta["path_params"], ctx_name)

            if meta["method"] == "GET":
                show_name = _show_command_name(operation, ctx_name)
                show_node = _ensure_show_tree(contexts[ctx_name])
                _add_show_path(show_node, show_name, meta, remaining)
            else:
                _add_mutation(contexts[ctx_name], meta, remaining)

    # Sort show subcommands alphabetically for stable output
    for ctx_name, cmds in contexts.items():
        show = next((c for c in cmds if c.get("command") == "show"), None)
        if show and show.get("subcommands"):
            show["subcommands"] = sorted(show["subcommands"], key=lambda x: x.get("command", ""))
        # Keep show near the top: we'll reorder when merging manual commands

    return contexts, operations


def fetch_spec(org_id: Optional[str] = None, api_key: Optional[str] = None) -> dict:
    if org_id:
        key = api_key or os.environ.get("MERAKI_DASHBOARD_API_KEY")
        if not key:
            raise SystemExit("Org-specific OpenAPI requires -k / MERAKI_DASHBOARD_API_KEY")
        url = f"https://api.meraki.com/api/v1/organizations/{org_id}/openapiSpec"
        resp = httpx.get(
            url, headers={"Authorization": f"Bearer {key}"}, params={"version": 3}, timeout=120.0
        )
        if resp.status_code != 200:
            raise SystemExit(f"Failed to fetch org OpenAPI ({resp.status_code}): {resp.text[:200]}")
        return resp.json()

    resp = httpx.get(OPENAPI_PUBLIC, params={"version": 3}, timeout=120.0)
    if resp.status_code != 200:
        raise SystemExit(f"Failed to fetch public OpenAPI ({resp.status_code})")
    print("Successfully pulled Meraki dashboard API OpenAPI v3 spec.")
    return resp.json()


def default_data_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "data"


def write_artifacts(
    contexts: Dict[str, List[dict]], operations: Dict[str, dict], out_dir: Path
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    commands_path = out_dir / "cli_commands.json"
    ops_path = out_dir / "operations.json"
    commands_path.write_text(json.dumps(contexts, indent=2) + "\n", encoding="utf-8")
    ops_path.write_text(json.dumps(operations, indent=2) + "\n", encoding="utf-8")
    counts = {k: len(v) for k, v in contexts.items()}
    print(f"Wrote {commands_path} (contexts: {counts})")
    print(f"Wrote {ops_path} ({len(operations)} operations)")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Generate mersh CLI commands from Meraki OpenAPI")
    parser.add_argument("-o", "--org-id", help="Organization ID for Early Access / org OpenAPI")
    parser.add_argument("-k", "--api-key", help="API key (or MERAKI_DASHBOARD_API_KEY)")
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output directory for cli_commands.json and operations.json",
    )
    parser.add_argument(
        "--spec-file",
        type=Path,
        default=None,
        help="Use a local OpenAPI JSON file instead of fetching",
    )
    args = parser.parse_args(argv)

    if args.spec_file:
        spec = json.loads(args.spec_file.read_text(encoding="utf-8"))
    else:
        spec = fetch_spec(org_id=args.org_id, api_key=args.api_key)

    contexts, operations = build_from_spec(spec)
    out_dir = args.out or default_data_dir()
    write_artifacts(contexts, operations, out_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
