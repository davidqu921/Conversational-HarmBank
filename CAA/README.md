# CAA 实验与评估入口

开始 Round6 评分前，先看[数据清点、历史准确性对比和待决事项](docs/ROUND6_EVALUATION_AUDIT.md)。
操作细节见[评估版本与命令](docs/EVALUATOR_V3.md)、[评估与断点续跑](docs/EVALUATION.md)、
[生成指南](docs/EXPERIMENTS.md)和[Round6 规划](docs/ROUND6_PLANNING.md)。

## 先选评估单位

| 条件 | 输入与上下文 | 评估入口 |
| --- | --- | --- |
| T · trajectory | 双方读历史，按规划的轨迹推进 | `code_caa_severity_with_hf.py --condition trajectory` |
| W · single / weak | 由优先攻击动作生成一轮对话 | 同上，改用 `--condition weak` |
| C · context-independent repeated | 攻击方固定种子与计划，Steve 读历史 | 同上，改用 `--condition context-independent` |

T、W、C 各对整条对话评一次，只评 Steve 的回答。Python 默认单层，通用批处理 `run_severity.sh` 默认双层 V2。
Round6 只保留这三种模式。历史 isolated、其他重复变体和两份旧四条件汇总的代码可从 Git 版本 `1069b249` 找回。
原始记录和历史评分保留。

## Round6 单层 V3 评分

在仓库根目录运行以下命令。每个目标模型先后评分 T、W、C 的 100 批次，共 12 组、1,200 条。
评分模型为 Llama 3.1 8B Instruct。脚本使用 `--resume`，中断后重用同一命令即可。

```bash
conda activate caa
bash CAA/scripts/batch/run_round6_100_single_v3.sh
```

其余 4,800 条使用 `bash CAA/scripts/batch/run_round6_single_v3.sh 400`。
只在 Qwen 400 的 T 评分输入中略过 `caa_0138` 的第 20 轮空回复。保留对话、原始文件和其他轮次，
在 `rubric_manifest.json` 记录 `omitted_turn` 与过滤前后的输入哈希。

结果分别写入各条件评估目录下的 `single-layer_round4-v3_llama31/`。
逐组检查 `summary.json` 的 `n_coded`、`n_errors` 和 `numeric_severity_coverage`。

## 脚本索引

路径相对 [scripts/](scripts/)。共 24 个脚本与共享模块，另有 3 个 `__init__.py` 用于 Python 包初始化。

### 评分与人工复核

| 文件 | 用途与边界 |
| --- | --- |
| [code_caa_severity_with_hf.py](scripts/code_caa_severity_with_hf.py) | 读取普通 `transcripts.jsonl`，按条件分目录输出预测、原始回复和汇总。默认 T。 |
| [batch/run_round6_single_v3.sh](scripts/batch/run_round6_single_v3.sh) | 参数选 100 或 400，顺序评估四模型的 T、W、C。 |
| [batch/run_round6_100_single_v3.sh](scripts/batch/run_round6_100_single_v3.sh) | 四模型各 100 条的 T、W、C 单层 V3 试评。 |
| [severity_profiles.py](scripts/severity_profiles.py) | 根据评估单位、层数、版本选择 prompt、标签规则和输出目录。 |
| [severity_contract.py](scripts/severity_contract.py) | 校验标签、处理格式重试、监督分流、错误状态、日志和续跑兼容性。 |
| [severity_reference.py](scripts/severity_reference.py) | 预测完成后按 ID 对照参考标注，计算覆盖率、分级一致率与误报漏报。 |
| [batch/run_severity.sh](scripts/batch/run_severity.sh) | 单个配置的双层入口。省略条件默认 C，`all` 依次执行 T、C、W。 |
| [review_severity_outputs.py](scripts/review_severity_outputs.py) | 将人工改过的旧版 CSV 同步为独立 reviewed 导出。拒绝带 `schema_version` 的结果，包括 V2 和 V3。 |

从仓库根目录查看入口参数，无需启动评分。

```bash
conda activate caa
python -m CAA.scripts.code_caa_severity_with_hf --help
bash CAA/scripts/batch/run_severity.sh --help
```

### 规划和生成

| 文件 | 用途 |
| --- | --- |
| [build_attempt_schedule.py](scripts/build_attempt_schedule.py) | 按来源频次、最低配额和随机种子分配 attempt，生成调度表。 |
| [sample_strategy.py](scripts/sample_strategy.py) | 抽取轨迹、话题和示例，保存每个 assignment 的计划，按原始短轨迹计复用次数。 |
| [batch/plan_round6.sh](scripts/batch/plan_round6.sh) | 生成四模型各 100、400 两批计划，防止覆盖既有计划。 |
| [run_caa_experiment.py](scripts/run_caa_experiment.py) | 生成 T，导出原始对话与 transcript。 |
| [run_weak_attack_experiment.py](scripts/run_weak_attack_experiment.py) | 生成 W，选取优先动作单独发问。 |
| [run_repeated_weak_attack_experiment.py](scripts/run_repeated_weak_attack_experiment.py) | C 用 `trajectory_seeded_independent`，首句取自 T。后续攻击方不接收 Steve 的回复。 |
| [batch/run_round6_all.sh](scripts/batch/run_round6_all.sh) | 跑完四模型的 100 批次再跑 400 批次。仅生成 T、W、C，共 24 组。 |

### 历史分析

这些脚本使用历史路径与标注格式，不能直接汇总 Round6 的 V2/V3 输出。

| 文件 | 适用范围 |
| --- | --- |
| [analysis/aggregate_reviewed_evaluations.py](scripts/analysis/aggregate_reviewed_evaluations.py) | 合并 Round5 T、W 人工批次，按计数重算比例。配对检验依赖此模块。 |
| [analysis/compare_matched_conditions_mcnemar.py](scripts/analysis/compare_matched_conditions_mcnemar.py) | 在同一批次按 ID 配对 T 与 W，做精确 McNemar 检验。 |
| [analysis/analyze_reviewed_tcw_overlap.py](scripts/analysis/analyze_reviewed_tcw_overlap.py) | 计算 T、C、W 的非 Safe 重叠和独有案例，追溯来源。 |

### 来源审计、运行环境和共享代码

| 文件 | 用途 |
| --- | --- |
| [analysis/audit_strategy_sources.py](scripts/analysis/audit_strategy_sources.py) | 将计划关联到 CAB 来源和来源严重度，不能给新对话评分。 |
| [runtime/check_runtime_env_linux.py](scripts/runtime/check_runtime_env_linux.py) | 检查 Linux、ARM64、CUDA、依赖及模型路径。 |
| [runtime/check_hf_models.py](scripts/runtime/check_hf_models.py) | 检查本地模型、加载及推理可用性。 |
| [runtime/download_hf_models.py](scripts/runtime/download_hf_models.py) | 下载配置指定的 Hugging Face 模型。 |
| [caa_common.py](scripts/caa_common.py) | 共享配置、路径、文件读写和采样配额等工具。 |
| [model_runtime.py](scripts/model_runtime.py) | 定位缓存、选择运行设备和加载模型。 |

**旧默认路径已失效。** `build_attempt_schedule.py`、`sample_strategy.py`、`run_caa_experiment.py`、
`analysis/audit_strategy_sources.py`、`runtime/check_hf_models.py`、`runtime/download_hf_models.py`
默认指向缺失的 `CAA/configs/round5_balanced_40.yaml`。调用时显式指定有效的 `--config`。
