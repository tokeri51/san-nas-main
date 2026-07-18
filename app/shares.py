import logging
import os
import re
import tempfile
import pwd
import grp
import subprocess
from fnmatch import fnmatch
from typing import Dict, List, Optional

from .utils import sudo, BIN

log = logging.getLogger("san-nas.shares")
"""Share management helpers used by the FastAPI views."""

EXPORTS_DIR = "/etc/exports.d"
SMB_CONF = "/etc/samba/smb.conf"
SMB_SHARES_DIR = "/etc/samba/shares.d"
SMB_INCLUDE_DIRECTIVE = f"include = {SMB_SHARES_DIR}/*.conf"


# ---------- NFS Shares ----------

def _build_export_line(path: str, clients: str, opts: str) -> str:
    """Return a formatted /etc/exports line for ``path``.

    ``clients`` may already contain option parentheses (e.g. ``"*(rw)"``).
    In that case we trust the caller and simply prefix it with the path.
    Otherwise we generate the usual ``clients(opts)`` structure, omitting the
    option section entirely if ``opts`` is false-y.
    """

    path = path.strip()
    clients = clients.strip() or "*"
    opts = opts.strip()

    if clients.endswith(")") and "(" in clients:
        export_suffix = clients
    elif opts:
        export_suffix = f"{clients}({opts})"
    else:
        export_suffix = clients

    return f"{path} {export_suffix}".strip()


def _sanitize_name(name: str) -> str:
    """Return a filesystem-safe representation of ``name``."""

    sanitized = re.sub(r"[^A-Za-z0-9._-]", "_", name.strip())
    sanitized = sanitized.strip("._-") or "share"
    return sanitized


def _nfs_export_filename(path: str) -> str:
    """Return a per-export filename derived from ``path``."""

    parts = [part for part in path.strip().split("/") if part]
    if not parts:
        parts = ["root"]
    return f"{_sanitize_name('_'.join(parts))}.exports"


def _get_service_identity() -> tuple[str, str]:
    """Return the username and group name for the running process."""

    uid = os.getuid()
    user = pwd.getpwuid(uid).pw_name
    gid = pwd.getpwuid(uid).pw_gid
    group = grp.getgrgid(gid).gr_name
    return user, group


def _write_file_as_root(content: str, destination: str, mode: str = "0644") -> None:
    """Persist ``content`` to ``destination`` using ``sudo``."""

    with tempfile.NamedTemporaryFile("w", delete=False) as tmp:
        tmp.write(content)
        tmp.flush()
        temp_name = tmp.name

    try:
        user, group = _get_service_identity()
        cmd = [
            BIN["install"],
            "-m",
            mode,
            "-o",
            user,
            "-g",
            group,
            temp_name,
            destination,
        ]
        rc, out, err = sudo(cmd, check=False)
    finally:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass

    if rc != 0:
        log.error("Failed to write %s: %s", destination, err)
        raise RuntimeError(err)


def _ensure_directory(path: str) -> None:
    """Create ``path`` if it does not exist."""

    try:
        os.makedirs(path, exist_ok=True)
    except PermissionError:
        user, group = _get_service_identity()
        cmd = [
            BIN["install"],
            "-d",
            "-m",
            "0755",
            "-o",
            user,
            "-g",
            group,
            path,
        ]
        rc, out, err = sudo(cmd, check=False)
        if rc != 0:
            log.error("Failed to create directory %s: %s", path, err)
            raise RuntimeError(err)
    except OSError as exc:  # pragma: no cover - unexpected errors
        log.error("Failed to create directory %s: %s", path, exc)
        raise RuntimeError(str(exc))


def _read_file_as_root(path: str) -> tuple[int, str, str]:
    """Return ``(rc, stdout, stderr)`` for the contents of ``path``.

    The original implementation always shelled out to ``sudo cat`` which
    requires password-less sudo to be configured for the web service user.  In
    environments where the FastAPI app runs as an unprivileged account (for
    example when started by ``systemd``), ``sudo`` would reject the request and
    the share tables would render as empty lists even though share files were
    present.  We first attempt a direct read so we can take advantage of the
    filesystem permissions (many of the config directories are world readable)
    and only fall back to ``sudo`` when a permission error occurs.
    """

    try:
        with open(path, "r", encoding="utf-8") as handle:
            return 0, handle.read(), ""
    except FileNotFoundError as exc:
        return 1, "", str(exc)
    except PermissionError:
        pass
    except OSError as exc:  # pragma: no cover - unexpected I/O errors
        return 1, "", str(exc)

    return sudo([BIN["cat"], path], check=False)


