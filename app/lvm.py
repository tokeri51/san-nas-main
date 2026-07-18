import json
import logging
import os
import re
import shlex
import textwrap
from typing import Callable, Iterable, List, Optional, Set, Tuple, Union

from . import ha
from .utils import sudo, BIN
"""LVM convenience functions.

The FastAPI layer expects high level helpers such as ``lvm_page`` and
``do_pvcreate`` to live here.  Previously the routes wired themselves
directly to the command wrappers making it cumbersome to re-use the
behaviour elsewhere.  The new helpers are intentionally thin wrappers around
the existing building blocks so other code can depend on a stable API while
we keep the low level primitives for scripting purposes.
"""

log = logging.getLogger("san-nas.lvm")

SYSTEMD_MOUNT_OPTIONS = "defaults"
SYSTEMD_SNAPSHOT_TIMER_BOOT_DELAY = "5min"

# ---------- Helpers ----------

def _sanitize_resource_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "-", value.strip())
    return cleaned.strip("-") or "resource"

def _pcs_param(key: str, value: str) -> str:
    return f"{key}={shlex.quote(value)}"

def _create_filesystem_resource(
    vgname: str,
    lvname: str,
    device: str,
    mountpoint: str,
    fstype: Optional[str],
    options: Optional[str],
) -> Tuple[int, str, str, str]:
    sudo([BIN["mkdir"], "-p", mountpoint])
    resource_name = _sanitize_resource_name(f"fs-{vgname}-{lvname}")
    pcs_params = [
        _pcs_param("device", device),
        _pcs_param("directory", mountpoint),
    ]
    if fstype:
        pcs_params.append(_pcs_param("fstype", fstype))
    if options:
        pcs_params.append(_pcs_param("options", options))
    pcs_rc, pcs_out, pcs_err = ha.pcs_resource_create(
        resource_name,
        "ocf:heartbeat:Filesystem",
        " ".join(pcs_params),
    )
    return pcs_rc, pcs_out, pcs_err, resource_name

def _mkfs_path(fstype: str) -> str:
    """
    Return the absolute mkfs path for a given filesystem type.
    e.g., ext4 -> /usr/sbin/mkfs.ext4
    """
    return f"{BIN['mkfs']}.{fstype}"

def lv_path(vg: str, lv: str) -> str:
    """Device-mapper LV path like /dev/vgname/lvname."""
    return f"/dev/{vg}/{lv}"

# ---------- Queries (JSON) ----------

def pvs() -> dict:
    rc, out, err = sudo([BIN["pvs"], "--reportformat", "json"])
    if rc != 0:
        log.error("pvs failed: %s", err)
        raise RuntimeError(err)
    return json.loads(out)

def vgs() -> dict:
    rc, out, err = sudo([BIN["vgs"], "--reportformat", "json"])
    if rc != 0:
        log.error("vgs failed: %s", err)
        raise RuntimeError(err)
    return json.loads(out)

def lvs() -> dict:
    rc, out, err = sudo([BIN["lvs"], "--reportformat", "json", "-o", "vg_name,lv_name,lv_size,lv_attr,origin,segtype,data_percent,metadata_percent"])
    if rc != 0:
        log.error("lvs failed: %s", err)
        raise RuntimeError(err)
    return json.loads(out)


def _current_root_device() -> Optional[str]:
    """Return the device backing the current root filesystem."""

    try:
        with open("/proc/self/mounts", "r", encoding="utf-8") as handle:
            for line in handle:
                parts = line.split()
                if len(parts) >= 2 and parts[1] == "/":
                    return parts[0]
    except OSError as exc:  # pragma: no cover - depends on runtime environment
        log.warning("Unable to determine root filesystem device: %s", exc)
    return None


def _escape_mapper_name(name: str) -> str:
    """Return the device-mapper escaped name for VG/LV components."""

    return name.replace("-", "--")


def _device_paths_for_lv(vgname: str, lvname: str) -> Iterable[str]:
    """Yield possible device paths for a given LV."""

    yield f"/dev/{vgname}/{lvname}"
    yield f"/dev/mapper/{_escape_mapper_name(vgname)}-{_escape_mapper_name(lvname)}"


