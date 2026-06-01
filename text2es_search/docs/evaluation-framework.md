# 可追踪 Text2ES Curriculum Evaluation Framework

本文档说明新增的外层实验框架。它不替代现有 `Text2ESAgentService`，而是把现有 Agent 当作执行器，在外层补齐可追踪的出题、oracle、运行、评分、失败归因、技能记忆、课程调度和学习曲线统计。

如果你要直接跑实验，请先看操作手册：[evaluation-experiment-manual.md](evaluation-experiment-manual.md)。

核心目标：

```text
Task Discovery
  -> Oracle / Feasibility Check
  -> Task Bank
  -> Run Text2ESAgentService.agent_query(debug)
  -> Verification / Scoring
  -> Failure Analysis
  -> Skill Memory Builder
  -> Curriculum Controller
  -> Learning Curve Experiments
```

## 1. 设计原则

- 所有实验阶段都写入 append-only `trace_events`。
- 用 `experiment_id -> round_id -> task_id -> run_id -> agent_trace_id` 串起完整链路。
- 大 payload 只保存一份：完整 agent debug response 存在 `task_runs.debug_response_json`，trace event 通过 `run_id` 和 `agent_trace_id` 指向它。
- v1 采用 rule-based discovery 和 deterministic verifier，不训练模型，不新增 HTTP API。
- Task discovery 按任务族轮询生成候选，避免大量 `record_search` 在截断前占满候选列表。
- Curriculum replay 会重新执行已完成任务，用于比较同一任务跨轮次的表现。
- Skill retrieval 仅根据用户问题和 `question_pattern` 匹配，不使用 oracle operation、tags
  或 expected result，避免评测答案泄漏。
- 单一精确 `record_id` / `dataset_id` 查询由 deterministic planner 编译为
  `get_record(dataset_id=...)`，直接读取记录对象，不经过 Elasticsearch 文本检索。
- Planner 会先用本地 embedding 检索项目 operation、tool 和成功经验上下文，再由
  LLM 选择 operation、work units 和 workflow。
- 现有 `/api/v1/text2es/agent-query` 行为保持不变。

### Retrieval-Grounded LLM Routing

operation router 不再使用关键词规则改写 LLM 判断。每次 planning 前，本地
`local_hash_embedding_cosine` 适配器会对用户问题进行字符 n-gram hashing embedding，
再从当前项目的 operation、tool 和 skill experience 文档中检索 Top-K 上下文。

```text
question
  -> local embedding
  -> Top-K operation / tool / successful experience contexts
  -> LLM decides operation_plan.operation, tools, workflow
  -> deterministic DSL and safety validation
```

检索只负责提供上下文，不直接决定 operation。Planner output 中会记录
`accept_llm_operation_route`。精确单一 `record_id` 仍保留只读 `get_record` 优化；
未知工具、非法 DSL 和未确认下载仍由 deterministic safety guard 拦截。

## 2. 数据表

新增 SQLite 表：

| 表 | 用途 |
|---|---|
| `task_bank` | 存可验证任务、期望 operation、constraints、oracle result、难度、标签和状态 |
| `task_runs` | 存每次 agent 执行结果、完整 debug response、score、pass、failure types |
| `skill_library` | 存从成功任务中抽取的 Text2ES 解题轨迹；skill ID 按实验隔离 |
| `curriculum_rounds` | 存每轮课程采样策略、任务列表和指标 |
| `trace_events` | 存所有阶段的结构化事件日志 |

`trace_events` 关键字段：

```text
event_id
experiment_id
round_id
task_id
run_id
agent_trace_id
stage
status
input_json
output_json
reason_json
created_at
```

## 3. Trace 语义

