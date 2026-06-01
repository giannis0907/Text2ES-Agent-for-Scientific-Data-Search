可以把它理解成：**现有项目已经是“做题的人”，你要实现的是“出题、判题、记录成长曲线、沉淀技能”的外层实验系统。**

**现有项目已经有的东西**

| 能力 | 代码里已有吗 | 位置 |
|---|---:|---|
| Text2ES Agent 主状态机 | 有 | [text2es_agent_service.py](/Users/giannis/Text2ES/text2es_search/service/text2es_agent_service.py:46) |
| `agent_query` 执行完整问答 | 有 | [text2es_agent_service.py](/Users/giannis/Text2ES/text2es_search/service/text2es_agent_service.py:121) |
| LLM planning + deterministic planner | 有 | [planner.py](/Users/giannis/Text2ES/text2es_search/service/text2es_agent/planner.py:22) |
| schema context / template index / scope catalog | 有 | [architecture.md](/Users/giannis/Text2ES/text2es_search/docs/architecture.md:39) |
| 附件检索、下载确认、aggregation | 有 | [architecture.md](/Users/giannis/Text2ES/text2es_search/docs/architecture.md:63) |
| debug response / trace | 有 | [text2es_agent_service.py](/Users/giannis/Text2ES/text2es_search/service/text2es_agent_service.py:162) |
| execution observation | 有，但偏运行时修复 | [observation.py](/Users/giannis/Text2ES/text2es_search/service/text2es_agent/observation.py:48) |
| conversation memory | 有，但不是实验级 skill library | [service_memory.py](/Users/giannis/Text2ES/text2es_search/service/text2es_agent/service_memory.py:16) |
| task bank / task runs / skill library 表 | 代码中未发现 | 当前 SQLite schema 只有业务表和 conversation 表，[sqlite_db.py](/Users/giannis/Text2ES/text2es_search/infrastructure/sqlite_db.py:26) |

**应该实现的目标项目**

目标不是重写 Text2ES Agent，而是在它外面加一层：

```text
Task Discovery
  -> Oracle / Feasibility Check（用系统自己的结构化索引/确定性查询提前算出标准答案。）
  -> Task Bank （存的是“题目 + 标准答案 + 评分依据”）
  -> Run Text2ESAgentService.agent_query(debug)
  -> Verification / Scoring （靠规则比较）
  -> Failure Analysis （把扣分原因变成固定错误标签）
  -> Skill Memory Builder （只从成功任务里抽取，数据库方式）
  -> Curriculum Controller （“下一轮出什么题”的控制器）
  -> Learning Curve Experiments
```
Verification / Scoring
判题不要让 LLM 自己说“我对了”。主要靠规则比较。

可以分三层：

Plan-level：计划有没有做对
Execution-level：结果有没有查对
Answer-level：回答有没有如实表达
例子：

Plan-level:
- operation 是否等于 attachment_search
- constraints 是否包含 template_field: 样品名称 contains ZIF
- constraints 是否包含 file_extension: cif
- 有没有把“样品名称”错误当成 ES 物理字段

Execution-level:
- raw_results 里是否命中 zif-1003
- attachment_candidates 里是否有 zif-1003-file
- file extension 是否真的是 cif
- aggregation bucket 是否匹配 oracle

Answer-level:
- answer 是否引用真实 record_id/file_id
- 是否编造不存在的 dataset_id/file_id
- 是否正确说明没找到/需要确认/结果限制
一个简单打分可以是：

score = 0.3 * plan_score + 0.5 * execution_score + 0.2 * answer_score
其中 execution 权重最高，因为最终要查到真实数据。
也就是说，现有项目回答单个问题；目标项目要回答：

> 这个 Agent 经过多轮任务后，有没有学得更快、更稳、更少犯同类错误？

**核心差距**

| 模块 | 现有项目 | 需要新增 |
|---|---|---|
| 出题 | 没有系统性 task discovery | 根据 ES mapping、模板字段索引、附件目录自动生成任务 |
| 可验证答案 | 运行时能查 ES，但没有 oracle task | 每道任务生成 expected operation、constraints、record/file/aggregation oracle |
| 判题 | 只有 execution observation，不是 benchmark scorer | Plan-level、Execution-level、Answer-level scorer |
| 实验存储 | 只有 conversation memory | `task_bank`、`task_runs`、`skill_library`、`curriculum_rounds` |
| 学习机制 | session memory 只服务多轮对话 | 跨任务、跨轮次的成功轨迹记忆 |
| curriculum | 没有 | 根据 failure type 调整下一轮任务分布 |
| 论文指标 | 没有统一实验 runner | success curve、AUC、failure decay、skill retrieval gain、transfer/forgetting |

**要做的工作**

第一步，做实验数据层。新增 SQLite 表：`task_bank`、`task_runs`、`skill_library`，最好再加 `curriculum_rounds`。这些表不影响现有业务查询，只记录任务、运行结果、评分、失败类型和成功轨迹。

第二步，做 rule-based Task Discovery。先不要上 LLM Discovery。用现有 `template_field_record_index`、field mapping、record index、attachment metadata 生成四类任务：`record_search`、`template_field`、`attachment_search`、`aggregation`。每道题生成后立即跑 oracle，确认有真实答案，再进入 task bank。

第三步，做 Oracle / Verifier。这个模块负责判题，不依赖 Bob 自己说自己对。它读取 task 的 expected constraints 和 agent 的 debug response，检查 operation、constraints、DSL 字段、命中 record_id/file_id、aggregation bucket、answer 是否引用真实结果。

第四步，做 Runner。Runner 从 `task_bank` 取任务，调用现有 `Text2ESAgentService.agent_query(response_mode="debug")`，把完整 debug response 存到 `task_runs`。这一步可以完全复用现有 Agent，不需要大改主流程。

第五步，做 Failure Taxonomy。把失败归类成固定标签，比如：`wrong_operation`、`missing_template_field_constraint`、`unknown_field_error`、`empty_results`、`attachment_filter_failure`、`wrong_aggregation`、`unsupported_answer_evidence`。

第六步，做 Skill Memory Builder。只从通过的任务里抽取成功轨迹：question pattern、operation、constraints pattern、DSL pattern、tool sequence、example task_ids。注意它不是现在的 conversation memory，而是实验级、可检索、可消融的 skill library。

第七步，做 Curriculum Controller。统计上一轮失败类型，下一轮提高相关任务采样概率。例如附件过滤失败多，就多生成 `template_field + attachment_filter` 任务；但要保留一部分旧任务测遗忘。

第八步，做实验协议。至少比较这些组：Base Agent、Base + reflection、Base + random task memory、Base + failure-driven curriculum、Base + curriculum + skill memory。指标不要只看最终成功率，还要看学习曲线、AUC、错误下降速度、迁移到 held-out scope 的效果。

**最小可实现版本**

最小版本不需要 LLM Discovery，也不需要新前端。做这几个就够形成论文原型：

1. `evaluation/task_discovery.py`
2. `evaluation/oracle.py`
3. `evaluation/verifier.py`
4. `evaluation/runner.py`
5. `evaluation/skill_memory.py`
6. SQLite 三张表：`task_bank`、`task_runs`、`skill_library`
7. 一个 CLI：生成任务、跑一轮、输出指标表

一句话总结：**现有项目是 Text2ES Agent 产品原型；你要做的是围绕它构建 Voyager 式的科学数据 Text2ES 持续评测与自改进实验框架。**