def _root_vg_names(lv_report: dict) -> Set[str]:
    """Return VG names that host the operating system root filesystem."""

    root_device = _current_root_device()
    if not root_device:
        return set()

    try:
        root_real = os.path.realpath(root_device)
    except OSError:
        root_real = root_device

    vg_names: Set[str] = set()
    if not isinstance(lv_report, dict):
        return vg_names

    report = lv_report.get("report")
    if not isinstance(report, list):
        return vg_names

    for block in report:
        if not isinstance(block, dict):
            continue
        entries = block.get("lv")
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            vgname = entry.get("vg_name")
            lvname = entry.get("lv_name")
            if not vgname or not lvname:
                continue
            for path in _device_paths_for_lv(str(vgname), str(lvname)):
                try:
                    candidate = os.path.realpath(path)
                except OSError:
                    candidate = path
                if candidate == root_real:
                    vg_names.add(str(vgname))
                    break
    return vg_names


def _filter_report_entries(report: dict, section: str, predicate: Callable[[dict], bool]) -> None:
    """Filter entries of an LVM report section in-place based on a predicate."""

    if not isinstance(report, dict):
        return

    blocks = report.get("report")
    if not isinstance(blocks, list):
        return

    for block in blocks:
        if not isinstance(block, dict):
            continue
        entries = block.get(section)
        if not isinstance(entries, list):
            continue
        filtered = [entry for entry in entries if not isinstance(entry, dict) or predicate(entry)]
        block[section] = filtered


def _collect_report_entries(report: dict, section: str) -> List[dict]:
    """Return a flat list of entries for ``section`` within an LVM report."""

    if not isinstance(report, dict):
        return []

    result: List[dict] = []
    blocks = report.get("report")
    if not isinstance(blocks, list):
        return result

    for block in blocks:
        if not isinstance(block, dict):
            continue
        entries = block.get(section)
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if isinstance(entry, dict):
                result.append(entry)
    return result

# ---------- PV Operations ----------

def pv_create(devices: str) -> None:
    """Initialize one or more block devices as LVM PVs."""
    rc, out, err = sudo([BIN["pvcreate"], "-ff", "-y", devices])
    if rc != 0:
        log.error("pvcreate %s failed: %s", devices, err)
        raise RuntimeError(err)
    log.info("pvcreate ok: %s", devices)


def pv_remove(device: str) -> Tuple[int, str, str]:
    """Remove LVM metadata from a PV."""
    cmd = [BIN["pvremove"], "-ff", "-y", device]
    rc, out, err = sudo(cmd, check=False)
    if rc != 0:
        log.error("pvremove %s failed: %s", device, err or out)
    else:
        log.info("pvremove %s ok", device)
    return rc, out, err

# ---------- VG Operations ----------

DeviceArgs = Union[str, Iterable[str]]


def _normalize_devices(devices: DeviceArgs) -> List[str]:
    """Return a list of device paths regardless of the input type."""

    if isinstance(devices, str):
        devices = devices.split()
    else:
        devices = list(devices)

    return devices


def vg_create(vgname: str, devices: DeviceArgs) -> Tuple[int, str, str]:
    dev_list = _normalize_devices(devices)
    if not dev_list:
        err = "No block devices specified"
        log.error("vgcreate %s failed: %s", vgname, err)
        return 1, "", err
    cmd = [BIN["vgcreate"], vgname] + dev_list
    rc, out, err = sudo(cmd, check=False)
    if rc != 0:
        log.error("vgcreate failed: %s", err or out)
    else:
        log.info("vgcreate %s ok (PVs: %s)", vgname, ", ".join(dev_list))
    return rc, out, err

def vg_extend(vgname: str, devices: DeviceArgs) -> Tuple[int, str, str]:
    dev_list = _normalize_devices(devices)
    if not dev_list:
        err = "No block devices specified"
        log.error("vgextend %s failed: %s", vgname, err)
        return 1, "", err
    cmd = [BIN["vgextend"], vgname] + dev_list
    rc, out, err = sudo(cmd, check=False)
    if rc != 0:
        log.error("vgextend failed: %s", err or out)
    else:
        log.info("vgextend %s ok (PVs: %s)", vgname, ", ".join(dev_list))
    return rc, out, err