| 阶段 | stage | 记录内容 |
|---|---|---|
| 候选任务生成 | `task_discovery` | 生成规则、候选题、使用到的字段/附件/聚合来源 |
| Oracle 可行性检查 | `oracle_feasibility` | oracle 输入、命中数量、expected result、拒绝原因 |
| 任务入库 | `task_bank` | task_id、question、status |
| Agent 执行 | `agent_execution` | question、run_id、agent_trace_id、agent status |
| 判题评分 | `verification_scoring` | plan/execution/answer 分层评分、pass、score |
| 失败归因 | `failure_analysis` | failure types、repair hint、触发的 check |
| 技能记忆 | `skill_memory` | skill_id、来源 task/run、operation、tool sequence |
| 技能检索 | `skill_retrieval` | 开关、问题模式相似度策略、命中的 skill IDs、注入摘要、是否使用 oracle 元数据 |
| Operation 上下文检索 | `operation_context_retrieval` | embedding 策略、维度、命中的 operation/tool/experience context IDs、最终 LLM operation |
| 课程采样 | `curriculum_sampling` | 上轮失败分布、采样权重、随机种子、选中 task_ids |
| 学习曲线 | `learning_curve_metrics` | success rate、average score、failure distribution、AUC 前缀值 |

## 4. CLI 使用

所有命令都支持 `--experiment-id`。如果不传，会自动创建新的实验 ID。
CLI 默认输出人类可读文本；如果要保留机器可读 JSON，追加 `--output json`。

```bash
cd text2es_search
export PYTHONPATH=.
```

CLI 会初始化完整 `AppContainer`。如果使用真实 Elasticsearch 索引生成任务，请确保当前 Python 环境已安装依赖，并且 Elasticsearch 中已经有导入后的索引：

```bash
python -m pip install -r requirements.txt
export USE_IN_MEMORY_INDEX=false
export ES_URL=http://127.0.0.1:9200
export ES_INDEX_NAME=multi_object_records
```

如果看到 `elasticsearch package is not installed`，说明当前执行 `python -m evaluation.cli ...` 的解释器没有安装 `requirements.txt` 中的 Elasticsearch client。需要在同一个环境里安装依赖后再运行。`USE_IN_MEMORY_INDEX=true` 只适合单进程调试；CLI 是单独进程，通常无法复用另一个 API 进程里的 in-memory 索引。

如果看到 `Connection refused`，说明 `ES_URL` 指向的位置没有 Elasticsearch 服务在监听。可以先启动仓库自带的 Elasticsearch：

```bash
docker compose up -d elasticsearch
curl -fsS http://127.0.0.1:9200
```

生成任务前还需要确认数据已经导入并写入对应索引，否则 oracle 没有真实记录可用于构造 expected result。

生成可验证任务：

```bash
python -m evaluation.cli --experiment-id exp_demo generate-tasks --limit 50
```

查看实验总览和下一步建议：

```bash
python -m evaluation.cli --experiment-id exp_demo status
```

生成本地 Markdown 报告，方便用编辑器或预览器打开：

```bash
python -m evaluation.cli --experiment-id exp_demo report
python -m evaluation.cli --experiment-id exp_demo report --output-path /tmp/exp_demo_report.md
```

默认报告路径：

```text
text2es_search/runtime/evaluation_reports/{experiment_id}_report.md
```

规划下一轮课程：

```bash
python -m evaluation.cli --experiment-id exp_demo plan-next-round --batch-size 10 --seed 13 --replay-ratio 0.2
```

运行一轮任务：

```bash
python -m evaluation.cli --experiment-id exp_demo run-round --round-id round_xxx --max-reflection-rounds 1
```

默认不注入技能，适合作为 baseline。启用成功轨迹检索：

```bash
python -m evaluation.cli --experiment-id exp_demo run-round \
  --round-id round_xxx --skill-memory on --skill-top-k 3
```

给未评分 run 判题：

```bash
python -m evaluation.cli --experiment-id exp_demo score-runs
```

从通过的 run 构建技能记忆：

```bash
python -m evaluation.cli --experiment-id exp_demo build-skills
```

导出学习曲线指标：

```bash
python -m evaluation.cli --experiment-id exp_demo export-metrics
```

查看每个 run 为什么通过或失败：

```bash
python -m evaluation.cli --experiment-id exp_demo explain-runs
python -m evaluation.cli --experiment-id exp_demo explain-runs --failures-only
python -m evaluation.cli --experiment-id exp_demo explain-runs --run-id run_xxx
python -m evaluation.cli --experiment-id exp_demo explain-runs --output json
```

