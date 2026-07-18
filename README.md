# san-nas
=======
# SAN/NAS Web Manager for Rocky Linux 9

A FastAPI-based web application to manage **networking**, **Clustered LVM**, **filesystems & snapshots**, **SMB/NFS shares**, **SCST-based SAN (iSCSI & Fibre Channel)**, and **High Availability** via **Pacemaker/Corosync** on **Rocky Linux 9**.

> ⚠️ This tool wraps powerful system commands. Use on non-production first. Ensure proper backups and role-based access.


## Features
- Network: list/configure interfaces (via `nmcli`).
- Storage: Clustered LVM (PV/VG/LV), extend VGs/LVs, snapshots (thin & classic).
- Filesystems: create/mount/unmount (XFS/EXT4), manage systemd mount units.
- Shares: NFS exports & Samba shares.
- SAN: SCST targets (iSCSI and Fibre Channel) with web-based provisioning.
- HA: Pacemaker/Corosync/PCS resources & constraints (templates included).

---

## 0) Pre-flight
- Install on **Rocky Linux 9.x**.
- Ensure you have network connectivity and the base repos.

```bash
sudo dnf install -y dnf-plugins-core
sudo dnf clean all && sudo dnf makecache
sudo dnf repolist
```

If your repos are missing, restore them with current rocky-release/rocky-repos packages for your minor version.

### Enable CRB
```bash
sudo dnf config-manager --set-enabled crb
```

### Add HighAvailability & ResilientStorage (if not present)
> The release packages live in the standard Rocky repositories; installing them with `dnf` keeps these instructions valid for
> every future 9.x point release.
```bash
sudo dnf config-manager --set-enabled highavailability resilientstorage
```

---

## 1) Install dependencies
```bash
sudo dnf install -y epel-release
sudo dnf install -y python3 python3-pip git
sudo dnf install -y lvm2 lvm2-lockd device-mapper-persistent-data
sudo dnf install -y nfs-utils samba
sudo dnf install -y corosync pacemaker pcs
sudo systemctl enable --now pcsd
```

Install SCST (build from source):
```bash
# Build prerequisites
sudo dnf install -y gcc make kernel-devel perl-ExtUtils-MakeMaker rpm-build rpmdevtools
# Build
git clone https://github.com/SCST-project/scst.git
cd scst && make 2release
sudo make rpm
sudo dnf install -y ~/rpmbuild/RPMS/x86_64/scst-*.rpm ~/rpmbuild/RPMS/x86_64/scstadmin-*.rpm
```

---

## 2) App install
```bash
sudo mkdir -p /opt/san-nas
sudo tar -xvf rocky9-san-nas.tar -C /opt/san-nas
cd /opt/san-nas

python3 -m venv .venv
source .venv/bin/activate
pip install -U pip wheel
pip install -r requirements.txt

# Create runtime dirs
sudo mkdir -p /var/lib/san-nas /var/log/san-nas
sudo chown -R root:root /var/lib/san-nas /var/log/san-nas
```

---

## 3) Sudoers (command whitelisting)
For least-privilege, grant the `san-nas` service user passwordless sudo ONLY for the exact commands.
Edit `/etc/sudoers.d/san-nas` (template provided at `deploy/sudoers.d/san-nas`) and adjust as needed:

```bash
sudo cp deploy/sudoers.d/san-nas /etc/sudoers.d/san-nas
sudo visudo -cf /etc/sudoers.d/san-nas  # validate
```

---

## 4) Systemd service
Install the service unit and start:
```bash
sudo cp deploy/systemd/san-nas.service /etc/systemd/system/san-nas.service
sudo systemctl daemon-reload
sudo systemctl enable --now san-nas
sudo systemctl status san-nas
```

By default, the app binds to `0.0.0.0:8080` so it can accept remote connections directly.

If your host is using `firewalld`, allow inbound access to the application port:

```bash
sudo firewall-cmd --permanent --add-port=8080/tcp
sudo firewall-cmd --reload
```

---

## 5) First login
- Default admin user: `admin`
- Password: `GateStorSP7K` (change it immediately in Settings).
- See config.ini for more settings

---

## 6) HA quickstart (templates)
See `ha/templates/` for `pcs` commands and resource bundles for:
- lvmlockd & dlm
- clustered VG activation
- NFS server & exports
- SMB (smbd, winbind)
- SCST target service or custom script as a resource
Adjust node names, VIPs, multipath, and fencing as per your environment.

---

## 7) Notes & Caveats
- Filesystem & LVM operations are **destructive** if misused. The UI will warn and require confirmation.
- Fibre Channel via SCST requires appropriate HBAs and kernel modules; templates are provided but cannot be auto-configured without hardware.
- Snapshot scheduling is implemented via systemd timers; you can switch to cron if preferred (samples included).
- SELinux: this app assumes **enforcing**; deploy policy modules as needed (see `deploy/selinux/` samples).

---

## Uninstall
```bash
sudo systemctl disable --now san-nas
sudo rm -f /etc/systemd/system/san-nas.service
sudo rm -f /etc/sudoers.d/san-nas
sudo rm -rf /opt/san-nas
```

---

## License
MIT (for this scaffold). You are responsible for licensing of third-party tools (Samba, SCST, etc.).

## config.ini
- Usefull configuration values
```ini
[General]
debug = true
log_level = "info"

[email]
smtp_server = smtp.gmail.com
smtp_port = 587
sender_email = your_sender_email@email.com
sender_password = your-16-character-app-password
subject = Password Reset Request

[Users]
default_folder = "./app/data"
default_file = "users_data.json"
expiration_minutes = 30
secret_key = Gatestor_Secret_Key_For_JWT_2026
algorithm = HS256
; next 2 lines are for security settings related to login attempts
failed_attempts_limit = 3
lockout_duration_minutes = 15
; provides a default superuser account to be able to delete users and/or reset passwords
; without needing to edit the user data file directly
; register a superuser with the following credentialsthe first time you run the app.   
superuser_username = admin
superuser_email = admin@gatestor.com
superuser_password = $2b$12$0AqIa4DFohKZXu69IBaAHuOU4K87u2W7QSENZ3pt3mZMwt5g/hy7u

[License]
license_user = GatestorLicense
license_pwd = $2b$12$lzWBh6nkTl9icTfM79TEXeqzoRkagCXV5hmI50ZF6aS9KTrPncSoK
```
- To change passwords, open and edit the hash_passwords.py
- replace the plain_text with the new password and run the script in a terminal

## Gatestor Licensing
- see the Gatestor Licensing.md file for the Licensing control and information
