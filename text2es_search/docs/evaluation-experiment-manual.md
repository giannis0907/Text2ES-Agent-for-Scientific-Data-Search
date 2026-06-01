# Text2ES Curriculum Evaluation 实验手册

本文档是一份可执行实验手册，用于从零跑通一次可追踪的 Text2ES Curriculum Evaluation 实验，并生成本地报告。

## 1. 实验目标

验证当前 Text2ES Agent 在真实科学数据 Elasticsearch 索引上的表现，并观察：

- 自动生成的任务是否有 oracle 标准答案。
- Agent 在每轮 curriculum 中的成功率和平均分。
- 失败主要集中在哪些类型。
- 成功轨迹是否能沉淀为 skill memory。
- 下一轮 curriculum 是否根据失败分布调整采样。

## 2. 环境准备

进入项目目录：

```bash
cd /Users/giannis/Text2ES/text2es_search
conda activate ObjectSearch
export PYTHONPATH=.
```

安装依赖：

```bash
python -m pip install -r requirements.txt
```

启动 Elasticsearch：

```bash
docker compose up -d elasticsearch
curl -fsS http://127.0.0.1:9200
```

设置索引环境变量：

```bash
export USE_IN_MEMORY_INDEX=false
export ES_URL=http://127.0.0.1:9200
export ES_INDEX_NAME=multi_object_records
```

确认索引存在并有数据：

```bash
curl -fsS "http://127.0.0.1:9200/_cat/indices?v"
curl -fsS "http://127.0.0.1:9200/multi_object_records/_count"
```

如果索引不存在或 count 为 0，先启动 API 并导入数据：

```bash
export OBJECT_STORAGE_BACKEND=localfs
python .
```

另开终端执行：

```bash
curl -X POST http://127.0.0.1:8001/api/v1/import \
  -H "Content-Type: application/json" \
  -d '{"recreate_index": true}'
```

## 3. 配置 LLM

`run-round` 会调用 `Text2ESAgentService.agent_query(response_mode="debug")`，因此需要配置 LLM：

```bash
export LLM_API_KEY=...
export LLM_BASE_URL=https://api.deepseek.com
export LLM_MODEL=deepseek-v4-flash
export LLM_RESPONSE_FORMAT=auto
```

如果只想验证 `generate-tasks`、`plan-next-round`、`status`、`report`，可以暂时不配置 LLM。

## 4. 创建实验 ID

建议为每次实验设一个稳定 ID：

```bash
export EXP_ID=exp_demo
```

后续命令统一使用：

```bash
--experiment-id $EXP_ID
```

## 5. 生成任务

从真实 ES 索引中生成候选任务，并通过 oracle feasibility check 后写入 `task_bank`：

```bash
python -m evaluation.cli --experiment-id $EXP_ID generate-tasks --limit 20
```

检查状态：

```bash
python -m evaluation.cli --experiment-id $EXP_ID status
```

成功时应看到任务数量增加，例如：

```text
Tasks: 20 total
Trace stages: task_discovery=20, oracle_feasibility=20, task_bank=20
```

`task_discovery` 和 `oracle_feasibility` 数量可能大于最终入库数量，因为候选任务会按
`record_search`、`attachment_search`、`aggregation`、`field_query` 任务族轮询生成，
无答案或结果集异常的候选只写 rejected trace，不进入 `task_bank`。

建议确认 task bank 至少覆盖当前数据可支持的多个 operation：

```bash
sqlite3 /Users/giannis/Text2ES/runtime/state.sqlite3 \
"SELECT expected_operation, COUNT(*) FROM task_bank WHERE experiment_id='$EXP_ID' GROUP BY expected_operation;"
```

## 6. 规划第一轮课程

冷启动时还没有失败分布，第一轮会近似均匀采样：

```bash
python -m evaluation.cli --experiment-id $EXP_ID plan-next-round --batch-size 5
```

记录输出中的 `round_id`：

```bash
export ROUND_ID=round_xxx
```

## 7. 运行 Agent

执行本轮任务，保存完整 debug response 到 `task_runs.debug_response_json`：

```bash
python -m evaluation.cli --experiment-id $EXP_ID run-round --round-id $ROUND_ID
```

