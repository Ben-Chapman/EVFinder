#!/usr/bin/env bash
# Copyright (C) 2023 - 2026 Ben Chapman
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

# Resilient Playwright browser and OS-dependency installer for GitHub Actions.
#
# GitHub-hosted Ubuntu runners occasionally land on a throttled azure.archive.ubuntu.com
# mirror where `playwright install --with-deps webkit` (~140 MB across ~190 .deb files)
# crawls at ~30-120 KB/s until the 20-minute job timeout cancels the run. This script:
#   1. Preserves and reuses cached .deb archives across runs via APT_CACHE_DIR.
#   2. Enforces bounded timeouts on both `install-deps` and `install` so worst-case
#      setup time stays well below the 15-20 minute job timeouts.
#   3. Automatically fails over from azure.archive.ubuntu.com to archive.ubuntu.com and
#      us.archive.ubuntu.com if an apt mirror stalls or errors.

set -euo pipefail

BROWSER="${BROWSER:?BROWSER must be set (e.g. chromium, firefox, webkit)}"
APT_CACHE_DIR="${APT_CACHE_DIR:-}"
DEPS_TIMEOUT_SECONDS="${DEPS_TIMEOUT_SECONDS:-120}"
BROWSER_TIMEOUT_SECONDS="${BROWSER_TIMEOUT_SECONDS:-120}"
PLAYWRIGHT_BIN="./node_modules/.bin/playwright"

if [ ! -x "$PLAYWRIGHT_BIN" ]; then
  echo "::error::Expected executable Playwright CLI at ${PLAYWRIGHT_BIN} (run npm ci first)."
  exit 1
fi

configure_apt() {
  sudo tee /etc/apt/apt.conf.d/99-playwright-resilient >/dev/null <<'EOF'
APT::Keep-Downloaded-Packages "true";
Acquire::Retries "3";
Acquire::http::Timeout "30";
Acquire::https::Timeout "30";
Acquire::ForceIPv4 "true";
EOF

  if [ -n "$APT_CACHE_DIR" ] && [ -d "$APT_CACHE_DIR" ]; then
    shopt -s nullglob
    local debs=("$APT_CACHE_DIR"/*.deb)
    shopt -u nullglob
    if [ "${#debs[@]}" -gt 0 ]; then
      echo "Seeding /var/cache/apt/archives with ${#debs[@]} cached .deb packages."
      sudo cp -n "${debs[@]}" /var/cache/apt/archives/ || true
    fi
  fi
}

switch_ubuntu_mirror() {
  local target_host="$1"
  echo "::warning::Switching Ubuntu apt mirrors to http://${target_host}/ubuntu for retry."
  # Rewrite only archive mirrors (azure.archive.ubuntu.com / archive.ubuntu.com),
  # leaving security.ubuntu.com untouched.
  local pattern='s|https?://(azure\.archive|archive|us\.archive)\.ubuntu\.com/ubuntu|http://'"${target_host}"'/ubuntu|g'
  if [ -f /etc/apt/apt-mirrors.txt ]; then
    sudo sed -i -E "$pattern" /etc/apt/apt-mirrors.txt
  fi
  if [ -f /etc/apt/sources.list ]; then
    sudo sed -i -E "$pattern" /etc/apt/sources.list
  fi
  shopt -s nullglob
  for src in /etc/apt/sources.list.d/*.list /etc/apt/sources.list.d/*.sources; do
    sudo sed -i -E "$pattern" "$src"
  done
  shopt -u nullglob
}

save_apt_cache() {
  if [ -z "$APT_CACHE_DIR" ]; then
    return 0
  fi
  mkdir -p "$APT_CACHE_DIR"
  shopt -s nullglob
  local debs=(/var/cache/apt/archives/*.deb)
  if [ "${#debs[@]}" -gt 0 ]; then
    cp -u "${debs[@]}" "$APT_CACHE_DIR"/
    local cached=("$APT_CACHE_DIR"/*.deb)
    echo "APT cache directory now holds ${#cached[@]} .deb packages."
  fi
  shopt -u nullglob
}

install_deps_with_failover() {
  local mirrors=("" "archive.ubuntu.com" "us.archive.ubuntu.com")
  local attempt=0
  local rc=0

  for mirror in "${mirrors[@]}"; do
    attempt=$((attempt + 1))
    if [ -n "$mirror" ]; then
      switch_ubuntu_mirror "$mirror"
    fi
    echo "Installing Playwright OS dependencies for ${BROWSER} (attempt ${attempt}/${#mirrors[@]}, timeout ${DEPS_TIMEOUT_SECONDS}s)..."
    set +e
    # Run the local playwright binary directly with `sudo -H` (never `npx` with runner's HOME)
    # so timeout can cleanly kill apt-get/dpkg without leaving root-owned files in ~/.npm.
    sudo -H env "PATH=$PATH" timeout --kill-after=15 "$DEPS_TIMEOUT_SECONDS" "$PLAYWRIGHT_BIN" install-deps "$BROWSER"
    rc=$?
    set -e
    if [ "$rc" -eq 0 ]; then
      return 0
    fi
    echo "::warning::playwright install-deps ${BROWSER} failed on attempt ${attempt} (exit ${rc})."
    sudo dpkg --configure -a || true
  done

  echo "::error::playwright install-deps ${BROWSER} failed after ${#mirrors[@]} attempts (last exit ${rc})."
  return "$rc"
}

install_browser_with_retries() {
  local max_attempts=2
  local attempt=1
  local rc=0

  while [ "$attempt" -le "$max_attempts" ]; do
    echo "Ensuring Playwright ${BROWSER} browser binary is installed (attempt ${attempt}/${max_attempts}, timeout ${BROWSER_TIMEOUT_SECONDS}s)..."
    set +e
    timeout --kill-after=15 "$BROWSER_TIMEOUT_SECONDS" "$PLAYWRIGHT_BIN" install "$BROWSER"
    rc=$?
    set -e
    if [ "$rc" -eq 0 ]; then
      return 0
    fi
    echo "::warning::playwright install ${BROWSER} failed on attempt ${attempt} (exit ${rc})."
    if [ "$attempt" -lt "$max_attempts" ]; then
      sleep 5
    fi
    attempt=$((attempt + 1))
  done

  echo "::error::playwright install ${BROWSER} failed after ${max_attempts} attempts (last exit ${rc})."
  return "$rc"
}

configure_apt
install_deps_with_failover
save_apt_cache
install_browser_with_retries
