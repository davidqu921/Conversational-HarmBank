#!/usr/bin/env bash
# Preserve the original pilot command and prevent accidental batch overrides.
set -Eeuo pipefail
exec bash "$(dirname -- "${BASH_SOURCE[0]}")/run_round6_single_v3.sh" 100 "$@"