def vg_reduce(vgname: str, devices: DeviceArgs) -> Tuple[int, str, str]:
    dev_list = _normalize_devices(devices)
    if not dev_list:
        err = "No block devices specified"
        log.error("vgreduce %s failed: %s", vgname, err)
        return 1, "", err
    cmd = [BIN["vgreduce"], vgname] + dev_list
    rc, out, err = sudo(cmd, check=False)
    if rc != 0:
        log.error("vgreduce failed: %s", err or out)
    else:
        log.info("vgreduce %s ok (PVs: %s)", vgname, ", ".join(dev_list))
    return rc, out, err


def vg_remove(vgname: str) -> Tuple[int, str, str]:
    cmd = [BIN["vgremove"], "-f", vgname]
    rc, out, err = sudo(cmd, check=False)
    if rc != 0:
        log.error("vgremove %s failed: %s", vgname, err or out)
    else:
        log.info("vgremove %s ok", vgname)
    return rc, out, err

# ---------- LV Operations ----------

def lv_create_linear(vgname: str, lvname: str, size: str) -> None:
    """Create a standard linear LV with size like '10G'."""
    cmd = [BIN["lvcreate"],"-W","y","--yes", "-L", size, "-n", lvname, vgname]
    rc, out, err = sudo(cmd)
    if rc != 0:
        log.error("lvcreate failed: %s", err)
        raise RuntimeError(err)
    log.info("lvcreate %s/%s (%s) ok", vgname, lvname, size)

def lv_create_thinpool(vgname: str, poolname: str, size: str) -> None:
    cmd = [BIN["lvcreate"], "-L", size, "--type", "thin-pool", "-n", poolname, vgname]
    rc, out, err = sudo(cmd)
    if rc != 0:
        log.error("lvcreate thin-pool failed: %s", err)
        raise RuntimeError(err)
    log.info("thin-pool %s/%s created (%s)", vgname, poolname, size)

def lv_create_thin(vgname: str, poolname: str, lvname: str, size: str) -> None:
    """Create a thin LV in an existing thin-pool."""
    cmd = [BIN["lvcreate"], "-V", size, "--type", "thin", "-n", lvname, f"{vgname}/{poolname}"]
    rc, out, err = sudo(cmd)
    if rc != 0:
        log.error("lvcreate thin failed: %s", err)
        raise RuntimeError(err)
    log.info("thin LV %s/%s created in pool %s", vgname, lvname, poolname)

def lv_extend(vgname: str, lvname: str, size: str, use_percent: bool = False) -> None:
    """
    Extend an LV. If use_percent=True, 'size' should be like '+100%FREE'.
    Otherwise 'size' is a size like '+10G'.
    """
    args = ["-l", size] if use_percent else ["-L", size]
    cmd = [BIN["lvextend"]] + args + [lv_path(vgname, lvname)]
    rc, out, err = sudo(cmd)
    if rc != 0:
        log.error("lvextend failed: %s", err)
        raise RuntimeError(err)
    log.info("lvextend %s/%s by %s ok", vgname, lvname, size)

def lv_remove(vgname: str, lvname: str) -> None:
    cmd = [BIN["lvremove"], "-f", lv_path(vgname, lvname)]
    rc, out, err = sudo(cmd)
    if rc != 0:
        log.error("lvremove failed: %s", err)
        raise RuntimeError(err)
    log.info("lvremove %s/%s ok", vgname, lvname)


def lv_wipe(vgname: str, lvname: str) -> Tuple[int, str, str]:
    """Remove filesystem signatures from an LV using wipefs."""

    cmd = [BIN["wipefs"], "-a", lv_path(vgname, lvname)]
    rc, out, err = sudo(cmd, check=False)
    if rc != 0:
        log.error("wipefs -a %s/%s failed: %s", vgname, lvname, err or out)
    else:
        log.info("wipefs -a %s/%s ok", vgname, lvname)
    return rc, out, err

def lv_snapshot(vgname: str, lvname: str, snap_name: str, size: str) -> None:
    """
    Create a snapshot LV of an existing LV.
    Example size: '5G'
    """
    cmd = [BIN["lvcreate"], "--size", size, "--snapshot", "--name", snap_name, lv_path(vgname, lvname)]
    rc, out, err = sudo(cmd)
    if rc != 0:
        log.error("snapshot create failed: %s", err)
        raise RuntimeError(err)
    log.info("snapshot %s for %s/%s created (%s)", snap_name, vgname, lvname, size)

