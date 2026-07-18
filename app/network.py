import logging
import json
from .utils import sudo, BIN

log = logging.getLogger("san-nas.network")
"""Network management helpers for the FastAPI routes.

The FastAPI views in :mod:`app.main` delegate to thin wrappers that live in
the feature modules (``app.network``, ``app.lvm`` …).  Historically the
routes talked directly to the lower level helpers in this module which made
it awkward to re-use the behaviour elsewhere.  The project now expects a
``network_page`` helper to exist so that the view layer can simply unpack the
data it needs to render the template.  The functions added here keep the
existing behaviour but present a small abstraction that the routes can
depend on.
"""

from .utils import sudo, run

def _parse_nmcli_kv(output):
    data = {}
    for line in output.splitlines():
        if not line.strip():
            continue
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        data[key] = value
    return data


def _collect_nmcli_values(output, prefix):
    values = []
    for line in output.splitlines():
        if not line.strip():
            continue
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        if key == prefix or key.startswith(f"{prefix}["):
            if value:
                values.append(value)
    return values


def _extract_state(general_state, carrier):
    state = general_state
    if general_state and "(" in general_state and ")" in general_state:
        state = general_state.split("(", 1)[1].split(")", 1)[0]
    if carrier == "off" and state in {"connected", "connecting"}:
        return "disconnected"
    return state or "unknown"

def _resolve_connection(connection):
    """Return a NetworkManager connection profile name for a device or profile."""
    if not connection:
        raise RuntimeError("Connection name is required.")

    rc, out, _ = sudo([BIN["nmcli"], "-t", "-f", "connection.id", "con", "show", connection])
    if rc == 0 and out.strip():
        return connection

    rc, device_out, err = sudo([
        BIN["nmcli"],
        "-t",
        "-f",
        "GENERAL.CONNECTION,GENERAL.TYPE",
        "device",
        "show",
        connection,
    ])
    if rc != 0:
        log.error("Failed to resolve connection for %s: %s", connection, err)
        raise RuntimeError(err or f"Unable to resolve connection for {connection}.")

    details = _parse_nmcli_kv(device_out)
    active_connection = details.get("GENERAL.CONNECTION", "").strip()
    device_type = details.get("GENERAL.TYPE", "").strip()
    if active_connection and active_connection != "--":
        return active_connection

    if device_type != "ethernet":
        raise RuntimeError(
            f"No NetworkManager profile found for {connection} (type {device_type})."
        )

    log.info("Creating NetworkManager profile for device %s", connection)
    rc, _, err = sudo([
        BIN["nmcli"],
        "con",
        "add",
        "type",
        "ethernet",
        "ifname",
        connection,
        "con-name",
        connection,
    ])
    if rc != 0:
        log.error("Failed to create connection for %s: %s", connection, err)
        raise RuntimeError(err)

    sudo([BIN["nmcli"], "con", "mod", connection, "connection.autoconnect", "yes"])
    return connection


def list_interfaces():
    """Return structured list of interfaces with IPs, gateway, and DNS."""
    rc, out, err = sudo([BIN["nmcli"], "-t", "-f", "DEVICE", "device"])
    if rc != 0:
        log.error("nmcli device list failed: %s", err)
        raise RuntimeError(err)

    interfaces = []
    for line in out.splitlines():
        if not line.strip():
            continue
        name = line.split(":", 1)[0]

        # Get IP details + link state
        rc2, ip_out, _ = sudo([
            BIN["nmcli"],
            "-t",
            "-f",
            "GENERAL.STATE,GENERAL.TYPE,WIRED-PROPERTIES.CARRIER,IP4.ADDRESS,IP4.GATEWAY,IP4.DNS",
            "device",
            "show",
            name,
        ])
        ipinfo = {"address": "", "gateway": "", "dns": ""}
        state = "unknown"
        if rc2 == 0:
            details = _parse_nmcli_kv(ip_out)
            ip_addresses = _collect_nmcli_values(ip_out, "IP4.ADDRESS")
            ipinfo["address"] = ip_addresses[0] if ip_addresses else ""
            ipinfo["gateway"] = details.get("IP4.GATEWAY", "")
            dns_values = _collect_nmcli_values(ip_out, "IP4.DNS")
            if dns_values:
                ipinfo["dns"] = ", ".join(dns_values)
            state = _extract_state(
                details.get("GENERAL.STATE", ""),
                details.get("WIRED-PROPERTIES.CARRIER", ""),
            )

        interfaces.append({
            "name": name,
            "state": state,
            **ipinfo,
        })

    return {"interfaces": interfaces}


