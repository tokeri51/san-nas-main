
"""Storage Area Network helpers built around SCST."""

from __future__ import annotations

import logging
import os
import shlex
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from .utils import BIN, sudo


def _get_scst_logger() -> logging.Logger:
    """Return a logger wired to the same handlers as ``uvicorn.error``."""

    logger = logging.getLogger("san-nas.san")
    parent = logging.getLogger("uvicorn.error")

    if not logger.handlers and parent.handlers:
        for handler in parent.handlers:
            logger.addHandler(handler)
        logger.setLevel(parent.level or logging.INFO)
        logger.propagate = False

    return logger


log = _get_scst_logger()

SCST_CONF_PATH = Path(os.environ.get("SCST_CONF_PATH", "/etc/scst.conf"))


def _env_flag(name: str, default: str = "0") -> bool:
    """Return ``True`` when environment variable ``name`` represents truth."""

    value = os.environ.get(name, default)
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


SCST_VERBOSE_LOGGING = 1

if SCST_VERBOSE_LOGGING:
    log.info("Detailed SCST logging enabled via SCST_VERBOSE_LOGGING=1.")


def _format_command(cmd: Iterable[str]) -> str:
    """Return a shell-escaped representation of ``cmd`` for logging."""

    return " ".join(shlex.quote(part) for part in cmd)


def _scst_command(args: Iterable[str]) -> Tuple[int, str, str]:
    """Execute an scstadmin command via sudo, returning ``(rc, out, err)``."""

    cmd = [BIN["scstadmin"]] + list(args)
    if SCST_VERBOSE_LOGGING:
        formatted = _format_command(cmd)
        log.info("Running SCST command: %s", formatted)
    else:
        formatted = ""

    rc, out, err = sudo(cmd, check=False)

    if SCST_VERBOSE_LOGGING:
        log_method = log.error if rc else log.info
        log_method("SCST command exit code %s: %s", rc, formatted or _format_command(cmd))
        if out:
            log_method("SCST stdout:\n%s", out)
        else:
            log_method("SCST stdout: <empty>")
        if err:
            log_method("SCST stderr:\n%s", err)
        else:
            log_method("SCST stderr: <empty>")

    return rc, out, err


def _run_scst_sequence(commands: Iterable[Iterable[str]]) -> Tuple[int, str, str]:
    """Run a sequence of SCST commands, aborting at the first failure."""

    outputs: List[str] = []
    for command in commands:
        rc, out, err = _scst_command(command)
        if rc != 0:
            return rc, out, err
        if out:
            outputs.append(out)
    return 0, "\n".join(outputs).strip(), ""


def scst_create_iscsi_target(iqn: str) -> Tuple[int, str, str]:
    """Create and enable an iSCSI target via SCST."""

    normalized = (iqn or "").strip()
    if not normalized:
        return 1, "", "Target IQN is required."

    commands = [
        ["-add_target", normalized, "-driver", "iscsi"],
        ["-enable_target", normalized, "-driver", "iscsi"],
        ["-write_config", str(SCST_CONF_PATH)],
    ]
    return _run_scst_sequence(commands)


def scst_create_vdisk(device_name: str, dev_path: str, handler: str = "vdisk_blockio") -> Tuple[int, str, str]:
    """Create a SCST virtual disk backed by ``dev_path``."""

    name = (device_name or "").strip()
    backing = (dev_path or "").strip()
    if not name:
        return 1, "", "VDisk name is required."
    if not backing:
        return 1, "", "A backing device path is required."

    commands = [
        ["-open_dev", name, "-handler", handler, "-attributes", f"filename={backing}"],
        ["-write_config", str(SCST_CONF_PATH)],
    ]
    return _run_scst_sequence(commands)


def scst_map_lun(driver: str, target: str, device_name: str, lun: str) -> Tuple[int, str, str]:
    """Expose an existing VDisk as a LUN on ``target``."""

    drv = (driver or "").strip()
    tgt = (target or "").strip()
    dev = (device_name or "").strip()
    if not drv:
        return 1, "", "Target driver is required."
    if not tgt:
        return 1, "", "Target name is required."
    if not dev:
        return 1, "", "VDisk name is required."

    try:
        lun_id = int((lun or "0").strip())
    except ValueError:
        return 1, "", "LUN must be an integer."
    if lun_id < 0:
        return 1, "", "LUN must be zero or a positive integer."

    commands = [
        ["-add_lun", str(lun_id), "-driver", drv, "-target", tgt, "-device", dev],
        ["-write_config", str(SCST_CONF_PATH)],
    ]
    return _run_scst_sequence(commands)


