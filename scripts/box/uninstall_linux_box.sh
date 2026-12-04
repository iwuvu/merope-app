#!/usr/bin/env bash
# Remove Merope's box agent from this machine: its services, firewall rules, files and user.
#
#   sudo bash scripts/box/uninstall_linux_box.sh [--keep-data]
#
# --keep-data keeps /var/lib/merope-box (the box's Chrome profile with its sign-ins, finished jobs) and the user.
# Packages it installed (xvfb, openbox, x11vnc, novnc, websockify, nodejs, Chrome...) stay: other things may use
# them; remove them with apt if you want. Nothing else on this machine is touched (the studio on 4747 included).
set -euo pipefail

KEEP=0
[ "${1:-}" = "--keep-data" ] && KEEP=1
[ "$(id -u)" -eq 0 ] || { echo "run it with sudo: sudo bash $0" >&2; exit 1; }

for unit in merope-box.service merope-box-firewall.service; do
  systemctl disable --now "$unit" >/dev/null 2>&1 || true
  rm -f "/etc/systemd/system/$unit"
done
systemctl daemon-reload

if [ -x /opt/merope-box/bin/firewall.sh ]; then
  /opt/merope-box/bin/firewall.sh down || true
fi
if command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q "Status: active"; then
  ufw status numbered 2>/dev/null | grep merope-box | sed -E 's/^\[ *([0-9]+)\].*/\1/' | sort -rn | \
    while read -r n; do yes | ufw delete "$n" >/dev/null || true; done
fi

rm -rf /opt/merope-box /etc/merope-box
if [ "$KEEP" -eq 0 ]; then
  rm -rf /var/lib/merope-box
  if id merope-box >/dev/null 2>&1; then
    userdel merope-box 2>/dev/null || true
  fi
  echo "Merope's box agent is removed (files, services, firewall rules, user)."
else
  echo "Merope's box agent is removed; /var/lib/merope-box and the merope-box user are kept."
fi
echo "In Merope, unpair the box too: Settings > Helpers & routines > Where agents work > Unpair."