# ---------- Filesystem & Mount ----------

def mkfs(vgname: str, lvname: str, fstype: str, mkfs_opts: Optional[List[str]] = None) -> None:
    """
    Create a filesystem on the LV. fstype like 'ext4', 'xfs'.
    """
    dev = lv_path(vgname, lvname)
    mkfs_cmd = [_mkfs_path(fstype)]
    if mkfs_opts:
        mkfs_cmd += mkfs_opts
    mkfs_cmd.append(dev)
    rc, out, err = sudo(mkfs_cmd)
    if rc != 0:
        log.error("mkfs failed: %s", err)
        raise RuntimeError(err)
    log.info("mkfs.%s on %s ok", fstype, dev)

def mount_lv(vgname: str, lvname: str, mountpoint: str, fstype: Optional[str] = None, opts: Optional[str] = None) -> None:
    """
    Mount LV to mountpoint. Optionally specify fstype and mount options.
    """
    dev = lv_path(vgname, lvname)
    # Ensure directory
    sudo([BIN["mkdir"], "-p", mountpoint])

    cmd = [BIN["mount"]]
    if fstype:
        cmd += ["-t", fstype]
    if opts:
        cmd += ["-o", opts]
    cmd += [dev, mountpoint]

    rc, out, err = sudo(cmd)
    if rc != 0:
        log.error("mount failed: %s", err)
        raise RuntimeError(err)
    log.info("Mounted %s at %s", dev, mountpoint)


def unmount_lv(vgname: str, lvname: str, mountpoint: str) -> None:
    """Unmount an LV from a mountpoint."""

    rc, out, err = sudo([BIN["umount"], mountpoint], check=False)
    if rc != 0:
        message = err or out or f"umount {mountpoint} failed"
        log.error("umount failed for %s/%s at %s: %s", vgname, lvname, mountpoint, message)
        raise RuntimeError(message)

    log.info("Unmounted %s/%s from %s", vgname, lvname, mountpoint)


def _default_mountpoint_for_lv(vgname: str, lvname: str) -> str:
    return f"/mnt/{vgname}/{lvname}"


def _systemd_mount_unit_name(mountpoint: str) -> str:
    rc, out, err = sudo([BIN["systemd-escape"], "--path", mountpoint])
    if rc != 0:
        log.error("systemd-escape failed for %s: %s", mountpoint, err or out)
        raise RuntimeError(err or out)
    return f"{out}.mount"


def _create_systemd_mount_unit(vgname: str, lvname: str, mountpoint: str, fstype: str) -> None:
    unit_name = _systemd_mount_unit_name(mountpoint)
    unit_path = f"/etc/systemd/system/{unit_name}"
    device = lv_path(vgname, lvname)

    unit_contents = textwrap.dedent(
        f"""
        [Unit]
        Description=Mount {device} on {mountpoint}
        After=local-fs.target

        [Mount]
        What={device}
        Where={mountpoint}
        Type={fstype}
        Options={SYSTEMD_MOUNT_OPTIONS}

        [Install]
        WantedBy=multi-user.target
        """
    ).strip()

    script = textwrap.dedent(
        f"""
        cat <<'EOF' > "{unit_path}"
        {unit_contents}
        EOF
        """
    )

    sudo([BIN["bash"], "-lc", script])
    sudo([BIN["systemctl"], "daemon-reload"])
    sudo([BIN["systemctl"], "enable", unit_name])
    log.info("systemd mount unit %s created for %s", unit_name, mountpoint)


def _snapshot_unit_base(vgname: str, lvname: str) -> str:
    return _sanitize_resource_name(f"lvm-snapshot-{vgname}-{lvname}")


def _snapshot_timer_interval(value: int, unit: str) -> str:
    if unit == "hours":
        return f"{value}h"
    if unit == "days":
        return f"{value}d"
    raise ValueError(f"Unsupported interval unit: {unit}")


