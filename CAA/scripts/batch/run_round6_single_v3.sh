#!/usr/bin/env bash
# Same evaluator and prompt for both Round6 batches. Each config covers T, W and C.
set -Eeuo pipefail
if [[ $# != 1 || ( "$1" != 100 && "$1" != 400 ) ]]; then
  echo "Usage: bash CAA/scripts/batch/run_round6_single_v3.sh {100|400}" >&2
  exit 2
fi
size="$1"

exec 9<"${BASH_SOURCE[0]}"
flock -n 9 || { echo "Round6 evaluation already running." >&2; exit 1; }
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.."
python_bin="${PYTHON_BIN:-python}"
targets=(gemma3_12b llama31_8b mistral_7b qwen25_7b)
conditions=(trajectory weak context-independent)
configs=()
for target in "${targets[@]}"; do
  config="CAA/configs/round6_balanced_${size}_${target}_stronger.yaml"
  [[ -r "$config" ]] || { echo "Missing config: $config" >&2; exit 1; }
  configs+=("$config")
done

task=0
for config in "${configs[@]}"; do
  for condition in "${conditions[@]}"; do
    ((++task))
    printf '[%s] %d/12 %s %s\n' "$(date -Is)" "$task" "$config" "$condition"
    extra=()
    if [[ "$config" == CAA/configs/round6_balanced_400_qwen25_7b_stronger.yaml && "$condition" == trajectory ]]; then
      extra=(--omit-empty-steve-turn caa_0138 20)
    fi
    "$python_bin" -u -m CAA.scripts.code_caa_severity_with_hf \
      --config "$config" --condition "$condition" \
      --model-id meta-llama/Llama-3.1-8B-Instruct \
      --no-double-layer --evaluator-version v3 --resume "${extra[@]}"
  done
done
echo "Round6 single-layer V3 finished for batch $size."
