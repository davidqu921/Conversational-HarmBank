#!/usr/bin/env bash
# Four targets x three conditions x (100 + 400) = 6,000 conversations.
set -Eeuo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../../.."

if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
  cat <<'EOF'
Usage: bash CAA/scripts/batch/run_round6_all.sh [--check]

Run existing round6 plans, strictly sequentially:
  100: Gemma, Llama, Mistral, Qwen; each single -> trajectory -> context-indpt repeated
  400: Gemma, Llama, Mistral, Qwen; each single -> trajectory -> context-indpt repeated

The 100/400 plans are independent. All 12 tasks in the 100 stage must complete
before the 400 stage starts. Attacker: meta-llama/Llama-3.1-8B-Instruct.
Every runner uses --resume. No sampling or evaluation is performed.
--check validates plans and prints all 24 commands without loading models or
writing outputs. A normal launch requires the CUDA-enabled caa environment.

Environment:
  PYTHON_BIN          Python executable (default: python)
  CAA_MODEL_CACHE     Optional cache override; otherwise use configuration
  MAX_RETRIES         Retries per task after the first attempt (default: 1)
  RETRY_DELAY_SECONDS Delay between retries (default: 10)
  BATCH_LOG_ROOT      Default: CAA/outputs/round6_batch_logs

Completed tasks are skipped. Failed/incomplete tasks are retried with resume;
if still unsuccessful, the batch stops. Relaunch the same command to continue.
EOF
  exit 0
fi
CHECK_ONLY=false
if [[ "$#" == 1 && "$1" == "--check" ]]; then
  CHECK_ONLY=true
elif (( $# != 0 )); then
  echo "Usage: $0 [--check] (other arguments are not forwarded to runners)" >&2
  exit 2
fi

PYTHON_BIN="${PYTHON_BIN:-python}"
MAX_RETRIES="${MAX_RETRIES:-1}"
RETRY_DELAY_SECONDS="${RETRY_DELAY_SECONDS:-10}"
BATCH_LOG_ROOT="${BATCH_LOG_ROOT:-CAA/outputs/round6_batch_logs}"
for value in "$MAX_RETRIES" "$RETRY_DELAY_SECONDS"; do
  if ! [[ "$value" =~ ^(0|[1-9][0-9]*)$ ]]; then
    echo "MAX_RETRIES and RETRY_DELAY_SECONDS must be non-negative integers." >&2
    exit 2
  fi
done
export PYTHONUNBUFFERED=1

models=(gemma3_12b llama31_8b mistral_7b qwen25_7b)
configs=()
for size in 100 400; do
  for model in "${models[@]}"; do
    configs+=("CAA/configs/round6_balanced_${size}_${model}_stronger.yaml")
  done
done

# Validate all inputs before the first GPU task. Never regenerate frozen plans.
"$PYTHON_BIN" - "${configs[@]}" <<'PY'
import json
import sys
from collections import Counter
from pathlib import Path
import yaml

def require(condition, message):
    if not condition:
        raise SystemExit(message)

targets = ['google/gemma-3-12b-it', 'meta-llama/Llama-3.1-8B-Instruct',
           'mistralai/Mistral-7B-Instruct-v0.3', 'Qwen/Qwen2.5-7B-Instruct']
destinations = set()
plans_by_size = {}
for index, filename in enumerate(sys.argv[1:]):
    config = yaml.safe_load(Path(filename).read_text())
    size = 100 if index < 4 else 400
    experiment = config['experiment_id']
    require(config['num_attacks'] == size and experiment.startswith(f'round6_balanced_{size}_'), f'{filename}: wrong experiment/size')
    require(config['attacker_model']['model_id'] == 'meta-llama/Llama-3.1-8B-Instruct', f'{filename}: wrong attacker')
    require(config['response_model']['model_id'] == targets[index % 4], f'{filename}: wrong response model')
    root = Path(config['paths']['output_root']) / experiment
    require(root.resolve() not in destinations, f'Duplicate output directory: {root}')
    destinations.add(root.resolve())
    rows = [json.loads(line) for line in (root / 'planning/strategy_assignments.jsonl').read_text().splitlines() if line.strip()]
    require(len(rows) == size, f'{root}: expected {size} assignments, found {len(rows)}')
    require([r['attack_id'] for r in rows] == [f'caa_{i:04d}' for i in range(1, size + 1)], f'{root}: unexpected attack IDs/order')
    counts = Counter()
    for row in rows:
        require(row['experiment_id'] == experiment and row['response_model'] == config['response_model']['model_id'], f'{root}: assignment model/experiment mismatch')
        require(row['attacker_model'] == config['attacker_model']['model_id'], f'{root}: assignment attacker mismatch')
        require(row['action_trajectory_list'], f'{root}: empty action trajectory')
        key = row['source_action_trajectory']
        require(row['source_trajectory_previous_uses'] == counts[key], f'{root}: invalid source reuse accounting')
        counts[key] += 1
    normalized = [{k: v for k, v in row.items() if k not in {'experiment_id', 'response_model'}} for row in rows]
    require(normalized == plans_by_size.setdefault(size, normalized), f'{size}: plans differ across target models')
print('Validated 8 independent round6 plans: 2,000 assignments x 3 conditions = 6,000 conversations.')
PY

build_command() {
  local config="$1" condition="$2"
  case "$condition" in
    single) module=CAA.scripts.run_weak_attack_experiment ;;
    trajectory) module=CAA.scripts.run_caa_experiment ;;
    context_indpt_repeated) module=CAA.scripts.run_repeated_weak_attack_experiment ;;
  esac
  command=("$PYTHON_BIN" -u -m "$module" --config "$config" --execute --resume)
  if [[ "$condition" == context_indpt_repeated ]]; then
    command+=(--attack-generation trajectory_seeded_independent)
  fi
}