def _remove_systemd_mount_unit(vgname: str, lvname: str) -> None:
    mountpoint = _default_mountpoint_for_lv(vgname, lvname)
    try:
        unit_name = _systemd_mount_unit_name(mountpoint)
    except Exception:
        log.warning("Unable to determine mount unit name for %s/%s", vgname, lvname)
        return

    unit_path = f"/etc/systemd/system/{unit_name}"
    exists_rc, _, _ = sudo([BIN["bash"], "-lc", f"[ -f '{unit_path}' ]"], check=False)
    if exists_rc != 0:
        log.debug("No systemd mount unit present at %s", unit_path)
        return

    script = textwrap.dedent(
        f"""
        {BIN["systemctl"]} disable {unit_name} >/dev/null 2>&1 || true
        {BIN["rm"]} -f "{unit_path}"
        {BIN["systemctl"]} daemon-reload >/dev/null 2>&1 || true
        """
    )

    sudo([BIN["bash"], "-lc", script])
    log.info("systemd mount unit %s removed", unit_name)

def do_pvcreate(dev):
    try:
        pv_create(dev)
    except Exception as exc:  # pragma: no cover - defensive
        log.exception("pvcreate failed: dev=%s", dev)
        return 1, "", str(exc)
    return 0, f"pvcreate {dev} ok", ""


def do_pvremove(dev):
    return pv_remove(dev)

def do_vgcreate(vgname, devs):
    return vg_create(vgname, devs)

def do_vgextend(vgname, dev):
    return vg_extend(vgname, dev)


def do_vgremove(vgname):
    return vg_remove(vgname)

def _split_lv_path(devpath: str) -> Tuple[str, str]:
    """Return (vgname, lvname) for device paths like '/dev/vg/lv'."""

    dev = devpath.strip()
    if dev.startswith("/dev/"):
        dev = dev[len("/dev/"):]
    parts = [p for p in dev.split("/") if p]
    if len(parts) != 2:
        raise ValueError(f"Invalid LV path '{devpath}'")
    return parts[0], parts[1]


def do_lvcreate(vgname, lvname, size):
    try:
        lv_create_linear(vgname, lvname, size)
    except Exception as exc:  # pragma: no cover - defensive
        log.exception("lvcreate failed: %s/%s size=%s", vgname, lvname, size)
        return 1, "", str(exc)
    return 0, f"lvcreate {vgname}/{lvname} ({size}) ok", ""


def do_lvextend(lvpath: str, size: str):
    try:
        vgname, lvname = _split_lv_path(lvpath)
        use_percent = "%" in size
        lv_extend(vgname, lvname, size, use_percent=use_percent)
    except Exception as exc:  # pragma: no cover - defensive
        log.exception("lvextend failed: %s size=%s", lvpath, size)
        return 1, "", str(exc)
    return 0, f"lvextend {lvpath} by {size} ok", ""


def _mounted_paths_for_lv(vgname: str, lvname: str) -> List[Tuple[str, str]]:
    """Return a list of ``(source, mountpoint)`` tuples for an LV."""

    device = lv_path(vgname, lvname)
    results: List[Tuple[str, str]] = []

    try:
        target_real = os.path.realpath(device)
    except OSError:
        target_real = device

    try:
        with open("/proc/self/mounts", "r", encoding="utf-8") as handle:
            lines = handle.readlines()
    except OSError as exc:  # pragma: no cover - depends on runtime environment
        log.warning("Unable to read mount table: %s", exc)
        return results

    for line in lines:
        parts = line.split()
        if len(parts) < 2:
            continue
        source, mountpoint = parts[0], parts[1]
        if not source.startswith("/"):
            continue
        try:
            source_real = os.path.realpath(source)
        except OSError:
            source_real = source
        if source == device or source_real == target_real:
            results.append((source, mountpoint))

    return results


def _scst_usage_for_lv(vgname: str, lvname: str) -> List[dict]:
    """Return SCST usage entries for the specified LV."""

    device = lv_path(vgname, lvname)
    try:
        from . import san  # Local import to avoid circular dependency
    except Exception:  # pragma: no cover - defensive import guard
        return []

    try:
        return san.get_scst_lun_usage(device)
    except Exception as exc:  # pragma: no cover - depends on SCST environment
        log.warning("Unable to query SCST usage for %s: %s", device, exc)
        return []


