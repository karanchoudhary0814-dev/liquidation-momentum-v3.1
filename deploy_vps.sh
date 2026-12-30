#!/usr/bin/env bash
set -euo pipefail

APP_DIR="/opt/liq-mom-v31"
echo "==> Deploying Liquidation Momentum v3.1 to ${APP_DIR}"

sudo mkdir -p "${APP_DIR}"
sudo chown -R "$USER:$USER" "${APP_DIR}"
cp -f bot.py delta_client.py strategy.py requirements.txt .env.example liq-mom-v31.service "${APP_DIR}/"
if [ -f .env ]; then
    cp -f .env "${APP_DIR}/.env"
fi

cd "${APP_DIR}"
python3 -m venv venv
./venv/bin/pip install -q -r requirements.txt

if [ ! -f .env ]; then
    cp .env.example .env
    echo "ACTION REQUIRED: Edit ${APP_DIR}/.env with your Delta API keys, then re-run:"
    echo "  sudo systemctl enable --now liq-mom-v31"
    exit 0
fi

# Smoke test first
./venv/bin/python bot.py --once --force

# Install & start systemd service
sed "s/User=ubuntu/User=$USER/g" liq-mom-v31.service | sudo tee /etc/systemd/system/liq-mom-v31.service > /dev/null
sudo systemctl daemon-reload
sudo systemctl enable --now liq-mom-v31
sudo systemctl status liq-mom-v31 --no-pager
echo "==> Live! Tail logs with: journalctl -u liq-mom-v31 -f"
