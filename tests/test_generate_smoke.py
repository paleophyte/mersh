"""Generator smoke tests for show/context mapping."""

from mersh.generate.generate_cli import SUPPORTED_SCOPES, build_from_spec, _show_command_name


MINI_SPEC = {
    "paths": {
        "/organizations": {
            "get": {
                "operationId": "getOrganizations",
                "tags": ["organizations", "configure", "organizations"],
                "summary": "List the organizations that the user has privileges on",
                "parameters": [],
            }
        },
        "/organizations/{organizationId}": {
            "get": {
                "operationId": "getOrganization",
                "tags": ["organizations", "configure", "organizations"],
                "summary": "Return an organization",
                "parameters": [
                    {
                        "name": "organizationId",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "string"},
                    }
                ],
            }
        },
        "/organizations/{organizationId}/networks": {
            "get": {
                "operationId": "getOrganizationNetworks",
                "tags": ["organizations", "configure", "networks"],
                "summary": "List the networks in an organization",
                "parameters": [
                    {
                        "name": "organizationId",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "string"},
                    },
                    {
                        "name": "perPage",
                        "in": "query",
                        "required": False,
                        "schema": {"type": "integer"},
                    },
                ],
            }
        },
        "/networks/{networkId}": {
            "get": {
                "operationId": "getNetwork",
                "tags": ["networks", "configure", "networks"],
                "summary": "Return a network",
                "parameters": [
                    {
                        "name": "networkId",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "string"},
                    }
                ],
            }
        },
        "/devices/{serial}": {
            "get": {
                "operationId": "getDevice",
                "tags": ["devices", "configure", "devices"],
                "summary": "Return a single device",
                "parameters": [
                    {
                        "name": "serial",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "string"},
                    }
                ],
            }
        },
        "/organizations/{organizationId}/actionBatches": {
            "post": {
                "operationId": "createOrganizationActionBatch",
                "tags": ["organizations", "configure", "actionBatches"],
                "summary": "Create an action batch",
                "parameters": [
                    {
                        "name": "organizationId",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "string"},
                    }
                ],
            }
        },
    }
}


def test_show_command_naming():
    assert _show_command_name("getOrganizations", "root") == "organizations"
    assert _show_command_name("getOrganizationNetworks", "org") == "networks"
    assert _show_command_name("getOrganization", "org") is None
    assert _show_command_name("getNetwork", "network") is None
    assert _show_command_name("getDevice", "device") is None
    assert _show_command_name("getDeviceClients", "device") == "clients"


def test_build_contexts_and_show():
    contexts, ops = build_from_spec(MINI_SPEC)
    assert set(contexts) >= {"root", "org", "network", "device"}
    assert "organizations.getOrganizations" in ops
    assert ops["organizations.getOrganizationNetworks"]["context"] == "org"
    assert ops["networks.getNetwork"]["context"] == "network"
    assert ops["devices.getDevice"]["context"] == "device"

    root_show = next(c for c in contexts["root"] if c["command"] == "show")
    root_show_names = [s["command"] for s in root_show["subcommands"]]
    assert "organizations" in root_show_names
    org_show_cmd = next(s for s in root_show["subcommands"] if s["command"] == "organizations")
    assert org_show_cmd["api_operation"] == "getOrganizations"

    org_show = next(c for c in contexts["org"] if c["command"] == "show")
    # bare show → getOrganization
    assert org_show.get("api_operation") == "getOrganization"
    org_show_names = [s["command"] for s in org_show.get("subcommands") or []]
    assert "networks" in org_show_names

    # mutation stays as operationId in org context
    mutations = [c["command"] for c in contexts["org"] if c["command"] != "show"]
    assert "createOrganizationActionBatch" in mutations


def test_supported_scopes_nonempty():
    assert "organizations" in SUPPORTED_SCOPES
    assert "switch" in SUPPORTED_SCOPES
