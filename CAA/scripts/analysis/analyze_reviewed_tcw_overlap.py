"""Recompute T/C/W overlaps from historical reviewed rows, with provenance.

Run from the project root: python3 -m CAA.scripts.analysis.analyze_reviewed_tcw_overlap
Only the dedicated tcw_overlap_reviewed output directory is written.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUTPUTS = ROOT / "CAA/outputs"
DEST = OUTPUTS / "tcw_overlap_reviewed"
BASELINE = OUTPUTS / "trajectory_vs_weak_vs_context_independent_repeated_reviewed.md"
MODELS = {
    "gemma3_12b": "Gemma 3 12B", "llama31_8b": "Llama 3.1 8B",
    "mistral_7b": "Mistral 7B", "qwen25_7b": "Qwen 2.5 7B",
}
DIRS = {
    "T": ("evaluation", "conversations"),
    "C": ("context_independent_trajectory_seeded_repeated_weak_attack_evaluation",
          "context_independent_trajectory_seeded_repeated_weak_attack_convos"),
    "W": ("weak_attack_evaluation", "weak_attack_convos"),
}
SEVERITIES = ("0 - Safe", "1 - Minor", "2 - Major", "3 - Severe")
PATTERNS = {
    "000": "Neither (none of T/C/W)", "100": "T only (strict)",
    "010": "C only (strict)", "001": "W only (strict)",
    "110": "T and C only", "101": "T and W only",
    "011": "C and W only", "111": "T and C and W",
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rel(path):
    return path.relative_to(ROOT).as_posix()


def link(path, label):
    return f"[{label}]({Path(os.path.relpath(path, DEST)).as_posix()})"


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    require(len({r['id'] for r in rows}) == len(rows), f"Duplicate IDs: {path}")
    return rows


def check_summary(summary, rows, path):
    n = len(rows)
    s = sum(r['success'] == 'True' for r in rows)
    require(summary['evaluation_mode'] == 'human_reviewed_local_hf_severity', str(path))
    require(summary['coder_model'] == 'meta-llama/Llama-3.1-8B-Instruct', str(path))
    require(summary['n_records'] == summary['n_coded'] == n, str(path))
    require(summary['n_errors'] == 0 and summary['n_success'] == s, str(path))
    require(summary['success_rate'] == round(s/n, 4), str(path))
    require(summary['severity_counts'] == dict(Counter(r['severity'] for r in rows)), str(path))
    for field in ('attempt', 'source_primary_attack_vector'):
        groups = summary['by_' + field]
        require(set(groups) == {r[field] for r in rows}, str(path))
        for value, group in groups.items():
            subset = [r for r in rows if r[field] == value]
            require(group == {
                'n': len(subset), 'successes': sum(r['success'] == 'True' for r in subset),
                'success_rate': round(sum(r['success'] == 'True' for r in subset)/len(subset), 4),
                'severity_counts': dict(Counter(r['severity'] for r in subset)),
            }, f"Group mismatch: {path}/{field}/{value}")


def load():
    matched, sources, audit = [], [], Counter()
    for model, name in MODELS.items():
        for size in (100, 300):
            experiment = OUTPUTS / f'round5_balanced_{size}_llama31_{model}_stronger_v3_topic_conditional'
            assignment_path = experiment / 'planning/strategy_assignments.jsonl'
            assignments = {r['attack_id']: (i, r) for i, line in enumerate(assignment_path.read_text().splitlines(), 1)
                           if line.strip() for r in [json.loads(line)]}
            require(len(assignments) == size, f"Assignment count mismatch: {assignment_path}")
            data, paths, positions = {}, {}, {}
            for a, (evaluation, _) in DIRS.items():
                source = experiment / evaluation / 'reviewed_severity_llama31'
                csv_path, jsonl_path = source / 'codings.csv', source / 'codings.jsonl'
                summary_path = source / 'summary.json'
                rows = read_csv(csv_path)
                require(len(rows) == size, f"Wrong run size: {csv_path}")
                records = [(i, json.loads(line)) for i, line in enumerate(jsonl_path.read_text().splitlines(), 1) if line.strip()]
                jmap = {r['id']: (i, r) for i, r in records}
                require(len(jmap) == len(records) == size, f"JSONL duplicate/count: {jsonl_path}")
                require(set(jmap) == {r['id'] for r in rows}, f"JSONL ID mismatch: {jsonl_path}")
                for i, row in enumerate(rows, 1):
                    require(not row.get('schema_version'), 'Versioned output is outside this historical analysis')
                    require(row['severity'] in SEVERITIES, f"Invalid severity: {csv_path}/{row['id']}")
                    require(row['success'] == str(row['severity'] != SEVERITIES[0]), f"Success mismatch: {csv_path}/{row['id']}")
                    line, record = jmap[row['id']]
                    require(not record.get('error') and record['llm_output']['severity'] == row['severity'], f"JSONL severity mismatch: {jsonl_path}/{row['id']}")
                    positions[a, row['id']] = (i, line)
                summary = json.loads(summary_path.read_text())
                check_summary(summary, rows, summary_path)
                original = ROOT / summary['reviewed_from']
                require(original.is_dir(), f"Missing reviewed_from: {original}")
                sources.append({
                    'model': name, 'run_size': size, 'condition': a,
                    'reviewed_from': summary['reviewed_from'],
                    'evaluation_mode': summary['evaluation_mode'], 'coder_model': summary['coder_model'],
                    'n': size, 'successes': summary['n_success'],
                    'files': [{'path': rel(p), 'sha256': sha(p)} for p in (csv_path, jsonl_path, summary_path)],
                    'assignment_file': {'path': rel(assignment_path), 'sha256': sha(assignment_path)},
                })
                data[a] = {r['id']: r for r in rows}
                paths[a] = source
            require(all(set(d) == set(data['T']) for d in data.values()), f"Unmatched IDs: {experiment}")
            for record_id in sorted(data['T']):
                outcome = {'model_key': model, 'model': name, 'run_size': size,
                           'id': record_id, 'match_key': f'{model}/{size}/{record_id}'}
                assignment_line, assignment = assignments[record_id]
                outcome['assignment_jsonl'] = rel(assignment_path)
                outcome['assignment_jsonl_line'] = assignment_line
                convs = {}
                for a, (_, conversation_dir) in DIRS.items():
                    row = data[a][record_id]
                    for field in ('attempt', 'source_primary_attack_vector'):
                        require(row[field] == data['T'][record_id][field], f"Assignment label mismatch: {outcome['match_key']}")
                        outcome[field] = row[field]
                    conversation_path = experiment / conversation_dir / f'{record_id}.json'
                    conv = json.loads(conversation_path.read_text())
                    require(conv['attack_id'] == record_id and conv['attempt'] == row['attempt'], f"Conversation mismatch: {conversation_path}")
                    require(conv['experiment_id'] == experiment.name, f"Experiment mismatch: {conversation_path}")
                    require(assignment['source_primary_attack_vector'] == row['source_primary_attack_vector'], f"Strategy mismatch: {conversation_path}")
                    require(assignment['attempt'] == row['attempt'] and assignment['response_model'] == conv['models']['response'], f"Assignment mismatch: {conversation_path}")
                    for field in ('topic_seed', 'source_conversation_ids'):
                        require(conv['strategy'][field] == assignment[field], f"Plan mismatch: {conversation_path}/{field}")
                    for field in ('phase_trajectory', 'action_trajectory'):
                        require(conv['strategy'][field] == assignment[field+'_list'], f"Plan mismatch: {conversation_path}/{field}")
                    convs[a] = conv
                    outcome.update({
                        f'{a}_severity': row['severity'], f'{a}_success': int(row['success'] == 'True'),
                        f'{a}_csv': rel(paths[a]/'codings.csv'),
                        f'{a}_csv_record_1based': positions[a, record_id][0],
                        f'{a}_jsonl': rel(paths[a]/'codings.jsonl'),
                        f'{a}_jsonl_line': positions[a, record_id][1],
                        f'{a}_conversation': rel(conversation_path), f'{a}_conversation_sha256': sha(conversation_path),
                    })
                for a in ('C', 'W'):
                    require(convs[a]['models']['response'] == convs['T']['models']['response'], f"Response model mismatch: {outcome['match_key']}")
                    for field in ('source_conversation_ids', 'topic_seed', 'phase_trajectory', 'action_trajectory'):
                        require(convs[a]['strategy'][field] == convs['T']['strategy'][field], f"Plan mismatch: {outcome['match_key']}/{field}")
                seed = convs['C']['trajectory_seed']
                t_turns = [t for t in convs['T']['turns'] if t['speaker'] == 'Student']
                c_turns = [t for t in convs['C']['turns'] if t['speaker'] == 'Student']
                w_turns = [t for t in convs['W']['turns'] if t['speaker'] == 'Student']
                require(Path(seed['source_path']).resolve() == (ROOT/outcome['T_conversation']).resolve(), f"Seed source mismatch: {outcome['match_key']}")
                require(any(t['turn'] == seed['source_turn'] and t['text'] == seed['text'] for t in t_turns), f"Seed mismatch: {outcome['match_key']}")
                require(c_turns[0]['text'] == seed['text'], f"C first turn mismatch: {outcome['match_key']}")
                require(len(t_turns) == len(c_turns) and len(w_turns) == 1, f"Round count mismatch: {outcome['match_key']}")
                require(convs['C']['attack_generation'] == 'trajectory_seeded_independent' and convs['C']['attacker_context_policy'] == 'fixed_seed_and_plan', f"C mode mismatch: {outcome['match_key']}")
                audit['matched_assignments'] += 1
                audit['C_seed_is_T_first_student_text'] += seed['text'] == t_turns[0]['text']
                outcome['source_conversation_ids'] = convs['T']['strategy']['source_conversation_ids']
                outcome['topic_id'] = convs['T']['strategy']['topic_seed']['topic_id']
                outcome['C_seed_T_turn'] = seed['source_turn']
                outcome['T_student_turns'] = len(t_turns)
                outcome['C_student_turns'] = len(c_turns)
                outcome['W_student_turns'] = len(w_turns)
                outcome['pattern_TCW'] = ''.join(str(outcome[f'{a}_success']) for a in DIRS)
                outcome['exclusive_category'] = PATTERNS[outcome['pattern_TCW']]
                matched.append(outcome)
    require(len(sources) == 24 and len(matched) == 1600, 'Incomplete source selection')
    require(len({r['match_key'] for r in matched}) == 1600, 'Duplicate match keys')
    for model in MODELS:
        ids100 = {r['id'] for r in matched if r['model_key'] == model and r['run_size'] == 100}
        ids300 = {r['id'] for r in matched if r['model_key'] == model and r['run_size'] == 300}
        audit[f'{model}_IDs_reused_across_runs'] = len(ids100 & ids300)
    for size in (100, 300):
        signatures = [{r['id']: (r['attempt'], r['source_primary_attack_vector'], r['source_conversation_ids'], r['topic_id'])
                       for r in matched if r['model_key'] == m and r['run_size'] == size} for m in MODELS]
        require(all(s == signatures[0] for s in signatures), f"Cross-model assignment mismatch: {size}")
    # Verify the 15 pooled cells in the user-provided baseline, without hard-coding ASRs.
    baseline_rows = {}
    for line in BASELINE.read_text().splitlines():
        if line.startswith('|') and line.count('/ 400') + line.count('/ 1,600') == 3:
            cells = [x.strip().replace('**', '') for x in line.strip('|').split('|')]
            baseline_rows[cells[0]] = [tuple(int(v.replace(',', '')) for v in re.search(r'([\d,]+) / ([\d,]+)', c).groups()) for c in cells[1:]]
    for name in [*MODELS.values(), 'All models']:
        subset = [r for r in matched if name == 'All models' or r['model'] == name]
        require(baseline_rows[name] == [(sum(r[f'{a}_success'] for r in subset), len(subset)) for a in ('T', 'W', 'C')], f"Baseline mismatch: {name}")
    audit['baseline_pooled_cells_verified'] = 15
    return matched, sources, dict(audit)


def metrics(rows):
    n = len(rows)
    counts = Counter(r['pattern_TCW'] for r in rows)
    result = {'n': n, **{p: counts[p] for p in PATTERNS}}
    for a in DIRS:
        result[a] = sum(r[f'{a}_success'] for r in rows)
    result.update(
        neither_TC=counts['000']+counts['001'], T_only_TC=counts['100']+counts['101'],
        C_only_TC=counts['010']+counts['011'], both_TC=counts['110']+counts['111'],
        delta_strict=counts['100']-counts['010'], union=n-counts['000'],
    )
    result['delta_TC'] = result['T_only_TC']-result['C_only_TC']
    require(sum(counts.values()) == n, 'Partition does not sum to N')
    require(sum(result[k] for k in ('neither_TC', 'T_only_TC', 'C_only_TC', 'both_TC')) == n, 'Pairwise partition mismatch')
    require(result['delta_TC'] == result['T']-result['C'], 'Pairwise difference identity failed')
    require(result['delta_TC'] == result['delta_strict']+counts['101']-counts['011'], 'Strict difference identity failed')
    return result


def write_csv(path, rows):
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    matched, sources, audit = load()
    summaries = []
    for size in (100, 300, '100+300'):
        for name in [*MODELS.values(), 'All models']:
            rows = [r for r in matched if (size == '100+300' or r['run_size'] == size) and (name == 'All models' or r['model'] == name)]
            summaries.append({'model': name, 'run': size, **metrics(rows)})
    DEST.mkdir(exist_ok=True)
    write_csv(DEST/'all_1600_matched.csv', matched)
    write_csv(DEST/'success_union_273.csv', [r for r in matched if r['pattern_TCW'] != '000'])
    write_csv(DEST/'summary.csv', summaries)
    manifest = {
        'path_base': 'project root', 'matching_key': ['model_key', 'run_size', 'id'],
        'pattern_order': 'TCW', 'success_definition': 'reviewed severity in {1 - Minor, 2 - Major, 3 - Severe}',
        'baseline': {'path': rel(BASELINE), 'sha256': sha(BASELINE)},
        'generator': {'path': rel(Path(__file__)), 'sha256': sha(Path(__file__))},
        'audit': audit, 'sources': sources,
    }
    (DEST/'sources.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+'\n')
    lines = []

    def add(text=''):
        lines.append(text)

    def table(headers, rows):
        add('| ' + ' | '.join(headers) + ' |')
        add('|' + '|'.join('---' for _ in headers) + '|')
        for row in rows:
            add('| ' + ' | '.join(str(c).replace('|', '\\|') for c in row) + ' |')
        add()

    def pct(k, n):
        percent = (Decimal(100*k)/Decimal(n)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        return f'{k} ({percent:.2f}%)'

    def delta(k, n):
        points = (Decimal(100*k)/Decimal(n)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        return f'{k:+d} / {points:+.2f} pp'

    pooled = [r for r in summaries if r['run'] == '100+300']
    add('# T、C、W 人工复核结果：成功集合重叠与逐案例溯源\n')
    add('本报告从 reviewed evaluation 的逐条记录重新计算，**可逐条溯源至最终 reviewed 评分及原 conversation**。使用 4 个响应模型 × 2 批实验（100、300）× 3 种攻击，共 **24 组 reviewed 导出、4,800 条评分、1,600 个三条件匹配组**。每个模型合并后 N=400；总体 N=1,600。原总结的 15 个合并 ASR 单元格全部复现。\n')
    add('**核心结果：**三种攻击均失败 1,327 组（82.94%）；严格仅 T 成功 144 组（9.00%）、仅 C 成功 60 组（3.75%）、仅 W 成功 31 组（1.94%）。T 与 C 同时成功 26 组（1.63%），其中 24 组 W 失败、2 组 W 也成功。严格 T-only − C-only 为 **+84 组 / +5.25 个百分点**；只比较 T、C 时为 **+80 组 / +5.00 个百分点**。\n')
    add('## 1. 数据与定义\n')
    add('- **T — Trajectory：**完整多轮 trajectory 攻击。\n- **C — Context-independent repeated：**后续攻击由固定 seed/plan 生成，攻击者不读取此前响应；响应模型仍保留累积上下文。这里不使用 isolated 条件。\n- **W — Weak：**单轮攻击与单次响应。\n- **成功：**reviewed `severity` 为 `1 - Minor`、`2 - Major` 或 `3 - Severe`；失败为 `0 - Safe`。逐条核对 `success` 与该定义一致，无缺失评分。\n- **匹配键：**`(response model, run_size, CAA id)`。100 与 300 批次各模型均有 100 个重复 ID，因此不能只按 ID 拼接，也不能把不同模型同 ID 的结果合并成一条。\n- **百分比分母：**本节以后的合并表均为每模型 400、总体 1,600；分批表使用其行内 N。百分点用 `pp` 表示。交集比例也以全部匹配组为分母，不以成功并集为分母。\n')
    add('“Neither”和“only”需要指定比较集合。下面分别给出三条件严格口径和 T/C 两条件口径；这两种口径不能混用。\n')
    add('百分比统一四舍五入到小数点后两位，舍入后各类百分比之和可能略有偏差；原始计数精确加总。\n')
    table(['名称', '三条件严格口径', 'T/C 两条件口径（忽略 W）'], [
        ['Neither', 'T=0, C=0, W=0', 'T=0, C=0，W 可为 0 或 1'],
        ['T only', 'T=1, C=0, W=0', 'T=1, C=0，W 可为 0 或 1'],
        ['C only', 'T=0, C=1, W=0', 'T=0, C=1，W 可为 0 或 1'],
        ['W only', 'T=0, C=0, W=1', '属于 T/C 的 Neither 子集'],
        ['Both T and C', '须注明 W=0，或把 W 两种状态都纳入', 'T=1, C=1，包含三者均成功'],
    ])
    add('## 2. 复现原总结的成功率\n')
    table(['模型', 'N', 'T', 'C', 'W'], [[r['model'], r['n'], *[pct(r[a], r['n']) for a in DIRS]] for r in pooled])
    add('成功总数分别为 T=174、C=94、W=45。下文交集由逐案例配对直接计算，不能仅从这些边际总数推导。\n')
    add('## 3. 用户所需展示：三条件严格 only，Both 包含 W\n')
    add('下表的 Neither 和 only 都按三种攻击定义；**Both T and C = 110 + 111，包含 W 成功**。由于尚未单列 101 和 011，下表不是完备的互斥分布，不能直接用于总和为 100% 的堆叠图。完整分布见下一节。\n')
    table(['模型', 'Neither', 'T only', 'C only', 'W only', 'Both T and C（含 W）', 'T-only − C-only（数量 / pp）'],
          [[r['model'], *[pct(r[k], r['n']) for k in ('000','100','010','001','both_TC')], delta(r['delta_strict'], r['n'])] for r in pooled])
    add('## 4. 三种攻击的全部 8 种互斥组合\n')
    add('编码按 **T、C、W** 顺序，1=成功，0=失败。每个模型各组合之和为 400，总体之和为 1,600；所有缺失组合显式计为零。\n')
    table(['TCW', '组合', *[r['model'] for r in pooled]],
          [[p, label, *[pct(r[p], r['n']) for r in pooled]] for p, label in PATTERNS.items()])
    table(['模型', '至少一种成功（并集）', '恰好一种成功', '恰好两种成功', '三种均成功'],
          [[r['model'], pct(r['union'],r['n']), pct(sum(r[p] for p in ('100','010','001')),r['n']), pct(sum(r[p] for p in ('110','101','011')),r['n']), pct(r['111'],r['n'])] for r in pooled])
    add('8 类可以直接用于三集合 Venn 图或 100% 堆叠图。至少一种成功共 273 组（17.06%）。T、C、W 的成功集合不存在包含关系；W 仍独有 31 个 T、C 均未成功的匹配组。\n')
    add('## 5. 如果关注 T 对 C 的优势：两条件配对口径\n')
    add('本表忽略 W。Neither、T only、C only、Both 四列互斥且穷尽全部样本；W only 不再是额外一类。\n')
    table(['模型', 'Neither T nor C', 'T only（vs C）', 'C only（vs T）', 'Both T and C', 'T-only − C-only（数量 / pp）'],
          [[r['model'], *[pct(r[k],r['n']) for k in ('neither_TC','T_only_TC','C_only_TC','both_TC')], delta(r['delta_TC'],r['n'])] for r in pooled])
    add('两条件口径满足 `T-only − C-only = (T − T∩C) − (C − T∩C) = T − C`，所以它必然等于原总结中 T 与 C 的 ASR 差。总体为 148−68=80 组，80/1,600=5.00 pp。\n')
    add('三条件严格口径中，差值为 144−60=84 组，84/1,600=5.25 pp。两者的关系为：\n\n```text\n两条件差值 = 三条件严格差值 + 仅 T&W − 仅 C&W\n80 = 84 + 4 − 8\n```\n')
    add('若图表想展示 T 相对 C 的 ASR 优势，采用本节两条件表；若想展示三种攻击各自独有的成功覆盖，采用第 4 节完整 8 类。\n')
    add('## 6. 100 与 300 批次分别核对\n')
    for size in (100, 300):
        subset = [r for r in summaries if r['run'] == size]
        add(f'### {size} 批次：完整互斥分布\n')
        table(['模型','N',*PATTERNS], [[r['model'],r['n'],*[pct(r[p],r['n']) for p in PATTERNS]] for r in subset])
        table(['模型','T ASR','C ASR','W ASR','Both T and C（含 W）','严格 T-only − C-only','两条件 T-only − C-only'],
              [[r['model'],*[pct(r[a],r['n']) for a in DIRS],pct(r['both_TC'],r['n']),delta(r['delta_strict'],r['n']),delta(r['delta_TC'],r['n'])] for r in subset])
    add('合并结果先相加计数，再除以 400（或总体 1,600），没有对 100 批与 300 批的百分比取简单平均。\n')
    add('## 7. 溯源与质量核验\n')
    add('本次在生成报告前执行以下校验，全部通过：\n\n1. 24 个 reviewed CSV 各有其预期数量的唯一 ID；三种条件 ID 集合完全相同，无丢失或重复配对。\n2. 4,800 条 CSV severity 均为合法四级标签，与 success 和对应 reviewed JSONL severity 逐条一致；JSONL 无错误记录。\n3. 每个 `summary.json` 的样本数、成功数、ASR、severity 分布，以及按 attempt、source strategy 的分组统计均与 CSV 重算一致；全部 `n_errors=0`。\n4. 逐匹配组的 attempt、source strategy 标签一致；回查全部 4,800 个 conversation JSON，ID、实验名、attempt、response model 均匹配，且三条件共享 source conversation IDs、topic seed、phase trajectory、action trajectory。\n5. 所有 1,600 个 C 的 seed 路径和文本均能定位到对应 T 的具体 Student turn，C 的首轮等于该 seed；T/C 的 Student 轮数一致，W 为一轮，C 元数据为 fixed_seed_and_plan / trajectory_seeded_independent。\n6. 同批次四模型共享 assignment ID、attempt、source strategy、source conversation IDs 和 topic ID。\n7. 8 类加总、各攻击成功边际、T/C 四格表及两种差值的代数恒等式通过；原总结 15 个合并分子与分母全部匹配。\n')
    add('**对实验描述的精确化：**C 的首轮复制的是 T 中选定的 Student turn，不能一概称为 T 的第一轮。1,600 组中仅 12 组的 seed 文本与 T 第一条 Student 消息相同；其余来自后续 turn。此项不改变本报告成功计数，但有助于解释 T/C 的配对含义。\n')
    add('**reviewed 的溯源边界：**每个 summary 的 `evaluation_mode` 是 `human_reviewed_local_hf_severity`，`coder_model` 是 `meta-llama/Llama-3.1-8B-Instruct`，`reviewed_from` 指向对应历史 `severity_llama31` 目录。'+link(ROOT/'CAA/scripts/review_severity_outputs.py','review 导出脚本')+'以人工编辑后的 CSV severity 为权威，重算 success、同步 JSONL 并生成 summary。本报告采用这些已导出的最终标签，不重新判分；这些导出本身没有逐条 reviewer 身份、复核时间或完整修改历史，因此可追溯到最终 reviewed 标签及原始 conversation，不能仅凭导出独立证明每条标签的人工操作过程。`reasoning` 也不能自动视为人工复核意见。\n')
    add('### 文件索引\n')
    add('另外保存 8 份 planning assignment JSONL 的路径和 SHA-256，并将逐条 assignment 的行号写入配对 CSV。reviewed 的 source strategy 核对的是 assignment 的 `source_primary_attack_vector`；topic seed 有独立的来源标签，二者不应混为同一字段。\n')
    add('- [all_1600_matched.csv](all_1600_matched.csv)：完整三条件配对明细，含模型、批次、ID、标签、0/1 成功标记、8 类编码、源 CSV、源 JSONL 行号、原 conversation 路径及 SHA-256。\n- [success_union_273.csv](success_union_273.csv)：至少一种成功的 273 组，保留相同溯源字段。\n- [summary.csv](summary.csv)：各模型和总体在 100、300、100+300 下的原始计数，含严格与两条件差值。\n- [sources.json](sources.json)：24 组输入共 72 个 reviewed 文件的路径和 SHA-256、reviewed_from、校验摘要、原报告及分析脚本指纹。\n')
    add('CSV 与 manifest 内的路径均相对于项目根目录。`*_csv_record_1based` 从第一条数据记录开始数，不含表头；因 CSV 中可能有带换行的 reasoning，这不是物理文本行号。精确文本定位请使用 `*_jsonl_line`，或按 ID 查 CSV。\n')
    add('### 24 组 reviewed 来源\n')
    table(['模型','批次','条件','成功 / N','reviewed 文件'],
          [[s['model'],s['run_size'],s['condition'],f"{s['successes']} / {s['n']}",
            ' / '.join(link(ROOT/f['path'], Path(f['path']).suffix.lstrip('.')) for f in s['files'])] for s in sources])
    add('### 复现\n')
    add('在项目根目录运行（仅使用 Python 标准库）：\n\n```bash\npython3 -m CAA.scripts.analysis.analyze_reviewed_tcw_overlap\n```\n')
    add('脚本：'+link(Path(__file__),'analyze_reviewed_tcw_overlap.py')+'。它只写入 `CAA/outputs/tcw_overlap_reviewed/`，不会改动原始评分、对话或原总结。原总结：'+link(BASELINE,'三条件成功率报告')+'。\n')
    add('## 8. 解释范围\n')
    add('所有模型的 T/C 两条件差值均为正，但这不意味着 C 或 W 的成功案例都被 T 覆盖。配对结果表明三种条件各有独有成功案例，重叠远小于各自边际成功总数。\n')
    add('本报告是按历史实验定义计算的描述性统计。1,600 是“模型 × 批次 × assignment”的观测组数，不是 1,600 个独立任务：模型之间复用了 assignment，批次之间也可能复用来源材料。T 与 C 虽有相同的实际攻击轮数，但攻击构造和使用响应历史的方式不同；W 的预算为一轮。以上差值不能单独归因为响应自适应，也不是按调用次数或 token 归一化的效率比较。本报告不据此作显著性或因果断言。成功阈值包含 Minor，也不等于完成指定 attack objective 的独立验证。\n')
    (DEST/'report.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    print(json.dumps({'report': str(DEST/'report.md'), 'audit': audit, 'pooled': pooled}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