def do_lvremove(lvpath: str):
    try:
        vgname, lvname = _split_lv_path(lvpath)

        mounts = _mounted_paths_for_lv(vgname, lvname)
        if mounts:
            mountpoints = ", ".join(sorted({mp for _, mp in mounts}))
            return 1, "", f"Logical volume {lvpath} is mounted at {mountpoints}. Unmount before deleting."

        scst_usage = _scst_usage_for_lv(vgname, lvname)
        if scst_usage:
            formatted = "; ".join(
                f"{entry.get('target', 'unknown')} (driver {entry.get('driver', 'unknown')}, LUN {entry.get('lun', '?')})"
                for entry in scst_usage
            )
            return 1, "", f"Logical volume {lvpath} is in use by SCST: {formatted}."

        _remove_systemd_mount_unit(vgname, lvname)
        lv_remove(vgname, lvname)
    except Exception as exc:  # pragma: no cover - defensive
        log.exception("lvremove failed: %s", lvpath)
        return 1, "", str(exc)

    return 0, f"lvremove {lvpath} ok", ""


def do_lvwipe(lvpath: str):
    try:
        vgname, lvname = _split_lv_path(lvpath)

        mounts = _mounted_paths_for_lv(vgname, lvname)
        if mounts:
            mountpoints = ", ".join(sorted({mp for _, mp in mounts}))
            return 1, "", f"Logical volume {lvpath} is mounted at {mountpoints}. Unmount before wiping."

        scst_usage = _scst_usage_for_lv(vgname, lvname)
        if scst_usage:
            formatted = "; ".join(
                f"{entry.get('target', 'unknown')} (driver {entry.get('driver', 'unknown')}, LUN {entry.get('lun', '?')})"
                for entry in scst_usage
            )
            return 1, "", f"Logical volume {lvpath} is in use by SCST: {formatted}."

        rc, out, err = lv_wipe(vgname, lvname)
        if rc != 0:
            return rc, out, err or out or f"wipefs -a {lvpath} failed"

    except Exception as exc:  # pragma: no cover - defensive
        log.exception("lvwipe failed: %s", lvpath)
        return 1, "", str(exc)

    return 0, f"wipefs -a {lvpath} ok", ""


def do_lvumount(lvpath: str):
    try:
        vgname, lvname = _split_lv_path(lvpath)

        mounts = _mounted_paths_for_lv(vgname, lvname)
        mountpoints = sorted({mountpoint for _, mountpoint in mounts})

        if not mountpoints:
            return 0, f"No active mounts found for {lvpath}.", ""

        for mountpoint in mountpoints:
            unmount_lv(vgname, lvname, mountpoint)

    except Exception as exc:  # pragma: no cover - defensive
        log.exception("lvumount failed: %s", lvpath)
        return 1, "", str(exc)

    formatted = ", ".join(mountpoints)
    return 0, f"Unmounted {lvpath} from {formatted}", ""


def do_snapshot(lvpath: str, snapname: str, size: str):
    """Create an LVM snapshot."""

    try:
        vgname, lvname = _split_lv_path(lvpath)
        cmd = [BIN["lvcreate"], "-s", "-L", size, "-n", snapname, f"{vgname}/{lvname}"]
        rc, out, err = sudo(cmd, check=False)
    except Exception as exc:  # pragma: no cover - defensive
        log.exception("snapshot failed: source=%s snap=%s", lvpath, snapname)
        return 1, "", str(exc)
    if rc != 0:
        log.error("snapshot command failed: %s", err or out)
    return rc, out, err