def scst_unmap_lun(driver: str, target: str, lun: str) -> Tuple[int, str, str]:
    """Remove a LUN from the specified ``target``."""

    drv = (driver or "").strip()
    tgt = (target or "").strip()
    if not drv:
        return 1, "", "Target driver is required."
    if not tgt:
        return 1, "", "Target name is required."

    try:
        lun_id = int((lun or "0").strip())
    except ValueError:
        return 1, "", "LUN must be an integer."
    if lun_id < 0:
        return 1, "", "LUN must be zero or a positive integer."

    commands = [
        ["-rem_lun", str(lun_id), "-driver", drv, "-target", tgt, "-force"],
        ["-write_config", str(SCST_CONF_PATH)],
    ]
    return _run_scst_sequence(commands)


def scst_set_target_enabled(driver: str, target: str, enabled: bool) -> Tuple[int, str, str]:
    """Enable or disable ``target`` for the specified SCST ``driver``."""

    drv = (driver or "").strip()
    tgt = (target or "").strip()
    if not drv:
        return 1, "", "Target driver is required."
    if not tgt:
        return 1, "", "Target name is required."

    action = "-enable_target" if enabled else "-disable_target"
    commands = [
        [action, tgt, "-driver", drv],
        ["-write_config", str(SCST_CONF_PATH)],
    ]
    return _run_scst_sequence(commands)


def parse_target_form_value(value: str) -> Tuple[str, str]:
    """Return ``(driver, target_name)`` from the encoded form value."""

    if not value:
        return "", ""
    if "|" in value:
        driver, target = value.split("|", 1)
    else:
        driver, target = "iscsi", value
    return driver.strip(), target.strip()


def _read_scst_conf() -> str:
    """Return the textual contents of ``scst.conf`` (or an empty string)."""

    try:
        return SCST_CONF_PATH.read_text()
    except FileNotFoundError:
        log.info("SCST configuration %s not found; treating as empty.", SCST_CONF_PATH)
        return ""
    except OSError as exc:  # pragma: no cover - depends on system state
        log.warning("Failed to read %s: %s", SCST_CONF_PATH, exc)
        raise


def _parse_scst_conf(text: str) -> Tuple[List[Dict], List[Dict]]:
    """Parse ``scst.conf`` into target and device summaries."""

    targets: List[Dict[str, object]] = []
    devices: List[Dict[str, str]] = []
    target_index: Dict[Tuple[str, str], Dict[str, object]] = {}
    device_index: Dict[str, Dict[str, str]] = {}

    stack: List[Tuple[str, Optional[str]]] = []
    current_driver: Optional[str] = None
    current_target: Optional[str] = None
    current_handler: Optional[str] = None

    for raw_line in text.splitlines():
        stripped_line = raw_line.split("#", 1)[0].strip()
        if not stripped_line:
            continue

        opens_block = stripped_line.endswith("{")
        content = stripped_line[:-1].strip() if opens_block else stripped_line

        if content.startswith("TARGET_DRIVER"):
            parts = content.split()
            if len(parts) >= 2:
                current_driver = parts[1]
                stack.append(("driver", current_driver))
            if not opens_block:
                current_driver = None
            continue

        if content.startswith("HANDLER"):
            parts = content.split()
            if len(parts) >= 2:
                current_handler = parts[1]
                stack.append(("handler", current_handler))
            if not opens_block:
                current_handler = None
            continue

        if content.startswith("TARGET"):
            parts = content.split()
            if len(parts) >= 2 and current_driver:
                current_target = parts[1]
                entry = {"driver": current_driver, "name": current_target, "luns": [], "enabled": True}
                targets.append(entry)
                target_index[(current_driver, current_target)] = entry
                if opens_block:
                    stack.append(("target", current_target))
            if not opens_block:
                current_target = None
            continue

        if content.startswith("DEVICE"):
            parts = content.split()
            if len(parts) >= 2:
                device_name = parts[1]
                entry = {"handler": current_handler or "", "name": device_name, "filename": ""}
                devices.append(entry)
                device_index[device_name] = entry
                if opens_block:
                    stack.append(("device", device_name))
            continue

        if content.startswith("LUN") and current_driver and current_target:
            parts = content.replace("{", "").split()
            if len(parts) >= 3:
                lun_id_str, device_name = parts[1], parts[2]
                try:
                    lun_id = int(lun_id_str)
                except ValueError:
                    lun_id = None
                entry = target_index.get((current_driver, current_target))
                if entry is not None and lun_id is not None:
                    entry.setdefault("luns", []).append({"lun": lun_id, "device": device_name})
            if opens_block:
                stack.append(("lun", None))
            continue

        if content == "}":
            if not stack:
                continue
            kind, value = stack.pop()
            if kind == "driver":
                current_driver = None
            elif kind == "target":
                current_target = None
            elif kind == "handler":
                current_handler = None
            continue

        if stack:
            kind, value = stack[-1]
            if kind == "device":
                device_entry = device_index.get(value or "")
                if device_entry and content.startswith("filename"):
                    parts = content.split(None, 1)
                    if len(parts) == 2:
                        device_entry["filename"] = parts[1]
                continue
            if kind == "target":
                target_name = value or ""
                driver_name = current_driver or ""
                entry = target_index.get((driver_name, target_name))
                if entry and content.lower().startswith("enabled"):
                    parts = content.split()
                    state = parts[1] if len(parts) >= 2 else "1"
                    entry["enabled"] = str(state).strip().lower() not in {"0", "false", "no", "off"}
            continue

        if opens_block:
            stack.append(("block", None))

    for target in targets:
        target["luns"] = sorted(target.get("luns", []), key=lambda item: item.get("lun", 0))

    return targets, devices


