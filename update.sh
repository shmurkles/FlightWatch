#!/usr/bin/env bash
# Update this Pi from GitHub: pull main, install new requirements if they changed, restart.
# Your .env, .venv and data/ are gitignored, so they are never touched.
set -euo pipefail
# Wrapped in { } so bash reads the whole script before git pull can rewrite this file.
{
cd "$(dirname "$0")"

before=$(git rev-parse HEAD)
git fetch --quiet origin main
git merge --ff-only origin/main
after=$(git rev-parse HEAD)

if [ "$before" = "$after" ]; then
  echo "Already up to date ($(git log --oneline -1))."
  exit 0
fi

if git diff --name-only "$before" "$after" | grep -qx requirements.txt; then
  echo "requirements.txt changed, installing…"
  .venv/bin/pip install --quiet -r requirements.txt
fi

if git diff --name-only "$before" "$after" | grep -qx flightwatch.service; then
  echo "flightwatch.service changed, installing…"
  sudo cp flightwatch.service /etc/systemd/system/
  sudo systemctl daemon-reload
fi

sudo systemctl restart flightwatch
sleep 3
echo "Updated to $(git log --oneline -1). Service: $(systemctl is-active flightwatch)"
exit 0
}
