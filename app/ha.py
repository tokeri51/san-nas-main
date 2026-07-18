
"""High Availability (pcs/corosync) helpers."""

import json
import shlex

from .utils import BIN, sudo


def _split_args(value: str) -> list[str]:
    """Return shell-style split arguments for ``value``."""

    return shlex.split(value) if value else []

def pcs_authenticate(nodes: str, user: str = "hacluster", password: str = "hacluster"):
    cmd = [
        BIN["pcs"],
        "host",
        "auth",
        *_split_args(nodes),
        "-u",
        user,
        "-p",
        password,
        "--force",
    ]
    return sudo(cmd)

def pcs_setup_cluster(name: str, nodes: str):
    cmd = [BIN["pcs"], "cluster", "setup", "--force", name, *_split_args(nodes)]
    return sudo(cmd)

def pcs_start():
    return sudo([BIN["pcs"], "cluster", "start", "--all"])

def pcs_enable():
    return sudo([BIN["pcs"], "cluster", "enable", "--all"])

def pcs_status():
    return sudo([BIN["pcs"], "status"])

def pcs_stop():
    return sudo([BIN["pcs"], "cluster", "stop", "--all"])

def pcs_disable():
    return sudo([BIN["pcs"], "cluster", "disable", "--all"])

def pcs_resource_create(name: str, agent: str, params: str = ""):
    cmd = [BIN["pcs"], "resource", "create", name, agent]
    cmd += _split_args(params)
    cmd.append("--force")
    return sudo(cmd)

def pcs_resource_group_add(group: str, resource: str):
    cmd = [BIN["pcs"], "resource", "group", "add", group, resource]
    return sudo(cmd)

def pcs_resource_restart(name: str):
    return sudo([BIN["pcs"], "resource", "restart", name])

def pcs_resource_delete(name: str):
    return sudo([BIN["pcs"], "resource", "delete", name])

def pcs_resource_config():
    return sudo([BIN["pcs"], "resource", "config", "--output-format", "json"])

def pcs_constraint(order: str):
    cmd = [BIN["pcs"], "constraint", "order"]
    cmd += _split_args(order)
    return sudo(cmd)


def ha_page():
    """Fetch status output for the HA overview page."""

    return pcs_status()


def ha_auth(nodes: str, user: str = "hacluster", password: str = "hacluster"):
    return pcs_authenticate(nodes, user, password)


def ha_setup(name: str, nodes: str):
    return pcs_setup_cluster(name, nodes)


def ha_start():
    return pcs_start()


def ha_enable():
    return pcs_enable()

def ha_stop():
    return pcs_stop()

def ha_disable():
    return pcs_disable()

def list_resources():
    rc, out, err = pcs_resource_config()
    if rc != 0:
        return []
    return _parse_resource_config_json(out)

def cluster_started() -> bool:
    rc, out, err = pcs_status()
    if rc != 0:
        return False
    status = (out or err).lower()
    if "cluster is stopped" in status:
        return False
    return "online:" in status or "cluster is running" in status

def cluster_enabled() -> bool:
    services = ("pacemaker", "corosync")
    return all(_systemctl_is_enabled(service) for service in services)

def _systemctl_is_enabled(service: str) -> bool:
    rc, _, _ = sudo([BIN["systemctl"], "is-enabled", service], check=False)
    return rc == 0

def _parse_resource_config_json(payload: str) -> list[dict[str, str]]:
    try:
        data = json.loads(payload or "{}")
    except json.JSONDecodeError:
        return []

    resources: list[dict[str, str]] = []
    resource_items = data.get("resources")
    if not isinstance(resource_items, list):
        resource_items = data.get("primitives", [])
    for resource in resource_items:
        if not isinstance(resource, dict):
            continue
        name = resource.get("id") or resource.get("name") or ""
        agent = _format_agent(resource)
        attributes = _format_attributes(resource.get("instance_attributes"))
        meta_attributes = _format_attributes(resource.get("meta_attributes"))
        operations = _format_operations(resource.get("operations"))
        resources.append(
            {
                "name": name,
                "agent": agent,
                "attributes": attributes,
                "meta_attributes": meta_attributes,
                "operations": operations,
            }
        )
    return resources

def _format_attributes(attributes: object) -> str:
    if isinstance(attributes, dict):
        return " ".join(f"{key}={value}" for key, value in attributes.items())
    if not isinstance(attributes, list):
        return ""
    pairs: list[str] = []
    for entry in attributes:
        if not isinstance(entry, dict):
            continue
        for pair in entry.get("nvpairs", []):
            if not isinstance(pair, dict):
                continue
            name = pair.get("name")
            value = pair.get("value")
            if name and value is not None:
                pairs.append(f"{name}={value}")
    return " ".join(pairs)

def _format_operations(operations: object) -> str:
    if not isinstance(operations, list):
        return ""
    rendered: list[str] = []
    for operation in operations:
        if not isinstance(operation, dict):
            continue
        name = operation.get("name") or operation.get("operation") or "op"
        details = " ".join(
            f"{key}={value}"
            for key, value in operation.items()
            if key
            not in {
                "name",
                "operation",
                "id",
                "description",
                "meta_attributes",
                "instance_attributes",
            }
            and value is not None
        )
        rendered.append(f"{name} {details}".strip())
    return "; ".join(rendered)

def _format_agent(resource: dict[str, object]) -> str:
    agent_name = resource.get("agent_name")
    if isinstance(agent_name, dict):
        parts = [agent_name.get("standard"), agent_name.get("provider"), agent_name.get("type")]
        return ":".join(part for part in parts if part)
    return resource.get("type") or resource.get("agent") or ""
