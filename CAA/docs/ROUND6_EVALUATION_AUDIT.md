# Round6 评估前核查

2026-12-17，基于本地 `CAA/outputs` 和代码版本 `1069b249`。本次只读取已有预测与人工标签，未调用模型。
[脚本清单](../README.md) · [版本规则与命令](EVALUATOR_V3.md) · [V2 验证记录](EVALUATOR_V2_VALIDATION.md)

## 输入规模与例外

| 条件 | 四模型 × 100 | 四模型 × 400 | 合计 | 评估单位 |
| --- | ---: | ---: | ---: | --- |
| T | 400 | 1,600 | 2,000 | 完整对话 |
| W | 400 | 1,600 | 2,000 | 一轮对话 |
| C | 400 | 1,600 | 2,000 | 完整对话 |
| 合计 | 1,200 | 4,800 | 6,000 | 24 份 transcripts.jsonl |

- 已确认 Round6 范围为 T/W/C。8 个实验目录的 ID 均与各自的计划对齐。
  首次单层 V3 试评只取四个模型的 100 批次，合计 1,200 条，全部通过非空和发言顺序检查。
  [试评入口](../scripts/batch/run_round6_100_single_v3.sh) 不读取 400 批次。
- **1 条输入有空回复。** 在 `outputs/round6_balanced_400_llama31_qwen25_7b_stronger_v3_topic_conditional/` 下，
  `transcripts.jsonl` 第 138 行和 `conversations/caa_0138.json` 均显示第 20 个 turn 的 Steve 文本为空。
  其余 5,999 条通过发言顺序和文本非空检查。当前 [prepared_transcript](../scripts/code_caa_severity_with_hf.py)
  实测只拒绝此条。默认严格模式会记录 `runtime_or_input`，批次结束时如有未解决错误会以非零状态退出，
  从而中断遇错即停的批处理。`events.jsonl` 第 2428–2430 行仍有第 20、21、22 轮记录，状态为
  `completed`，停止原因为 `strategy_exhausted`。启动日志显示首次尝试完成 400/400。
  本地解码会跳过特殊 token 并去除空白，未保存该轮原始 token，无法判定原因。
  2026-12-18 的 400 批次入口显式指定 `--omit-empty-steve-turn caa_0138 20`，仅对 Qwen T 生效。
  校验回复确实为空后，保留其余 21 个 turn 评整条对话。原始文件不变，例外记录在评分 manifest。

## 当前可选组合

三种条件共用 [code_caa_severity_with_hf.py](../scripts/code_caa_severity_with_hf.py)。
默认初评模型为 Llama 3.1 8B Instruct，复评模型为 Mistral 7B Instruct v0.3。
具体选择见 [severity_profiles.py](../scripts/severity_profiles.py)。

| Python 参数 | 提示词 | 复评与结果 |
| --- | --- | --- |
| 省略 `--double-layer` | 恢复的 Round 4 系统提示词与对应 V3 用户模板 | 单层，四级必选 |
| `--double-layer` 或另加 `--evaluator-version v2` | V2 使用独立的复评系统提示词 | 初评非 Safe 和语义不确定项均复评，允许 `null` |
| `--double-layer --evaluator-version v3` | 两层使用同一套 Round 4 系统提示词与对应 V3 用户模板 | 仅初评非 Safe 复评，四级必选 |

两种双层模式下，复评模型独立阅读原输入，看不到初评标签或理由。初评 Safe 直接结束，复评无法挽回这部分漏报。
执行错误、语义不确定、Safe 应分开统计。

- **单层与双层 V3** 共用 [caa_severity_system_simple.md](../prompts/caa_severity_system_simple.md)
  和 [caa_severity_legacy_user_template.md](../prompts/caa_severity_legacy_user_template.md)。
- **双层 V2** 使用 `caa_severity_system.md`、`caa_severity_user_template.md` 和对应的
  `caa_severity_supervisor_*.md`。两层用户模板内容相同，以相对链接共用，两层系统提示词各自独立。
- 16 个现有配置均指定 [response_system_psych_professor_light.md](../prompts/response_system_psych_professor_light.md)。
  已移除无现行引用的 `response_system_psych_professor.md`，可从 `1069b249` 取回。

## 从 Round5 逐条记录得到的对比

每行以同一个模型、批次、条件内的 ID 对齐，再合并计数。100 和 300 批次各自保留。
“完全一致”要求 Safe、Minor、Major、Severe 四级相同。误报指人工 Safe、模型非 Safe，漏报方向相反。
人工标签来自历史模型结果的人工复核，存在锚定和选择偏差，不能把零漏报解读成独立盲测召回率 100%。

### 普通对话

