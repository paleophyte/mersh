"""Engine unit tests for mersh CLI."""

from mersh.cli.engine import (
    Node,
    merge_specs,
    resolve_command_with_tokens,
)


def _spec_from(data):
    return [Node.from_dict(x) for x in data]


def test_resolve_leaf_no_params():
    spec = _spec_from(
        [
            {
                "command": "show",
                "subcommands": [
                    {
                        "command": "organizations",
                        "function": "exec_api",
                        "api_scope": "organizations",
                        "api_operation": "getOrganizations",
                    },
                ],
            }
        ]
    )
    func, tokens, caps, leftover, node, err = resolve_command_with_tokens(
        spec, ["show", "organizations"]
    )
    assert err == ""
    assert func == "exec_api"
    assert tokens == ["show", "organizations"]
    assert node.api_operation == "getOrganizations"
    assert leftover == []


def test_resolve_leftover_kwargs():
    spec = _spec_from(
        [
            {
                "command": "show",
                "subcommands": [
                    {
                        "command": "organizations",
                        "function": "exec_api",
                        "api_scope": "organizations",
                        "api_operation": "getOrganizations",
                    },
                ],
            }
        ]
    )
    func, tokens, caps, leftover, node, err = resolve_command_with_tokens(
        spec, ["show", "organizations", "perPage=10"]
    )
    assert err == ""
    assert func == "exec_api"
    assert leftover == ["perPage=10"]


def test_resolve_optional_path_and_kwargs():
    spec = _spec_from(
        [
            {
                "command": "show",
                "function": "exec_api",
                "api_scope": "organizations",
                "api_operation": "getOrganization",
                "subcommands": [
                    {
                        "command": "networks",
                        "help": "organizationId",
                        "function": "exec_api",
                        "api_scope": "organizations",
                        "api_operation": "getOrganizationNetworks",
                        "subcommands": [
                            {
                                "command": "%W",
                                "help": "extraId",
                                "optional": True,
                                "function": "exec_api",
                                "api_scope": "organizations",
                                "api_operation": "getOrganizationNetworks",
                            }
                        ],
                    }
                ],
            }
        ]
    )
    func, tokens, caps, leftover, node, err = resolve_command_with_tokens(
        spec, ["show", "networks", "perPage=5"]
    )
    assert err == ""
    assert func == "exec_api"
    assert leftover == ["perPage=5"]
    assert caps == []

    func, tokens, caps, leftover, node, err = resolve_command_with_tokens(
        spec, ["show", "networks", "extra-1"]
    )
    assert err == ""
    assert caps == ["extra-1"]
    assert leftover == []


def test_abbrev_and_ambiguous():
    spec = _spec_from(
        [
            {"command": "show", "function": "exec_show"},
            {"command": "shutdown", "function": "exec_shutdown"},
        ]
    )
    func, tokens, caps, leftover, node, err = resolve_command_with_tokens(spec, ["sh"])
    assert func is None
    assert "Ambiguous" in err


def test_exact_match_beats_longer_prefix():
    spec = _spec_from(
        [
            {
                "command": "show",
                "subcommands": [
                    {
                        "command": "organizations",
                        "function": "exec_api",
                        "api_operation": "getOrganizations",
                    },
                    {
                        "command": "organization-saml",
                        "function": "exec_api",
                        "api_operation": "getOrganizationSaml",
                    },
                ],
            }
        ]
    )
    func, tokens, caps, leftover, node, err = resolve_command_with_tokens(
        spec, ["show", "organizations"]
    )
    assert err == ""
    assert func == "exec_api"
    assert tokens[-1] == "organizations"
    assert node.api_operation == "getOrganizations"


def test_merge_specs_overlay_wins():
    base = _spec_from([{"command": "set", "help": "base", "function": "exec_old"}])
    overlay = _spec_from([{"command": "set", "help": "overlay", "function": "exec_new"}])
    merged = merge_specs(base, overlay)
    assert len(merged) == 1
    assert merged[0].func == "exec_new"
    assert merged[0].help == "overlay"


def test_context_org_enter():
    spec = _spec_from(
        [
            {
                "command": "org",
                "subcommands": [
                    {"command": "%W", "help": "Organization ID", "function": "exec_context_org"}
                ],
            }
        ]
    )
    func, tokens, caps, leftover, node, err = resolve_command_with_tokens(
        spec, ["org", "12345"]
    )
    assert err == ""
    assert func == "exec_context_org"
    assert caps == ["12345"]