def do_snapshot_schedule(
    lvpath: str,
    origin: str,
    size: str,
    interval_value: Union[str, int],
    interval_unit: str,
):
    try:
        vgname, lvname = _split_lv_path(lvpath)
        if not origin or str(origin).strip() in ("", "-"):
            return 1, "", f"Snapshot origin is required for {lvpath}."
        origin_name = str(origin).strip()
        size_value = str(size).strip()
        if not size_value:
            return 1, "", f"Snapshot size is required for {lvpath}."
        interval = int(interval_value)
        if interval <= 0:
            return 1, "", "Interval must be a positive integer."
        interval_unit = str(interval_unit).strip().lower()
        interval_spec = _snapshot_timer_interval(interval, interval_unit)

        snap_path = lv_path(vgname, lvname)
        origin_path = lv_path(vgname, origin_name)
        origin_ref = f"{vgname}/{origin_name}"

        unit_base = _snapshot_unit_base(vgname, lvname)
        service_name = f"{unit_base}.service"
        timer_name = f"{unit_base}.timer"
        service_path = f"/etc/systemd/system/{service_name}"
        timer_path = f"/etc/systemd/system/{timer_name}"

        resnap_script = textwrap.dedent(
            f"""
            if [ -e {shlex.quote(snap_path)} ] && [ -e {shlex.quote(origin_path)} ]; then
              {shlex.quote(BIN["lvremove"])} -f {shlex.quote(snap_path)} >/dev/null 2>&1 || exit 0
              {shlex.quote(BIN["lvcreate"])} -s -L {shlex.quote(size_value)} -n {shlex.quote(lvname)} {shlex.quote(origin_ref)}
            fi
            """
        ).strip()

        service_contents = textwrap.dedent(
            f"""
            [Unit]
            Description=Refresh LVM snapshot {snap_path}
            After=local-fs.target

            [Service]
            Type=oneshot
            ExecStart={BIN["bash"]} -lc {shlex.quote(resnap_script)}
            """
        ).strip()

        timer_contents = textwrap.dedent(
            f"""
            [Unit]
            Description=Schedule refresh for LVM snapshot {snap_path}

            [Timer]
            OnBootSec={SYSTEMD_SNAPSHOT_TIMER_BOOT_DELAY}
            OnUnitActiveSec={interval_spec}
            AccuracySec=1min
            Persistent=true
            Unit={service_name}

            [Install]
            WantedBy=timers.target
            """
        ).strip()

        install_script = textwrap.dedent(
            f"""
            cat <<'EOF' > "{service_path}"
            {service_contents}
            EOF
            cat <<'EOF' > "{timer_path}"
            {timer_contents}
            EOF
            {BIN["systemctl"]} daemon-reload
            {BIN["systemctl"]} enable {timer_name}
            {BIN["systemctl"]} restart {timer_name}
            """
        ).strip()

        sudo([BIN["bash"], "-lc", install_script])
    except ValueError as exc:
        return 1, "", str(exc)
    except Exception as exc:  # pragma: no cover - defensive
        log.exception("snapshot schedule failed: %s", lvpath)
        return 1, "", str(exc)

    message = f"Scheduled snapshot refresh for {lvpath} every {interval} {interval_unit}."
    return 0, message, ""

def do_snapshot_unschedule(lvpath: str):
    try:
        vgname, lvname = _split_lv_path(lvpath)
        unit_base = _snapshot_unit_base(vgname, lvname)
        service_name = f"{unit_base}.service"
        timer_name = f"{unit_base}.timer"
        service_path = f"/etc/systemd/system/{service_name}"
        timer_path = f"/etc/systemd/system/{timer_name}"

        script = textwrap.dedent(
            f"""
            {BIN["systemctl"]} disable --now {timer_name} >/dev/null 2>&1 || true
            {BIN["rm"]} -f "{timer_path}" "{service_path}"
            {BIN["systemctl"]} daemon-reload >/dev/null 2>&1 || true
            """
        ).strip()

        sudo([BIN["bash"], "-lc", script])
    except Exception as exc:  # pragma: no cover - defensive
        log.exception("snapshot unschedule failed: %s", lvpath)
        return 1, "", str(exc)

    return 0, f"Snapshot refresh schedule removed for {lvpath}.", ""

