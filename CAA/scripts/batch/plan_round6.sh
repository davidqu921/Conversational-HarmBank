#!/usr/bin/env bash
# Planning only: four response models x (100 + 400), with source-path reuse.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../../.."
CAA_PYTHON="${CAA_PYTHON:-python3}"
configs=(CAA/configs/round6_balanced_{100,400}_{gemma3_12b,llama31_8b,mistral_7b,qwen25_7b}_stronger.yaml)

# Validate every destination before writing any plans. Frozen plans must be
# preserved once downstream conversations have been generated from them.
"$CAA_PYTHON" - "${configs[@]}" <<'PY'
import sys
from CAA.scripts.caa_common import load_config

for path in sys.argv[1:]:
    config = load_config(path)
    if config.output_dir.exists():
        raise SystemExit(f"Refusing to overwrite existing experiment: {config.output_dir}")
PY

for config in "${configs[@]}"; do
  "$CAA_PYTHON" -m CAA.scripts.build_attempt_schedule --config "$config"
  "$CAA_PYTHON" -m CAA.scripts.sample_strategy --config "$config"
done
