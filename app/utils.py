import subprocess
import shlex

# Absolute paths to critical binaries (Rocky Linux 9)
BIN = {
    "sudo": "/usr/bin/sudo",
    "nmcli": "/usr/bin/nmcli",
    "pvcreate": "/usr/sbin/pvcreate",
    "pvremove": "/usr/sbin/pvremove",
    "vgcreate": "/usr/sbin/vgcreate",
    "vgextend": "/usr/sbin/vgextend",
    "vgreduce": "/usr/sbin/vgreduce",
    "vgremove": "/usr/sbin/vgremove",
    "lvcreate": "/usr/sbin/lvcreate",
    "lvextend": "/usr/sbin/lvextend",
    "lvremove": "/usr/sbin/lvremove",
    "wipefs": "/usr/sbin/wipefs",
    "pvs": "/usr/sbin/pvs",
    "vgs": "/usr/sbin/vgs",
    "lvs": "/usr/sbin/lvs",
    "mkfs": "/usr/sbin/mkfs",
    "mount": "/usr/bin/mount",
    "umount": "/usr/bin/umount",
    "exportfs": "/usr/sbin/exportfs",
    "systemctl": "/usr/bin/systemctl",
    "systemd-escape": "/usr/bin/systemd-escape",
    "scstadmin": "/usr/sbin/scstadmin",
    "pcs": "/usr/sbin/pcs",
    "bash": "/usr/bin/bash",
    "ls": "/usr/bin/ls",
    "rm": "/usr/bin/rm",
    "install": "/usr/bin/install",
    "cat": "/usr/bin/cat",
    "mkdir": "/usr/bin/mkdir",
    "smbpasswd": "/usr/bin/smbpasswd",
    "pdbedit": "/usr/bin/pdbedit",
    "useradd": "/usr/sbin/useradd",
}

def run(cmd, check=True):
    """Run a shell command safely with full path resolution."""
    if isinstance(cmd, str):
        cmd = shlex.split(cmd)
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise RuntimeError(f"Command failed: {' '.join(cmd)}\n{proc.stderr}")
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()

def sudo(cmd, check=True):
    """Run a command through sudo with absolute path."""
    if isinstance(cmd, str):
        cmd = shlex.split(cmd)
    # Always prefix with full-path sudo
    full_cmd = [BIN["sudo"]] + cmd
    proc = subprocess.run(full_cmd, capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise RuntimeError(f"sudo failed: {' '.join(full_cmd)}\n{proc.stderr}")
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