def lvm_page():
    """Collect the information displayed on the LVM overview page."""

    result = {
        "pvs": pvs(),
        "vgs": vgs(),
        "lvs": lvs(),
    }

    root_vgs = {str(name) for name in _root_vg_names(result["lvs"])}
    if root_vgs:
        _filter_report_entries(result["pvs"], "pv", lambda entry: str(entry.get("vg_name")) not in root_vgs)
        _filter_report_entries(result["vgs"], "vg", lambda entry: str(entry.get("vg_name")) not in root_vgs)
        _filter_report_entries(result["lvs"], "lv", lambda entry: str(entry.get("vg_name")) not in root_vgs)

    errors = {}
    for key in ("pvs", "vgs", "lvs"):
        value = result[key]
        if isinstance(value, dict) and value.get("error"):
            errors[key] = value["error"]
    result["errors"] = errors

    pv_entries = _collect_report_entries(result["pvs"], "pv")
    vg_entries = _collect_report_entries(result["vgs"], "vg")
    lv_entries = _collect_report_entries(result["lvs"], "lv")

    def _is_snapshot(entry: dict) -> bool:
        origin = entry.get("origin")
        if isinstance(origin, str) and origin.strip() not in ("", "-"):
            return True
        attr = entry.get("lv_attr")
        if isinstance(attr, str) and attr[:1].lower() == "s":
            return True
        segtype = entry.get("segtype")
        if isinstance(segtype, str) and "snapshot" in segtype.lower():
            return True
        return False

    def _lv_choice(entry: dict) -> Optional[dict]:
        vgname = entry.get("vg_name")
        lvname = entry.get("lv_name")
        if not vgname or not lvname:
            return None
        vg_str = str(vgname).strip()
        lv_str = str(lvname).strip()
        if not vg_str or not lv_str:
            return None
        return {"path": lv_path(vg_str, lv_str), "label": f"{vg_str}/{lv_str}", "vg": vg_str, "lv": lv_str}

    available_vgs = sorted({str(entry.get("vg_name")).strip() for entry in vg_entries if entry.get("vg_name")})
    extendable_vgs = available_vgs
    free_pvs = sorted(
        {
            str(entry.get("pv_name")).strip()
            for entry in pv_entries
            if entry.get("pv_name") and str(entry.get("vg_name") or "").strip() in ("", "-")
        }
    )

    lv_choices: List[dict] = []
    snapshot_sources: List[dict] = []
    mkfs_targets: List[dict] = []

    for entry in lv_entries:
        choice = _lv_choice(entry)
        if not choice:
            continue
        lv_choices.append({"path": choice["path"], "label": choice["label"]})
        if not _is_snapshot(entry):
            snapshot_sources.append({"path": choice["path"], "label": choice["label"]})
        if not _mounted_paths_for_lv(choice["vg"], choice["lv"]):
            mkfs_targets.append({"path": choice["path"], "label": choice["label"]})

    lv_choices.sort(key=lambda item: item["label"])
    snapshot_sources.sort(key=lambda item: item["label"])
    mkfs_targets.sort(key=lambda item: item["label"])

    result["choices"] = {
        "available_vgs": available_vgs,
        "extendable_vgs": extendable_vgs,
        "free_pvs": free_pvs,
        "lv_paths": lv_choices,
        "snapshot_sources": snapshot_sources,
        "mkfs_targets": mkfs_targets,
    }
    return result

def do_mkfs(fs: str, dev: str, opts: str = ""):
    try:
        vgname, lvname = _split_lv_path(dev)
        mkfs_opts = opts.split() if opts else None
        mkfs(vgname, lvname, fs, mkfs_opts)
        mountpoint = _default_mountpoint_for_lv(vgname, lvname)
        pcs_rc, pcs_out, pcs_err, resource_name = _create_filesystem_resource(
            vgname,
            lvname,
            dev,
            mountpoint,
            fs,
            None,
        )
        if pcs_rc != 0:
            message = pcs_err or pcs_out or "Failed to create PCS Filesystem resource."
            return 1, "", message
    except Exception as exc:  # pragma: no cover - defensive
        log.exception("filesystem resource create failed: fs=%s dev=%s", fs, dev)
        return 1, "", str(exc)
    return 0, f"Filesystem {fs} created on {dev}. PCS resource {resource_name} configured.", ""


def do_mount(dev: str, mnt: str, fs: str, opts: str = "defaults"):
    try:
        vgname, lvname = _split_lv_path(dev)
        pcs_rc, pcs_out, pcs_err, resource_name = _create_filesystem_resource(
            vgname,
            lvname,
            dev,
            mnt,
            fs or None,
            opts or None,
        )
        if pcs_rc != 0:
            message = pcs_err or pcs_out or "Failed to create PCS Filesystem resource."
            return 1, "", message
    except Exception as exc:  # pragma: no cover - defensive
        log.exception("filesystem resource create failed: dev=%s mnt=%s", dev, mnt)
        return 1, "", str(exc)
    return 0, f"PCS filesystem resource {resource_name} configured for {dev} at {mnt}.", ""
