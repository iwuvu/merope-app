#!/usr/bin/env bash
# Merope's Linux box: turn this Ubuntu machine into an agent computer for Merope's sisters.
#
#   sudo bash scripts/box/install_linux_box.sh [--name studio-box] [--address 192.168.1.20]
#        [--subnet 192.168.1.0/24] [--api-port 8765] [--vnc-port 6080]
#
# Run it once with sudo, from a copy of Merope's folder on this machine. Running it again is safe: it only
# adds what is missing and keeps the pairing, the TLS certificate and the browser profile.
#
# What it adds, and nothing else:
#   - a system user "merope-box" (home /var/lib/merope-box/home, no login shell, no sudo)
#   - packages: xvfb openbox x11vnc novnc websockify python3 openssl curl nodejs npm iptables (only if missing),
#     and Google Chrome when no Chrome/Chromium is installed (on arm64: Playwright's Chromium for that user)
#   - the Claude Code CLI for that user only (~merope-box/.local/bin/claude)
#   - /opt/merope-box (the box agent), /etc/merope-box (settings + its own TLS certificate),
#     /var/lib/merope-box (jobs, the Chrome profile, the token hash)
#   - systemd units merope-box.service and merope-box-firewall.service
#   - firewall rules for ITS OWN two ports only: the LAN subnet may connect, everyone else is dropped
# It never touches other services: the studio on port 4747 (or anything else listening) is left alone, and the
# install stops if one of its own ports is already taken by something else.
set -euo pipefail

NAME="linux-box"
ADDRESS=""
SUBNET=""
API_PORT=8765
VNC_PORT=6080
BOX_USER="merope-box"
OPT=/opt/merope-box
ETC=/etc/merope-box
VAR=/var/lib/merope-box
HOME_DIR="$VAR/home"
PROTECTED_PORTS="4747"     # the owner's studio: never used, never firewalled by this script

say() { printf '\n== %s\n' "$*"; }
die() { printf '\nSTOP: %s\n' "$*" >&2; exit 1; }

while [ $# -gt 0 ]; do
  case "$1" in
    --name) NAME="$2"; shift 2 ;;
    --address) ADDRESS="$2"; shift 2 ;;
    --subnet) SUBNET="$2"; shift 2 ;;
    --api-port) API_PORT="$2"; shift 2 ;;
    --vnc-port) VNC_PORT="$2"; shift 2 ;;
    -h|--help) sed -n '2,22p' "$0"; exit 0 ;;
    *) die "unknown option $1 (see --help)" ;;
  esac
done

[ "$(id -u)" -eq 0 ] || die "run it with sudo: sudo bash $0"
command -v systemctl >/dev/null || die "this needs systemd (Ubuntu 22.04 or newer)"
[[ "$NAME" =~ ^[a-z0-9][a-z0-9-]{0,23}$ ]] || die "--name: lower-case letters, digits and dashes (like studio-box)"

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$(cd "$HERE/../.." && pwd)/merope/box_agent"
[ -f "$SRC/server.py" ] || die "can't find merope/box_agent next to this script (run it from Merope's folder)"

# ------------------------------------------------------------------------------------------------ the network
if [ -z "$ADDRESS" ]; then
  ADDRESS="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src"){print $(i+1); exit}}')"
fi
[ -n "$ADDRESS" ] || die "couldn't find this machine's LAN address; pass --address"
if [ -z "$SUBNET" ]; then
  DEV="$(ip -4 -o addr show | awk -v a="$ADDRESS" '{split($4,p,"/"); if(p[1]==a){print $2; exit}}')"
  CIDR="$(ip -4 -o addr show dev "$DEV" | awk -v a="$ADDRESS" '{split($4,p,"/"); if(p[1]==a){print $4; exit}}')"
  SUBNET="$(python3 -c 'import ipaddress,sys; print(ipaddress.ip_interface(sys.argv[1]).network)' "$CIDR")"
fi
python3 - "$ADDRESS" "$SUBNET" <<'PY' || die "--subnet must be a private LAN range that holds --address"
import ipaddress, sys
a, n = ipaddress.ip_address(sys.argv[1]), ipaddress.ip_network(sys.argv[2], strict=False)
sys.exit(0 if (a in n and n.is_private and n.prefixlen >= 8) else 1)
PY

for p in $API_PORT $VNC_PORT; do
  case " $PROTECTED_PORTS " in *" $p "*) die "port $p belongs to the studio; pick another with --api-port/--vnc-port" ;; esac
done
port_owner() { ss -ltnpH "sport = :$1" 2>/dev/null | head -1; }
for p in $API_PORT $VNC_PORT 8766 5977 9222; do
  owner="$(port_owner "$p")"
  if [ -n "$owner" ] && ! systemctl is-active --quiet merope-box.service; then
    die "port $p is already in use by something else: $owner"
  fi
