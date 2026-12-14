#!/usr/bin/env bash
# One-time setup on a fresh Oracle Cloud Ubuntu VM (Arm or x86).
# Run from the cloned repo:  bash deploy/oracle-setup.sh <your-hostname>
# Safe to run again.
set -euo pipefail

DOMAIN="${1:-}"
cd "$(dirname "$0")/.."

# 1. Docker
if ! command -v docker >/dev/null; then
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER"
fi

# 2. Open ports 80 and 443 in the VM's own firewall. Oracle's Ubuntu images ship
#    iptables rules that reject everything except SSH, on top of the cloud security list.
for port in 80 443; do
  if ! sudo iptables -C INPUT -p tcp --dport "$port" -j ACCEPT 2>/dev/null; then
    sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport "$port" -j ACCEPT
  fi
done
if command -v netfilter-persistent >/dev/null; then
  sudo netfilter-persistent save
fi

# 3. .env with fresh secrets (kept if it already exists)
if [ ! -f .env ]; then
  cp .env.example .env
  python3 scripts/gen_keys.py >> .env
  # gen_keys appends the secrets; drop the empty placeholders above them.
  sed -i '/^EE_SESSION_SECRET=$/d; /^EE_ENCRYPTION_KEY=$/d' .env
  chmod 600 .env
fi

# 4. Hostname: argument, else <public-ip>.sslip.io
if [ -z "$DOMAIN" ] && ! grep -q '^EE_DOMAIN=.\+' .env; then
  ip="$(curl -fsS https://api.ipify.org)"
  DOMAIN="${ip//./-}.sslip.io"
fi
if [ -n "$DOMAIN" ]; then
  sed -i "s/^EE_DOMAIN=.*/EE_DOMAIN=$DOMAIN/" .env
fi

echo
echo "Setup done. Hostname: $(grep '^EE_DOMAIN=' .env | cut -d= -f2)"
echo "Next: edit .env if you want (LLM key, backups), then run:"
echo "  sudo docker compose up -d --build"
