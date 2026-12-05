#!/usr/bin/env bash
# Install offline-deliverables on the Dell Pro Precision GB10 (ARM64, DGX OS / Ubuntu).
#   git clone https://github.com/balderasmx2/offline-deliverables ~/offline-deliverables
#   bash ~/offline-deliverables/scripts/install_gb10.sh
set -euo pipefail
cd "$(dirname "$0")/.."
command -v ffmpeg >/dev/null || sudo apt-get install -y ffmpeg
fc-list | grep -qi dejavu || sudo apt-get install -y fonts-dejavu-core || true
# --copies: real python binary inside .venv. Perplexity's sandbox refuses to exec a venv python that is a
# symlink into another install ("bad interpreter: Permission denied").
python3 -m venv --copies .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -e '.[test]'
.venv/bin/deliverables doctor