done

say "Box: $NAME at $ADDRESS (LAN $SUBNET), job API :$API_PORT, screen :$VNC_PORT"

# ------------------------------------------------------------------------------------------------ packages
say "Packages (only the missing ones)"
NEED=""
for pkg in xvfb openbox x11vnc novnc websockify python3 openssl curl ca-certificates iptables nodejs npm; do
  dpkg -s "$pkg" >/dev/null 2>&1 || NEED="$NEED $pkg"
done
if [ -n "$NEED" ]; then
  apt-get update -qq
  # shellcheck disable=SC2086
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $NEED
fi

have_chrome() { command -v google-chrome-stable || command -v google-chrome || command -v chromium || command -v chromium-browser; }
if ! have_chrome >/dev/null; then
  if [ "$(dpkg --print-architecture)" = "amd64" ]; then
    say "Google Chrome"
    TMPD="$(mktemp -d)"
    curl -fsSL -o "$TMPD/chrome.deb" https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "$TMPD/chrome.deb"
    rm -rf "$TMPD"
  fi
fi

# ------------------------------------------------------------------------------------------------ its own user
say "User $BOX_USER"
if ! id "$BOX_USER" >/dev/null 2>&1; then
  useradd --system --home-dir "$HOME_DIR" --create-home --shell /usr/sbin/nologin "$BOX_USER"
fi
install -d -m 0750 -o "$BOX_USER" -g "$BOX_USER" "$VAR" "$HOME_DIR"
install -d -m 0755 "$OPT" "$OPT/bin"
install -d -m 0750 -o root -g "$BOX_USER" "$ETC" "$ETC/tls"

as_box() { sudo -u "$BOX_USER" -H env HOME="$HOME_DIR" PATH="$HOME_DIR/.local/bin:/usr/local/bin:/usr/bin:/bin" "$@"; }

if ! as_box bash -c 'command -v claude' >/dev/null 2>&1; then
  say "Claude Code CLI (for $BOX_USER only)"
  as_box bash -c 'curl -fsSL https://claude.ai/install.sh | bash'
fi
if ! have_chrome >/dev/null; then
  say "Chromium for $BOX_USER (Playwright's build; no Google Chrome for this CPU)"
  npx -y playwright@latest install-deps chromium
  as_box npx -y playwright@latest install chromium
fi
say "Playwright MCP (the sisters' browser tools)"
as_box npx -y @playwright/mcp@latest --help >/dev/null 2>&1 || true

# ------------------------------------------------------------------------------------------------ the agent
say "Box agent in $OPT"
rm -rf "$OPT/box_agent.new"
cp -r "$SRC" "$OPT/box_agent.new"
find "$OPT/box_agent.new" -name '__pycache__' -prune -exec rm -rf {} +
rm -rf "$OPT/box_agent"
mv "$OPT/box_agent.new" "$OPT/box_agent"
chmod -R go-w "$OPT"

cat > "$OPT/bin/merope-box" <<EOF
#!/usr/bin/env bash
# sudo $OPT/bin/merope-box pair          a new pairing code (shown once; the old one stops working)
# sudo $OPT/bin/merope-box fingerprint   the TLS certificate's SHA-256
set -euo pipefail
[ "\$(id -u)" -eq 0 ] || { echo "run it with sudo" >&2; exit 1; }
exec sudo -u $BOX_USER -H env HOME=$HOME_DIR PYTHONPATH=$OPT python3 -m box_agent "\$@" --config $ETC/box.json
EOF
chmod 0755 "$OPT/bin/merope-box"

cat > "$OPT/bin/firewall.sh" <<EOF
#!/usr/bin/env bash
# Merope box firewall: only $SUBNET may reach ports $API_PORT and $VNC_PORT. Touches nothing else.
set -euo pipefail
PORTS="$API_PORT,$VNC_PORT"
down() {
  while iptables -C INPUT -p tcp -m multiport --dports "\$PORTS" -j MEROPE_BOX 2>/dev/null; do
    iptables -D INPUT -p tcp -m multiport --dports "\$PORTS" -j MEROPE_BOX
  done
  iptables -F MEROPE_BOX 2>/dev/null || true
  iptables -X MEROPE_BOX 2>/dev/null || true
  while ip6tables -C INPUT -p tcp -m multiport --dports "\$PORTS" -j DROP 2>/dev/null; do
    ip6tables -D INPUT -p tcp -m multiport --dports "\$PORTS" -j DROP
  done
}
up() {
  down
  iptables -N MEROPE_BOX
  iptables -A MEROPE_BOX -s 127.0.0.0/8 -j RETURN
  iptables -A MEROPE_BOX -s "$SUBNET" -j RETURN
  iptables -A MEROPE_BOX -j DROP
  iptables -I INPUT 1 -p tcp -m multiport --dports "\$PORTS" -j MEROPE_BOX
  ip6tables -I INPUT 1 -p tcp -m multiport --dports "\$PORTS" -j DROP 2>/dev/null || true
  if command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q "Status: active"; then
    ufw allow from "$SUBNET" to any port "$API_PORT" proto tcp comment merope-box >/dev/null
    ufw allow from "$SUBNET" to any port "$VNC_PORT" proto tcp comment merope-box >/dev/null
  fi
}
case "\${1:-up}" in up) up ;; down) down ;; *) echo "usage: \$0 up|down" >&2; exit 2 ;; esac
EOF
chmod 0755 "$OPT/bin/firewall.sh"