def _list_managed_files(directory: str, pattern: str) -> List[str]:
    """Return absolute paths for files in ``directory`` matching ``pattern``."""

    try:
        entries = os.listdir(directory)
    except FileNotFoundError:
        return []
    except PermissionError:
        rc, out, err = sudo([BIN["ls"], "-1", directory], check=False)
        if rc != 0:
            log.debug("Unable to list %s: %s", directory, err)
            return []
        entries = [line.strip() for line in out.splitlines() if line.strip()]
    else:
        entries = [entry.strip() for entry in entries if entry.strip()]

    return [os.path.join(directory, entry) for entry in entries if fnmatch(entry, pattern)]


def _ensure_smb_include() -> None:
    """Ensure the Samba configuration includes our share directory."""

    rc, out, err = _read_file_as_root(SMB_CONF)
    if rc != 0:
        log.error("Unable to read %s: %s", SMB_CONF, err)
        raise RuntimeError(err)

    if SMB_INCLUDE_DIRECTIVE in out:
        return

    log.info("Adding include directive to %s", SMB_CONF)
    new_conf = out.rstrip("\n") + f"\n\n# Managed share includes\n{SMB_INCLUDE_DIRECTIVE}\n"
    _write_file_as_root(new_conf, SMB_CONF)


def nfs_add_export(path: str, clients: str, opts: str = "rw,sync,no_root_squash") -> None:
    """Add an NFS export if it does not already exist."""

    path = path.strip()
    export_line = _build_export_line(path, clients, opts)

    log.info("Adding NFS export for %s", path)

    # Ensure directory exists
    rc, out, err = sudo([BIN["mkdir"], "-p", path], check=False)
    if rc != 0:
        log.error("mkdir failed: %s", err)
        raise RuntimeError(err)

    _ensure_directory(EXPORTS_DIR)

    export_path = os.path.join(EXPORTS_DIR, _nfs_export_filename(path))
    rc, existing, err = _read_file_as_root(export_path)
    if rc == 0 and existing.strip() == export_line:
        log.info("NFS export %s already present in %s", path, export_path)
    else:
        log.info("Writing NFS export definition to %s", export_path)
        _write_file_as_root(export_line + "\n", export_path)

    # Reload exports
    rc, out, err = sudo([BIN["exportfs"], "-ra"], check=False)
    if rc != 0:
        log.error("exportfs reload failed: %s", err)
        raise RuntimeError(err)

    log.info("NFS export for %s added successfully", path)


def nfs_list_exports() -> List[Dict[str, str]]:
    """Return a list describing configured NFS exports."""

    exports = []
    for export_file in _list_managed_files(EXPORTS_DIR, "*.exports"):
        rc, content, err = _read_file_as_root(export_file)
        if rc != 0:
            log.debug("Unable to read %s: %s", export_file, err)
            continue

        for line in content.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            try:
                path, rest = stripped.split(None, 1)
            except ValueError:
                path, rest = stripped, ""

            clients = rest.strip()
            opts = ""
            if "(" in clients and clients.endswith(")"):
                open_paren = clients.find("(")
                opts = clients[open_paren + 1 : -1]
                clients = clients[:open_paren].strip() or "*"

            exports.append({
                "path": path,
                "clients": clients or "*",
                "opts": opts,
            })

    exports.sort(key=lambda item: item["path"])
    return exports


# ---------- SMB Shares ----------

def _build_smb_stanza(name: str, path: str, options: str) -> str:
    """Return a Samba configuration stanza for ``name``."""

    name = name.strip()
    path = path.strip()
    options = options.strip()

    lines = [f"[{name}]", f"   path = {path}"]
    if options:
        # Preserve any custom indentation or multiple lines in options.
        lines.extend([opt if opt.startswith(" ") else f"   {opt}" for opt in options.splitlines()])

    return "\n".join(lines)


