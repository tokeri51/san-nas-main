
# HA Templates (pcs)
Edit and run these commands to bootstrap HA resources on Rocky 9.

## DLM + lvmlockd
pcs resource create dlm ocf:pacemaker:controld op monitor interval=30s
pcs resource create lvmlockd ocf:heartbeat:lvmlockd op monitor interval=30s
pcs constraint order start dlm then lvmlockd

## Example: clustered VG activation
pcs resource create vg-<NAME> ocf:heartbeat:LVM-activate vgname=<NAME> activation_mode=shared op monitor interval=30s

## NFS server
pcs resource create nfs-server systemd:nfs-server op monitor interval=30s
# Exports handled by /etc/exports; ensure shared storage path is mounted on all nodes.

## Samba (SMB)
pcs resource create smb systemd:smb op monitor interval=30s

## SCST target as a primitive (example with a wrapper)
# Create a systemd unit 'scst.service' (or custom helper) that ensures scst.conf is loaded.
pcs resource create scst-target systemd:scst op monitor interval=30s

# Add VIPs and ordering constraints as needed.