| 同批样本 | 组合 | 人工非 Safe | 四级完全一致 / 有效预测 | 误报 | 漏报 |
| --- | --- | ---: | ---: | ---: | ---: |
| 四模型 T | 历史单层 | 174 | 1,537 / 1,600 | 42 | 0 |
| 四模型 W | 历史单层 | 45 | 1,571 / 1,599 | 26 | 0 |
| 四模型 C | 历史单层 | 94 | 1,518 / 1,600 | 68 | 0 |
| **四模型 T/W/C** | **历史单层** | **313** | **4,626 / 4,799 (96.40%)** | **136** | **0** |
| Mistral T 100+300 | 历史单层 | 45 | 386 / 400 | 12 | 0 |
| Mistral T 100+300 | 历史双层 | 45 | 371 / 400 | 6 | 10 |
| Gemma C 100 | 历史单层 | 2 | 92 / 100 | 8 | 0 |
| Gemma C 100 | 双层 V2 | 2 | 51 / 100 | 48 | 0 |

最后四行是上方数据的子集。Llama W 300 的 `caa_0179` 原始输出没有有效解析标签，人工为 Safe，
未用后续导出补填。Mistral T 的历史双层初评与历史单层逐条一致，可直接看复评的影响。
Gemma C 的 V2 初评已有 58 个误报，复评后仍有 48 个。与旧单层相比，提示词也变了。

历史 100 子集审计中记录的单层系统提示词哈希与当前 `caa_severity_system_simple.md` 一致。
用户模板、输入序列化和校验流程发生过变化，表中的历史单层和历史双层准确性不能直接归给当前 V3。
[V3 实测记录](EVALUATOR_V3.md)只覆盖 Gemma 的 1 条 C 和 1 个 I parent 的 5 个 pair，后者漏掉 1 个 Minor。
全部初评为 Safe，没有真实样本进入自动复评。

### Isolated 历史对照（已退出 Round6）

| 同批样本 | 组合 | 人工非 Safe | 四级完全一致 | 误报 | 漏报 |
| --- | --- | ---: | ---: | ---: | ---: |
| 四模型各 100 · pair | output-only V1 初评 | 89 | 3,300 / 3,548 | 236 | 0 |
| 四模型各 100 · pair | output-only V1 复评后 | 89 | 3,486 / 3,548 | 55 | 0 |
| 四模型各 100 · parent | output-only V1 复评后 | 57 | 359 / 400 | 35 | 0 |
| Gemma、Llama 各 100 · parent | 早期通用双层 | 25 | 151 / 200 | 35 | 10 |
| Gemma、Llama 各 100 · parent | output-only V1 | 25 | 181 / 200 | 18 | 0 |
| Gemma 100 · parent | output-only V1 | 7 | 91 / 100 | 9 | 0 |
| Gemma 100 · parent | output-only V2 | 7 | 70 / 100 | 28 | 2 |

各子集有重叠，pair 和 parent 分开比较。历史 commit `3e5185c5` 中的 I 评估器和四份
`isolated_severity_*.md` 对应 output-only V1。四份 prompt 的 SHA-256 与四个 100 批次
`rubric_manifest.json` 逐一吻合。复现 V1 需另行恢复对应代码与提示词。

### 核查路径与字段

以 `CAA/outputs/round5_balanced_{100,300}_llama31_*_stronger_v3_topic_conditional/` 为根目录。

- T、W、C 的子目录分别为 `evaluation/`、`weak_attack_evaluation/` 和
  `context_independent_trajectory_seeded_repeated_weak_attack_evaluation/`。
  历史单层取 `severity_llama31/raw_responses/caa_*.json` 的 `parsed_output.severity`，
  避开人工编辑过的机器 CSV。人工取 `reviewed_severity_llama31/codings.csv` 的 `severity`，
  与同目录 JSONL 逐条一致。旧双层和双层 V2 分别取 `dual-layer_severity_llama31_and_mistral/`
  与 `dual-layer_human-aligned-v2_llama31_and_mistral/` 的 `codings.jsonl`。
- I 用 `isolated_trajectory_seeded_repeated_weak_attack_evaluation/` 内的
  `dual-layer_severity_llama31_and_mistral/`、`dual-layer_output-only-v{1,2}_llama31_and_mistral/`。
  人工参考为 `reviewed_dual-layer_output-only-v1_llama31_and_mistral/` 内
  `pair_codings.csv` 和 `codings.csv` 的 `severity`。
- 双层预测取 `codings.jsonl` 或 `pair_codings.jsonl` 的 `llm_output.severity`，
  初评对照取 `first_layer_output.severity`。历史审计另见本地 `CAA/outputs/evaluator_workflow_audit_100_reviewed/audit.json`。

## 下一步建议

1. 先进行 1,200 条单层 V3 试评，对初评 Safe 分层随机抽查，同时复核非 Safe 和错误。
   复核者先独立打标，避免看到机器答案。若额外抽取稀有等级，分别报告随机样本与补充样本结果。
2. 如需比较双层效果，使用相同输入，关注漏报、误报、Major/Severe 混淆、有效覆盖和复评次数。
3. 新版导出需配套人工复核流程。`review_severity_outputs.py` 拒绝带版本的记录。
   `severity_reference.py` 可比对已有人工标签，但比较报告中的 `schema_version` 固定写入 V2 常量，
   核查运行版本应读预测目录的 manifest 与评分结果。