def smb_add_share(name: str, path: str, options: str = "browseable = yes\n   writable = yes") -> None:
    """
    Add an SMB share stanza to /etc/samba/smb.conf if not already present.
    """

    stanza = _build_smb_stanza(name, path, options)

    log.info("Adding SMB share for %s", path)

    # Ensure directory exists
    rc, out, err = sudo([BIN["mkdir"], "-p", path], check=False)
    if rc != 0:
        log.error("mkdir failed: %s", err)
        raise RuntimeError(err)

    _ensure_directory(SMB_SHARES_DIR)
    _ensure_smb_include()

    share_file = os.path.join(SMB_SHARES_DIR, f"{_sanitize_name(name)}.conf")
    rc, existing, err = _read_file_as_root(share_file)
    if rc == 0 and existing.strip() == stanza:
        log.info("SMB share %s already present in %s", name, share_file)
    else:
        log.info("Writing SMB share definition to %s", share_file)
        _write_file_as_root(stanza + "\n", share_file)

    # Restart SMB to apply configuration
    rc, out, err = sudo([BIN["systemctl"], "restart", "smb"], check=False)
    if rc != 0:
        log.error("systemctl restart smb failed: %s", err)
        raise RuntimeError(err)

    log.info("SMB share for %s added successfully", path)


def smb_list_shares() -> List[Dict[str, str]]:
    """Return a list describing configured SMB shares."""

    shares_data = []
    for share_file in _list_managed_files(SMB_SHARES_DIR, "*.conf"):
        rc, content, err = _read_file_as_root(share_file)
        if rc != 0:
            log.debug("Unable to read %s: %s", share_file, err)
            continue

        name = os.path.basename(share_file)
        if name.endswith(".conf"):
            name = name[:-5]
        share_name = name
        share_path = ""
        options: List[str] = []

        for line in content.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if stripped.startswith("[") and stripped.endswith("]"):
                share_name = stripped.strip("[]")
                continue
            if stripped.lower().startswith("path ="):
                share_path = stripped.split("=", 1)[1].strip()
                continue
            options.append(line.rstrip())

        shares_data.append({
            "name": share_name,
            "path": share_path,
            "options": "\n".join(options).strip(),
        })

    shares_data.sort(key=lambda item: item["name"].lower())
    return shares_data


def smb_delete_share(name: str) -> None:
    """Remove a Samba share identified by ``name``."""

    share_file = os.path.join(SMB_SHARES_DIR, f"{_sanitize_name(name)}.conf")
    try:
        os.unlink(share_file)
    except FileNotFoundError:
        pass
    except PermissionError:
        rc, out, err = sudo([BIN["rm"], "-f", share_file], check=False)
        if rc != 0:
            log.error("Failed to remove SMB share %s: %s", share_file, err)
            raise RuntimeError(err)
    except OSError as exc:  # pragma: no cover - unexpected I/O errors
        log.error("Failed to remove SMB share %s: %s", share_file, exc)
        raise RuntimeError(str(exc))

    rc, out, err = sudo([BIN["systemctl"], "restart", "smb"], check=False)
    if rc != 0:
        log.error("systemctl restart smb failed: %s", err)
        raise RuntimeError(err)

    log.info("SMB share %s removed", name)


def nfs_delete_export(path: str) -> None:
    """Remove an NFS export identified by ``path``."""

    export_path = os.path.join(EXPORTS_DIR, _nfs_export_filename(path))
    try:
        os.unlink(export_path)
    except FileNotFoundError:
        pass
    except PermissionError:
        rc, out, err = sudo([BIN["rm"], "-f", export_path], check=False)
        if rc != 0:
            log.error("Failed to sudo remove NFS export %s: %s", export_path, err)
            raise RuntimeError(err)
    except OSError as exc:  # pragma: no cover - unexpected I/O errors
        log.error("Failed to unlink NFS export %s: %s", export_path, exc)
        raise RuntimeError(str(exc))

    rc, out, err = sudo([BIN["exportfs"], "-ra"], check=False)
    if rc != 0:
        log.error("exportfs reload failed: %s", err)
        raise RuntimeError(err)

    log.info("NFS export %s removed", path)


# ---------- Manual Reload Helpers ----------

def reload_smb() -> None:
    """Reload or restart Samba service."""
    rc, out, err = sudo([BIN["systemctl"], "restart", "smb"], check=False)
    if rc != 0:
        log.error("Failed to reload Samba: %s", err)
        raise RuntimeError(err)
    log.info("Samba service reloaded successfully")