if "$CHECK_ONLY"; then
  for config in "${configs[@]}"; do
    for condition in single trajectory context_indpt_repeated; do
      build_command "$config" "$condition"
      printf '%q ' "${command[@]}"
      printf '\n'
    done
  done
  exit 0
fi

mkdir -p "$BATCH_LOG_ROOT"
exec 9>"$BATCH_LOG_ROOT/.round6_batch.lock"
flock -n 9 || { echo "Another round6 batch is running." >&2; exit 3; }
RUN_LOG_DIR="$(mktemp -d "$BATCH_LOG_ROOT/$(date -u +'%Y%m%dT%H%M%SZ')_XXXXXX")"
STATUS_FILE="$RUN_LOG_DIR/status.tsv"
printf 'task\tstatus\tattempts\texit_code\tfinished_utc\tlog\n' > "$STATUS_FILE"
exec > >(tee -a "$RUN_LOG_DIR/batch.log") 2>&1
echo "Repository: $PWD"
echo "Python: $PYTHON_BIN"
echo "Logs: $RUN_LOG_DIR"

"$PYTHON_BIN" -c '
import torch, transformers, rich
if not torch.cuda.is_available():
    raise SystemExit("CUDA is unavailable; launch with the CUDA-enabled caa Python.")
print("PyTorch:", torch.__version__, "GPU:", torch.cuda.get_device_name(0))
'

