#!/bin/bash
set -e

echo "=== DTB Doctor Installer ==="

# Detect OS
if [ -f /etc/debian_version ]; then
    echo "Debian/Ubuntu detected. Installing dependencies via apt..."
    sudo apt-get update -qq
    sudo apt-get install -y -q python3-pip python3-fastapi python3-uvicorn device-tree-compiler git
else
    echo "Non-Debian system. Please ensure the following are installed manually:"
    echo "  - python3 (>= 3.10)"
    echo "  - pip"
    echo "  - fastapi and uvicorn"
    echo "  - dtc (device-tree-compiler)"
    echo "  - git"
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# On Debian 12+ / Ubuntu 23.04+ PEP 668 may block system pip installs.
# Use --break-system-packages only if you accept the risk, or use a venv instead.
PIP_INSTALL="pip install -e . || pip3 install -e . || pip install --break-system-packages -e . || pip3 install --break-system-packages -e ."

if [ -f setup.py ]; then
    eval "$PIP_INSTALL"
elif [ -f pyproject.toml ]; then
    eval "$PIP_INSTALL"
else
    echo "No setup.py or pyproject.toml found. Running in-place."
fi

echo ""
echo "Installation complete. Run 'dtb-doctor sync' to populate the reference vault."
