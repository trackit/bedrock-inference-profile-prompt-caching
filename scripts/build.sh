#!/usr/bin/env bash
# Builds dist/agent.zip, the one package that all three stacks deploy.
set -euo pipefail
cd "$(dirname "$0")/.."
rm -rf agent/build && mkdir -p agent/build dist
# AgentCore runs on arm64 Linux, whatever machine you build on.
uv pip install --quiet --target agent/build --python-version 3.13 \
  --python-platform aarch64-manylinux_2_28 --only-binary :all: -r agent/requirements.txt
cp agent/*.py agent/build/
rm -f dist/agent.zip
(cd agent/build && find . -name __pycache__ -prune -o -type f -print | sort | zip -qX ../../dist/agent.zip -@)
ls -lh dist/agent.zip