def get_scst_lun_usage(dev_path: str) -> List[Dict[str, object]]:
    """Return SCST LUN mappings that reference ``dev_path``."""

    normalized = os.path.realpath(dev_path)

    try:
        text = _read_scst_conf()
    except FileNotFoundError:
        return []
    except Exception as exc:  # pragma: no cover - depends on SCST environment
        log.warning("Unable to read SCST configuration: %s", exc)
        return []

    if not text.strip():
        return []

    targets, devices = _parse_scst_conf(text)

    matching_devices = set()
    for device in devices:
        filename = (device.get("filename") or "").strip().strip('"')
        if not filename:
            continue
        try:
            resolved = os.path.realpath(filename)
        except OSError:  # pragma: no cover - path may not exist
            resolved = filename
        if resolved == normalized or filename == dev_path:
            name = device.get("name")
            if name:
                matching_devices.add(name)

    if not matching_devices:
        return []

    usage: List[Dict[str, object]] = []
    for target in targets:
        for lun in target.get("luns", []):
            device_name = lun.get("device")
            if device_name in matching_devices:
                usage.append(
                    {
                        "driver": target.get("driver", ""),
                        "target": target.get("name", ""),
                        "lun": lun.get("lun"),
                        "device": device_name,
                    }
                )

    return usage


def _list_lvs() -> List[Dict[str, str]]:
    """Return LV metadata for populating UI selections."""

    from . import lvm  # Local import to avoid circular dependency during startup

    try:
        data = lvm.lvs()
    except Exception as exc:  # pragma: no cover - depends on system LVM state
        log.warning("Unable to query logical volumes: %s", exc)
        return []

    root_vgs = {str(name) for name in lvm._root_vg_names(data)}

    volumes: List[Dict[str, str]] = []
    for report in data.get("report", []):
        for lv in report.get("lv", []):
            vg_name = lv.get("vg_name")
            lv_name = lv.get("lv_name")
            if not vg_name or not lv_name:
                continue
            vg_str = str(vg_name)
            lv_str = str(lv_name)
            if root_vgs and vg_str in root_vgs:
                continue
            volumes.append(
                {
                    "vg": vg_str,
                    "lv": lv_str,
                    "path": f"/dev/{vg_str}/{lv_str}",
                    "size": lv.get("lv_size", ""),
                }
            )
    volumes.sort(key=lambda item: (item["vg"], item["lv"]))
    return volumes


def san_page() -> Dict[str, object]:
    """Return context data for the SAN overview page."""

    try:
        text = _read_scst_conf()
    except OSError as exc:
        targets: List[Dict[str, object]] = []
        devices: List[Dict[str, str]] = []
        error = str(exc)
    else:
        try:
            targets, devices = _parse_scst_conf(text)
            error = ""
        except Exception as exc:  # pragma: no cover - defensive guard
            log.error("Failed to parse %s: %s", SCST_CONF_PATH, exc)
            targets = []
            devices = []
            error = f"Unable to parse {SCST_CONF_PATH}: {exc}"

    return {
        "scst_conf_path": str(SCST_CONF_PATH),
        "scst_targets": targets,
        "scst_devices": devices,
        "scst_error": error,
        "lvs": _list_lvs(),
    }