def set_static(connection, ipaddr, gateway=None, dns=None, disable_default_route=False):
    """Configure static IP for a connection."""
    resolved_connection = _resolve_connection(connection)
    log.info("Setting static IP for %s", resolved_connection)
    cmds = [
        [
            BIN["nmcli"],
            "con",
            "mod",
            resolved_connection,
            "ipv4.addresses",
            ipaddr,
            "ipv4.method",
            "manual",
        ],
        [
            BIN["nmcli"],
            "con",
            "mod",
            resolved_connection,
            "ipv4.never-default",
            "yes" if disable_default_route else "no",
        ],
    ]
    if gateway:
        cmds.append([BIN["nmcli"], "con", "mod", resolved_connection, "ipv4.gateway", gateway])
    if dns:
        cmds.append([BIN["nmcli"], "con", "mod", resolved_connection, "ipv4.dns", dns])

    for cmd in cmds:
        rc, _, err = sudo(cmd)
        if rc != 0:
            log.error("set_static failed: %s", err)
            raise RuntimeError(err)

    sudo([BIN["nmcli"], "con", "up", resolved_connection])
    return {"status": "ok", "mode": "static", "connection": resolved_connection}


def set_dhcp(connection, disable_default_route=False):
    """Set connection to DHCP."""
    resolved_connection = _resolve_connection(connection)
    log.info("Setting DHCP on %s", resolved_connection)
    cmds = [
        [BIN["nmcli"], "con", "mod", resolved_connection, "ipv4.method", "auto"],
        [
            BIN["nmcli"],
            "con",
            "mod",
            resolved_connection,
            "ipv4.never-default",
            "yes" if disable_default_route else "no",
        ],
        [BIN["nmcli"], "con", "up", resolved_connection],
    ]
    for cmd in cmds:
        rc, _, err = sudo(cmd)
        if rc != 0:
            log.error("set_dhcp failed: %s", err)
            raise RuntimeError(err)
    return {"status": "ok", "mode": "dhcp", "connection": resolved_connection}


def set_dns(connection, dns):
    """Set DNS for a given connection."""
    log.info("Setting DNS for %s: %s", connection, dns)
    rc, _, err = sudo([BIN["nmcli"], "con", "mod", connection, "ipv4.dns", dns])
    if rc != 0:
        log.error("set_dns failed: %s", err)
        raise RuntimeError(err)
    sudo([BIN["nmcli"], "con", "up", connection])
    return {"status": "ok", "dns": dns}

def network_page():
    """Return the context needed to render the network page.

    The function normalises errors so the caller can decide how to display
    them without having to repeat the probing logic.
    """

    data = list_interfaces()
    if isinstance(data, dict) and data.get("error"):
        return {"ifaces": [], "error": data["error"]}
    return {"ifaces": data, "error": None}

def network_static(connection, ipaddr, gateway=None, dns=None, disable_default_route=False):
    """Wrapper for setting static IP from web UI."""
    return set_static(connection, ipaddr, gateway, dns, disable_default_route)

def network_dhcp(connection, disable_default_route=False):
    """Wrapper for enabling DHCP from web UI."""
    return set_dhcp(connection, disable_default_route)