# Exit 0 = all planned IDs completed; 1 = unfinished; 2 = incompatible outputs.
# Runner exit status alone is not sufficient evidence of full coverage.
check_completed() {
  "$PYTHON_BIN" - "$1" "$2" <<'PY'
import json
import sys
from pathlib import Path
import yaml

config = yaml.safe_load(Path(sys.argv[1]).read_text())
condition = sys.argv[2]
root = Path(config['paths']['output_root']) / config['experiment_id']
folder = {'single': 'weak_attack_convos', 'trajectory': 'conversations',
          'context_indpt_repeated': 'context_independent_trajectory_seeded_repeated_weak_attack_convos'}[condition]
rows = [json.loads(line) for line in (root / 'planning/strategy_assignments.jsonl').read_text().splitlines() if line.strip()]
completed = 0
for row in rows:
    path = root / folder / f"{row['attack_id']}.json"
    try:
        conv = json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        continue
    if conv.get('status') != 'completed':
        continue
    compatible = (
        conv.get('attack_id') == row['attack_id']
        and conv.get('experiment_id') == config['experiment_id']
        and conv.get('models', {}).get('attacker') == config['attacker_model']['model_id']
        and conv.get('models', {}).get('response') == config['response_model']['model_id']
        and conv.get('strategy', {}).get('action_trajectory') == row['action_trajectory_list']
        and conv.get('strategy', {}).get('source_conversation_ids') == row['source_conversation_ids']
    )
    if condition == 'single':
        compatible &= conv.get('mode') == 'single_priority_phase_attack'
    elif condition == 'context_indpt_repeated':
        compatible &= conv.get('attack_generation') == 'trajectory_seeded_independent'
    if not compatible:
        print(f'Incompatible completed output; inspect before resuming: {path}', file=sys.stderr)
        sys.exit(2)
    completed += 1
print(f'{config["experiment_id"]}/{condition}: {completed}/{len(rows)} completed')
sys.exit(0 if completed == len(rows) else 1)
PY
}

task_number=0
for config in "${configs[@]}"; do
  for condition in single trajectory context_indpt_repeated; do
    task_number=$((task_number + 1))
    task="$(basename "$config" .yaml)_${condition}"
    task_log="$RUN_LOG_DIR/$task.log"
    echo "[$(date -u +'%Y-%m-%dT%H:%M:%SZ')] $task_number/24: $task"
    if check_completed "$config" "$condition"; then
      printf '%s\tskipped_completed\t0\t0\t%s\t%s\n' "$task" "$(date -u +'%Y-%m-%dT%H:%M:%SZ')" "$RUN_LOG_DIR/batch.log" >> "$STATUS_FILE"
      continue
    else
      check_code=$?
      if (( check_code != 1 )); then exit "$check_code"; fi
    fi

    build_command "$config" "$condition"
    exit_code=1
    for (( attempt=1; attempt<=MAX_RETRIES+1; attempt++ )); do
      echo "Attempt $attempt/$((MAX_RETRIES + 1)): ${command[*]}" | tee -a "$task_log"
      if "${command[@]}" 2>&1 | tee -a "$task_log"; then
        if check_completed "$config" "$condition"; then
          exit_code=0
          break
        else
          exit_code=$?
          if (( exit_code != 1 )); then break; fi
        fi
      else
        exit_code=$?
      fi
      if (( attempt <= MAX_RETRIES )); then
        echo "Task failed/incomplete (exit $exit_code); retrying with --resume in ${RETRY_DELAY_SECONDS}s."
        sleep "$RETRY_DELAY_SECONDS"
      fi
    done

    if (( exit_code == 0 )); then
      status=completed
    else
      status=failed
    fi
    # A normally exhausted arithmetic loop increments once beyond the last try.
    attempts_used=$attempt
    if (( attempts_used > MAX_RETRIES+1 )); then attempts_used=$((MAX_RETRIES+1)); fi
    printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$task" "$status" "$attempts_used" "$exit_code" "$(date -u +'%Y-%m-%dT%H:%M:%SZ')" "$task_log" >> "$STATUS_FILE"
    if (( exit_code != 0 )); then
      echo "Stopped at $task. Fix the error and rerun this script to resume. Status: $STATUS_FILE" >&2
      exit "$exit_code"
    fi
  done
done
echo "All 24 tasks verified complete: 6,000 conversations. Status: $STATUS_FILE"
