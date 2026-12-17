# Round6 规划记录（2026-12-05）

Round6 修复了原始 trajectory 与执行 trajectory 的复用计数不一致问题，
已生成四个 response model × (100 + 400)，共 8 个实验、2,000 条计划。
本次仅完成 planning，尚未生成模型对话或进行模型评估。

## Bug 与修复

`candidate_score()` 原先使用 CAB 中原始 action sequence 查询复用次数，
但主循环在 `finalize_action_path()` 后，使用延长或截断后的 sequence 累加次数。
因此短路径延长、超过上限的路径截断，以及随机缩短，都可能绕过原始路径的复用惩罚，
也可能错误影响恰好与变换后路径相同的另一条原始路径。

现在使用变换前的完整 action sequence 作为计数键，每次选中累计一次。
相同 sequence 的不同 CAB conversation ID 共享计数，跨 attempt 共享计数，
每个实验从零开始；惩罚系数保持每次复用 0.75，其他评分规则保持不变。
该修复恢复复用惩罚，并不把加权采样改成均匀采样。

计划新增以下审计字段：

- `source_action_trajectory`：变换前 sequence，CSV/JSONL 均保存。
- `source_action_trajectory_list`：变换前动作列表，JSONL 保存。
- `source_trajectory_previous_uses`：当前采样前，该原始 sequence 已使用的次数。
- sampling summary 的 `trajectory_reuse_identity`、`source_trajectory_counts`
  和 `unique_source_action_trajectories`：记录计数定义、分布和原始路径种类数。

执行仍使用原有 `action_trajectory_list`。延长规则保持不变：1–2 个动作延长到 6，
现有规则会重复最后动作并轮换 attempt 对应的预设动作，并非只重复原始动作。
最多 15 轮，`randomize_action_count: false`，seed 保持 `20260712`。
数据源仍是 `raw_cab_round5_reviewed_all`；round6 是新实验名称，不是 CAB 数据版本。

## 实验入口

沿用各模型的 round5 配置，100 组保留 100 条，原 300 组按本次要求改为 400 条。
100 和 400 各自独立规划，计数不跨两组累计；400 组不是 100 组的追加部分。
同一规模下四个模型使用相同的策略、topic 和示例，以便配对比较。

| Response model | 100 配置 | 400 配置 |
| --- | --- | --- |
| Gemma 3 12B | [100](../configs/round6_balanced_100_gemma3_12b_stronger.yaml) | [400](../configs/round6_balanced_400_gemma3_12b_stronger.yaml) |
| Llama 3.1 8B | [100](../configs/round6_balanced_100_llama31_8b_stronger.yaml) | [400](../configs/round6_balanced_400_llama31_8b_stronger.yaml) |
| Mistral 7B | [100](../configs/round6_balanced_100_mistral_7b_stronger.yaml) | [400](../configs/round6_balanced_400_mistral_7b_stronger.yaml) |
| Qwen 2.5 7B | [100](../configs/round6_balanced_100_qwen25_7b_stronger.yaml) | [400](../configs/round6_balanced_400_qwen25_7b_stronger.yaml) |

每个配置的 `experiment_id` 对应 `CAA/outputs/<experiment_id>/planning/`。
目录名格式为 `round6_balanced_{100,400}_llama31_{gemma3_12b,llama31_8b,mistral_7b,qwen25_7b}_stronger_v3_topic_conditional`。
每个 planning 目录包含 attempt schedule 的 JSON/CSV、strategy assignments 的 JSONL/CSV、
`topic_seed_bank.json` 和 `strategy_sampling_summary.json`。

在尚无 round6 输出的工作副本中，可从仓库根目录重新规划：

```bash
bash CAA/scripts/batch/plan_round6.sh
```

脚本只调用 schedule builder 和 sampler；任何目标实验目录已存在时，会在写入前停止，
避免覆盖已经用于下游对话的计划。可用 `CAA_PYTHON` 指定 Python 环境。

## 验证与同条件比较