默认 `--skill-memory off`，适合跑 baseline。构建技能库后，可以开启轨迹记忆检索：

```bash
python -m evaluation.cli --experiment-id $EXP_ID run-round \
  --round-id $ROUND_ID --skill-memory on --skill-top-k 3
```

启用后，每道题会新增 `skill_retrieval` trace。检索只使用用户问题和 skill
`question_pattern`，不会读取 task 的 expected operation、tags 或 expected result。

如果题目只要求按一个精确 `record_id` / `dataset_id` 取记录，deterministic planner
会直接执行只读工具 `get_record(dataset_id=...)`，不再生成 ES 文本检索。可以在
`task_runs.debug_response_json.execution_trace` 中确认出现 `direct_record_lookup`，
且没有 `execute_query`。

Planner 会先使用本地 embedding 从项目 operation、tool 和成功 skill experience
中检索 Top-K 上下文，再由 LLM 判断 operation、tools 和 workflow。检索器不会用
关键词规则覆盖 LLM route。可以在本地报告、`trace_events` 的
`operation_context_retrieval` stage 或
`task_runs.debug_response_json.plan_candidates[].operation_context_retrieval`
中查看命中的 context IDs；最终 route 记录在 planner action
`accept_llm_operation_route` 中。

如果 LLM 配置有误，先修正环境变量后重新执行本命令。

## 8. 判题评分

对未评分 run 进行 deterministic verifier 评分：

```bash
python -m evaluation.cli --experiment-id $EXP_ID score-runs
```

如果修改了 verifier 规则，需要重评已有 run：

```bash
python -m evaluation.cli --experiment-id $EXP_ID score-runs --all
```

## 9. 查看通过与失败原因

查看实验总览：

```bash
python -m evaluation.cli --experiment-id $EXP_ID status
```

只看失败 run：

```bash
python -m evaluation.cli --experiment-id $EXP_ID explain-runs --failures-only
```

查看单个 run：

```bash
python -m evaluation.cli --experiment-id $EXP_ID explain-runs --run-id run_xxx
```

重点看这些字段：

| 字段 | 含义 |
|---|---|
| `score` | 加权总分 |
| `pass` | 是否通过 |
| `passed_checks` | 为什么通过 |
| `failed_checks` | 为什么没通过 |
| `failure_types` | 错误归因标签 |
| `repair_hint` | 修复提示 |
| `agent_trace_id` | 对应 Text2ES Agent debug trace |

## 10. 构建技能记忆

只从通过的 run 抽取成功轨迹：

```bash
python -m evaluation.cli --experiment-id $EXP_ID build-skills
```

查看技能库：

```bash
sqlite3 /Users/giannis/Text2ES/runtime/state.sqlite3 \
"SELECT skill_id, skill_name, operation, example_task_ids_json FROM skill_library WHERE experiment_id='$EXP_ID';"
```

## 11. 导出指标

```bash
python -m evaluation.cli --experiment-id $EXP_ID export-metrics
```

关注：

- `success_rate`
- `average_score`
- `failure_distribution`
- `success_rate_auc_prefix`
- `skills`

## 12. 生成本地报告

生成 Markdown 报告：

```bash
python -m evaluation.cli --experiment-id $EXP_ID report
```

默认路径：

```text
/Users/giannis/Text2ES/text2es_search/runtime/evaluation_reports/{experiment_id}_report.md
```

也可以指定到项目 runtime 目录：

```bash
python -m evaluation.cli --experiment-id $EXP_ID report \
  --output-path /Users/giannis/Text2ES/runtime/evaluation_reports/${EXP_ID}_report.md
```

打开报告：

```bash
open /Users/giannis/Text2ES/runtime/evaluation_reports/${EXP_ID}_report.md
```

报告包含：

- Summary
- Suggested Next Commands
- Rounds
- Run Explanations
- Task Bank
- Skill Library

## 13. 进入下一轮 Curriculum

评分后再规划下一轮：

```bash
python -m evaluation.cli --experiment-id $EXP_ID plan-next-round --batch-size 5
```