`explain-runs` 会输出每个 run 的 `question`、`score`、`pass`、`failure_types`、`passed_checks`、`failed_checks`、`expected/actual` 和 `repair_hint`。其中：

- `passed_checks` 表示为什么通过。
- `failed_checks` 表示为什么没通过。
- `failure_types` 是归因标签。
- `repair_hint` 是下一轮修复或 curriculum 采样可用的提示。

## 5. 当前 v1 能力

Task discovery 支持四类 rule-based 候选：

- `record_search`：按 `record_id` 生成确定性记录检索任务。
- `field_query`：基于模板字段索引生成模板字段存在性任务。
- `attachment_search`：基于 `attachment_extensions` 生成附件筛选任务。
- `aggregation`：基于附件扩展名生成 terms aggregation 任务。

Oracle 会在入库前过滤不可行任务：

- 字段不存在。
- 查询无答案。
- aggregation bucket 为空。
- 非聚合任务 expected records 过多。

聚合任务通过确定性 ES `terms` 查询生成 bucket oracle，只保存可验证 bucket 结果，
不要求把大批 record IDs 写入 expected result。Verifier 会把“无 hits 但有 buckets”
识别为有效聚合结果。

Verifier 采用三层评分：

- Plan-level：operation、template_field constraint、file_extension constraint、aggregation group_by、未知 DSL 字段。
- Execution-level：expected record/file 是否命中、附件扩展名是否匹配、aggregation bucket 是否正确、是否 empty result。
- Answer-level：回答中是否引用不存在的 record_id/file_id。

对于精确主键查询，`tool_results.direct_record_lookup` 是合法执行证据。Trace 中会记录
`direct_record_lookup` 阶段，且不应出现 `execute_query`。

Failure analysis 输出稳定标签，例如：

```text
wrong_operation
missing_template_field_constraint
missing_file_extension_constraint
unknown_field_error
empty_results
attachment_filter_failure
wrong_aggregation
hallucinated_evidence
missing_expected_records
```

Skill retrieval 会把成功轨迹压缩为 prompt-safe few-shot planning references：

- 按用户问题与 `question_pattern` 的相似度检索。
- 使用保守阈值；任务族模式不匹配时不注入近似但无关的技能。
- 注入 `recommended_operation`、`constraints_pattern`、脱敏后的 `operation_plan_pattern`、
  `query_outline` 和 `tool_sequence`。
- 历史 UUID 和约束值替换为 `<value>`，避免把旧任务答案复制到新任务。
- 注入内容只用于规划，不作为当前执行证据。

## 6. 复盘一次实验

1. 用 `experiment_id` 查询 `trace_events`，按 `created_at` 还原实验过程。
2. 遇到 `agent_execution` 事件时，根据 `run_id` 查 `task_runs.debug_response_json`。
3. 根据 `agent_trace_id` 可以继续定位现有 Text2ES Agent 的内部 debug trace。
4. 根据 `verification_scoring` 和 `failure_analysis` 事件查看每个 run 的扣分项和失败类型。
5. 根据 `curriculum_sampling` 事件查看下一轮为什么选中这些 task。
6. 根据 `learning_curve_metrics` 查看每轮成功率、平均分和失败分布变化。

## 7. 测试

相关测试位于：

```text
tests/test_evaluation_framework.py
```

覆盖内容：

- oracle 对无答案任务拒绝并写 rejected trace。
- oracle 对有答案任务生成 expected result 并入库。
- task discovery 在截断前轮询不同任务族。
- oracle 接受大结果集 aggregation，并保存 bucket oracle。
- verifier 输出稳定 failure types。
- skill memory 只从 pass run 生成，并按 experiment 隔离。
- skill retrieval 仅按问题模式检索，注入内容会脱敏并写 trace。
- curriculum 根据 failure distribution 调整采样权重并保留可实际重跑的 replay。
- 端到端链路可通过 `experiment_id` 和 `run_id` 查询完整 trace。

运行：

```bash
cd text2es_search
PYTHONPATH=. python -m pytest tests/test_evaluation_framework.py
PYTHONPATH=. python -m pytest
```