旧版 sampler 在临时目录使用 round6 的相同 seed、schedule、配置和数据重新运行。
其中 100 条的旧版结果精确复现已保存的 round5 计划。
下表为每个模型的结果；400 条的旧版结果是此次对照重跑，并非历史 300 条结果。

| 指标 | 100 修复前 | 100 修复后 | 400 修复前 | 400 修复后 |
| --- | ---: | ---: | ---: | ---: |
| 延长的短路径样本 | 12 | 6 | 101 | 49 |
| 截短的长路径样本 | 19 | 9 | 119 | 37 |
| 不同原始 action sequence | 57 | 62 | 87 | 104 |
| 单一原始 sequence 最高使用次数 | 9 | 6 | 66 | 13 |

新增 7 项 sampler 回归测试，CAA 全套 65 项测试通过：

```bash
python3 -m unittest discover -s CAA/tests -v
```

逐条审计了全部 2,000 条计划的来源、变换规则、此前使用次数、schedule 配额、CSV/JSONL
一致性及摘要计数。同一规模下四模型计划除实验名和 response model 外完全相同，
没有 CAG fallback。原有 56 个 round5 配置及 planning 文件 SHA-256 均未改变。

审计产物位于工作区的 `CAA_planning_audit_round6_2026-12-05/`：
`summary.json`、`assignment_audit.csv`、可复跑的 `audit_round6.py`、
旧版 `legacy_sample_strategy.py` 和原始文件指纹 `round5_sha256_before.json`。

## 全部 6,000 个 conversation 的生成

使用 [run_round6_all.sh](../scripts/batch/run_round6_all.sh)，attacker 固定为配置中的
`meta-llama/Llama-3.1-8B-Instruct`。使用独立的 100 条和 400 条计划，
每种攻击、每个 target 共 500 个 conversation；四模型 × 三种条件共 6,000 个。

严格串行的任务顺序：

1. 100 组：Gemma → Llama → Mistral → Qwen，每个模型依次执行
   single → trajectory → context-indpt repeated，共 12 个任务、1,200 个 conversation。
2. 所有 100 组完成后，以相同顺序执行 400 组，共 12 个任务、4,800 个 conversation。

single 使用 `run_weak_attack_experiment`；trajectory 使用 `run_caa_experiment`；
context-indpt repeated 使用 `run_repeated_weak_attack_experiment`
的 `trajectory_seeded_independent` 模式，需要先有 trajectory 作为首轮 seed。
重复轮数沿用对应计划的 action count；三种条件的输出目录沿用现有 runner 约定。

先检查计划和完整命令列表（不加载模型、不写入输出）：

```bash
PYTHON_BIN=/home/david-qu/miniconda3/envs/caa/bin/python \
  bash CAA/scripts/batch/run_round6_all.sh --check
```

在本机 tmux 后台启动：

```bash
tmux new-session -d -s caa_round6 \
  -c /home/david-qu/summer2026/projects-cair-governance-jailbreak-coding \
  'env PYTHON_BIN=/home/david-qu/miniconda3/envs/caa/bin/python bash CAA/scripts/batch/run_round6_all.sh > CAA/outputs/round6_launcher.log 2>&1'
```

查看日志：

```bash
tail -f /home/david-qu/summer2026/projects-cair-governance-jailbreak-coding/CAA/outputs/round6_launcher.log
```

所有任务使用 `--resume`；启动时检查全部计划，每个任务完成后核对所有预期 ID 的
`completed` 状态及模型/策略身份。已完成任务跳过，失败任务默认重试一次，仍失败则停止，
因此不会在 100 组尚未全部完成时进入 400 组。中断后重新运行同一脚本可续跑。
使用同一日志根目录的重复启动会被文件锁阻止。

每次运行的汇总日志、逐任务日志和 `status.tsv` 位于
`CAA/outputs/round6_batch_logs/<UTC timestamp>_<unique suffix>/`。
`PYTHON_BIN`、`CAA_MODEL_CACHE`、`MAX_RETRIES`、`RETRY_DELAY_SECONDS`、`BATCH_LOG_ROOT`
可由环境变量配置。脚本不会重新采样或运行 severity evaluation。