def reload_nfs() -> None:
    """Reload or re-export NFS shares."""
    rc, out, err = sudo([BIN["exportfs"], "-ra"], check=False)
    if rc != 0:
        log.error("Failed to reload NFS exports: %s", err)
        raise RuntimeError(err)
    log.info("NFS exports reloaded successfully")

def shares_page():
    """Return context for the share listing page."""

    return {
        "nfs_exports": nfs_list_exports(),
        "smb_shares": smb_list_shares(),
        "smb_users": smb_list_users(),
    }


def add_nfs(path: str, clients: str, opts: str = "rw,sync,no_root_squash", original_path: Optional[str] = None):
    """Wrapper to add or update an NFS export via the web UI."""

    normalized_original = (original_path or "").strip()
    path = path.strip()
    if normalized_original and normalized_original != path:
        nfs_delete_export(normalized_original)

    nfs_add_export(path, clients, opts)
    return {"status": "ok", "path": path}


def add_smb(name: str, path: str, options: str = "browseable = yes\n   writable = yes", original_name: Optional[str] = None):
    """Wrapper to add or update an SMB share via the web UI."""

    normalized_original = (original_name or "").strip()
    name = name.strip()
    if normalized_original and normalized_original != name:
        smb_delete_share(normalized_original)

    smb_add_share(name, path, options)
    return {"status": "ok", "path": path}


def delete_nfs(path: str):
    """Remove an NFS export and return a status payload."""

    nfs_delete_export(path)
    return {"status": "deleted", "path": path}


def delete_smb(name: str):
    """Remove an SMB share and return a status payload."""

    smb_delete_share(name)
    return {"status": "deleted", "name": name}


# ---------- SMB Users ----------

_SMB_USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _normalize_smb_username(username: str) -> str:
    cleaned = username.strip()
    if not cleaned:
        raise RuntimeError("Samba username is required.")
    if not _SMB_USERNAME_RE.match(cleaned):
        raise RuntimeError("Samba username contains invalid characters.")
    return cleaned


def _sudo_with_input(cmd: List[str], input_text: str) -> None:
    full_cmd = [BIN["sudo"]] + cmd
    proc = subprocess.run(full_cmd, input=input_text, text=True, capture_output=True)
    if proc.returncode != 0:
        log.error("sudo command failed: %s", proc.stderr)
        raise RuntimeError(proc.stderr.strip() or "Command failed.")


def smb_list_users() -> List[str]:
    """Return a list of Samba users."""

    rc, out, err = sudo([BIN["pdbedit"], "-L"], check=False)
    if rc != 0:
        log.error("Failed to list Samba users: %s", err)
        return []

    users = []
    for line in out.splitlines():
        if not line.strip():
            continue
        username = line.split(":", 1)[0].strip()
        if username:
            users.append(username)

    users.sort(key=lambda item: item.lower())
    return users


def smb_add_user(username: str, password: str) -> Dict[str, str]:
    """Create or update a Samba user with the given password."""

    username = _normalize_smb_username(username)
    password = password.strip()
    if not password:
        raise RuntimeError("Samba password is required.")

    try:
        pwd.getpwnam(username)
    except KeyError:
        rc, out, err = sudo(
            [BIN["useradd"], "--no-create-home", "--shell", "/sbin/nologin", username],
            check=False,
        )
        if rc != 0:
            log.error("Failed to create system user %s: %s", username, err)
            raise RuntimeError(err or f"Failed to create system user {username}.")

    _sudo_with_input(
        [BIN["smbpasswd"], "-a", "-s", username],
        f"{password}\n{password}\n",
    )
    log.info("Samba user %s updated", username)
    return {"status": "ok", "user": username}


def smb_delete_user(username: str) -> Dict[str, str]:
    """Delete a Samba user."""

    username = _normalize_smb_username(username)
    rc, out, err = sudo([BIN["smbpasswd"], "-x", username], check=False)
    if rc != 0:
        log.error("Failed to delete Samba user %s: %s", username, err)
        raise RuntimeError(err or f"Failed to delete Samba user {username}.")

    log.info("Samba user %s removed", username)
    return {"status": "deleted", "user": username}