# ------------------------------------------------------------------------------------------------ settings + TLS
say "Settings and TLS certificate"
python3 - "$ETC/box.json" "$NAME" "$ADDRESS" "$SUBNET" "$API_PORT" "$VNC_PORT" "$HOME_DIR" <<'PY'
import json, sys
path, name, addr, subnet, api, vnc, home = sys.argv[1:]
try:
    cfg = json.load(open(path))
except (OSError, ValueError):
    cfg = {}
cfg.update({"name": cfg.get("name") or name, "bind": addr, "api_port": int(api), "vnc_web_port": int(vnc),
            "allow": [subnet], "state_dir": "/var/lib/merope-box", "tls_cert": "/etc/merope-box/tls/cert.pem",
            "tls_key": "/etc/merope-box/tls/key.pem", "claude": [home + "/.local/bin/claude"], "python": "python3"})
json.dump(cfg, open(path, "w"), indent=2)
PY
chown root:"$BOX_USER" "$ETC/box.json"
chmod 0640 "$ETC/box.json"
if [ ! -s "$ETC/tls/cert.pem" ] || [ ! -s "$ETC/tls/key.pem" ]; then
  openssl req -x509 -nodes -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -days 3650 \
    -subj "/CN=merope-box-$NAME" -addext "subjectAltName=IP:$ADDRESS" \
    -keyout "$ETC/tls/key.pem" -out "$ETC/tls/cert.pem" >/dev/null 2>&1
fi
chown root:"$BOX_USER" "$ETC/tls/cert.pem" "$ETC/tls/key.pem"
chmod 0644 "$ETC/tls/cert.pem"
chmod 0640 "$ETC/tls/key.pem"

# ------------------------------------------------------------------------------------------------ systemd
say "Services"
cat > /etc/systemd/system/merope-box.service <<EOF
[Unit]
Description=Merope box agent (agent computer for Merope's sisters)
After=network-online.target
Wants=network-online.target merope-box-firewall.service

[Service]
User=$BOX_USER
Group=$BOX_USER
WorkingDirectory=$OPT
Environment=HOME=$HOME_DIR
Environment=PYTHONPATH=$OPT
Environment=PATH=$HOME_DIR/.local/bin:/usr/local/bin:/usr/bin:/bin
ExecStart=/usr/bin/python3 -m box_agent serve --config $ETC/box.json
Restart=on-failure
RestartSec=5
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=full
ProtectHome=yes
ReadWritePaths=$VAR

[Install]
WantedBy=multi-user.target
EOF
cat > /etc/systemd/system/merope-box-firewall.service <<EOF
[Unit]
Description=Merope box firewall (its own ports, LAN only)
Before=merope-box.service
After=network-pre.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=$OPT/bin/firewall.sh up
ExecStop=$OPT/bin/firewall.sh down

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now merope-box-firewall.service >/dev/null
systemctl restart merope-box-firewall.service
systemctl enable merope-box.service >/dev/null
systemctl restart merope-box.service

# ------------------------------------------------------------------------------------------------ pairing
FP="$(openssl x509 -in "$ETC/tls/cert.pem" -noout -fingerprint -sha256 | cut -d= -f2 | tr -d ':' | tr 'A-F' 'a-f')"
say "Done"
echo "Name:        $NAME"
echo "Address:     $ADDRESS   (job API :$API_PORT, screen :$VNC_PORT, LAN $SUBNET only)"
echo "Certificate: $FP"
if [ ! -s "$VAR/token.sha256" ]; then
  echo
  "$OPT/bin/merope-box" pair
else
  echo "Already paired. For a new pairing code: sudo $OPT/bin/merope-box pair"
fi
cat <<EOF

Next, once:
  1. Sign Claude Code in for the box user:  sudo -u $BOX_USER -H env HOME=$HOME_DIR $HOME_DIR/.local/bin/claude
     then type /login and follow the link (any browser). Close it with /exit.
  2. In Merope: Settings > Helpers & routines > Where agents work > Pair a Linux box:
     name "$NAME", address "$ADDRESS", and the pairing code above.
Uninstall any time: sudo bash $(dirname "$0")/uninstall_linux_box.sh
EOF
