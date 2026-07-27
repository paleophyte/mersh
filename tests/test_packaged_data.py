"""Smoke: packaged OpenAPI artifacts load with context/show structure."""

from mersh.cli.engine import (
    load_cli_spec_from_package,
    load_contexts_from_package,
    merge_contexts,
    merge_specs,
    resolve_command_with_tokens,
)
from mersh.cli.handlers import _load_operations


def test_packaged_cli_and_ops():
    generated = load_contexts_from_package("mersh", "data/cli_commands.json")
    manual_root = load_cli_spec_from_package("mersh.cli", "commands_manual.json")
    manual_ctx = load_contexts_from_package("mersh.cli", "commands_contexts.json")
    contexts = merge_contexts(generated, manual_ctx)
    contexts["root"] = merge_specs(contexts.get("root", []), manual_root)

    assert "root" in contexts and "org" in contexts
    root_names = {n.name for n in contexts["root"]}
    assert "org" in root_names
    assert "show" in root_names
    assert "set" in root_names

    show = next(n for n in contexts["root"] if n.name == "show")
    show_names = {c.name for c in show.subs}
    assert "organizations" in show_names
    assert "context" in show_names

    org_show = next(n for n in contexts["org"] if n.name == "show")
    org_show_names = {c.name for c in org_show.subs}
    assert "networks" in org_show_names or org_show.api_operation == "getOrganization"

    ops = _load_operations()
    assert len(ops) > 100
    assert "organizations.getOrganizations" in ops

    func, tokens, caps, leftover, node, err = resolve_command_with_tokens(
        contexts["root"], ["show", "organizations"]
    )
    assert err == ""
    assert func == "exec_api"
    assert node.api_operation == "getOrganizations"