这时输出中的 `failure_distribution` 不应再是空对象；系统会根据失败类型提高相关任务的采样权重，并保留一部分 replay 任务。
replay 任务即使已经是 `completed` 状态，也会在新一轮中重新执行，用于比较同一任务跨轮次表现。

继续执行：

```bash
export ROUND_ID=round_next
python -m evaluation.cli --experiment-id $EXP_ID run-round \
  --round-id $ROUND_ID --skill-memory on --skill-top-k 3
python -m evaluation.cli --experiment-id $EXP_ID score-runs
python -m evaluation.cli --experiment-id $EXP_ID build-skills
python -m evaluation.cli --experiment-id $EXP_ID export-metrics
python -m evaluation.cli --experiment-id $EXP_ID report \
  --output-path /Users/giannis/Text2ES/runtime/evaluation_reports/${EXP_ID}_report.md
```

## 14. 直接查数据库

数据库路径：

```text
/Users/giannis/Text2ES/runtime/state.sqlite3
```

任务：

```sql
SELECT task_id, expected_operation, difficulty, status, question
FROM task_bank
WHERE experiment_id = 'exp_demo'
ORDER BY created_at;
```

运行结果：

```sql
SELECT run_id, task_id, round_id, score, pass, failure_types_json
FROM task_runs
WHERE experiment_id = 'exp_demo'
ORDER BY created_at;
```

Trace：

```sql
SELECT stage, status, task_id, run_id, agent_trace_id, created_at
FROM trace_events
WHERE experiment_id = 'exp_demo'
ORDER BY created_at;
```

技能：

```sql
SELECT skill_id, skill_name, operation, example_task_ids_json
FROM skill_library
WHERE experiment_id = 'exp_demo';
```

技能检索 trace：

```sql
SELECT round_id, task_id, status, output_json, reason_json
FROM trace_events
WHERE experiment_id = 'exp_demo' AND stage = 'skill_retrieval'
ORDER BY created_at;
```

## 15. Baseline / Skill Memory A/B

为了比较轨迹记忆的收益，建议在同一 task bank 上建立两轮 replay：

```bash
# baseline
python -m evaluation.cli --experiment-id $EXP_ID plan-next-round --batch-size 5 --replay-ratio 1
export ROUND_ID=round_baseline
python -m evaluation.cli --experiment-id $EXP_ID run-round \
  --round-id $ROUND_ID --skill-memory off --agent-version baseline

# 构建技能后再规划 replay
python -m evaluation.cli --experiment-id $EXP_ID score-runs
python -m evaluation.cli --experiment-id $EXP_ID build-skills
python -m evaluation.cli --experiment-id $EXP_ID plan-next-round --batch-size 5 --replay-ratio 1
export ROUND_ID=round_skill_memory
python -m evaluation.cli --experiment-id $EXP_ID run-round \
  --round-id $ROUND_ID --skill-memory on --skill-top-k 3 --agent-version skill-memory
```

随后执行 `score-runs`、`export-metrics` 和 `report`，比较 replay task 的 pass、score
和 failure types。报告中的每个 run 会显示实际命中的 skill IDs。

## 16. 常见问题

### `elasticsearch package is not installed`

当前 Python 环境没有安装依赖：

```bash
python -m pip install -r requirements.txt
```

### `Connection refused`

Elasticsearch 没启动，或 `ES_URL` 指错：

```bash
docker compose up -d elasticsearch
curl -fsS http://127.0.0.1:9200
```

### `Connection reset by peer`

通常是 Elasticsearch 刚启动还没完全 ready。等待几秒后重试：

```bash
curl -fsS http://127.0.0.1:9200/_cluster/health
```

### `generate-tasks` 生成 0 个任务

常见原因：

- ES 索引为空。
- `ES_INDEX_NAME` 配错。
- 导入数据还没完成。
- 当前 task discovery rule 暂时没有找到满足 oracle 的候选。

### `run-round` 失败

常见原因：

- 没有配置 `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL`。
- LLM 服务不可用。
- 任务已经不是 `pending` 状态。

## 16. 建议实验记录

每次实验建议记录：

```text
experiment_id
代码版本 / git commit
ES_INDEX_NAME
数据导入时间
LLM_MODEL
每轮 batch_size
每轮 success_rate
每轮 failure_distribution
生成的 report 路径
```
