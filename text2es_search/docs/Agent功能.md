```markdown
# Text2ES Agent 项目框架介绍

## 1. 整体定位

本项目中的 Agent 核心是 `Text2ESAgentService`，位于：

`text2es_search/service/text2es_agent_service.py`

它实现的是一个受控的 Text2ES Agent：用户通过自然语言提出查询、统计、附件检索或下载需求，系统不会直接让 LLM 生成 Elasticsearch DSL 后立即执行，而是先生成结构化的数据操作计划，再由服务端进行确定性编译、安全校验、查询执行、结果观察、必要修复、工具调用和最终总结。

整体链路如下：

```text
用户自然语言输入
  -> Schema Context / Memory 注入
  -> LLM Operation Planning
  -> Deterministic Planner 编译
  -> 安全校验
  -> Elasticsearch 查询 / 只读工具调用
  -> Execution Observation
  -> Repair / Reflection / Retry
  -> LLM Summarization
  -> Final Answer
```

这种设计让 LLM 主要负责理解意图、生成计划和总结结果，而真正的执行、安全边界、工具调用和下载控制都由服务端代码掌控。

## 2. 核心架构

Agent 的整体结构可以概括为：

```text
HTTP API
  /api/v1/text2es/llm-plan
  /api/v1/text2es/agent-query
        |
        v
Text2ESAgentService
        |
        +--> Schema Context
        |      ES mapping
        |      template_index
        |      scope_catalog
        |      conversation_memory
        |
        +--> LLM Planner
        |      prompts.py
        |      OpenAICompatibleLLMClient
        |      输出 operation_plan / queries / constraints / tool_calls
        |
        +--> Deterministic Planner
        |      标准化 operation_plan
        |      constraints -> safe ES DSL
        |      constraints -> read-only tool_calls
        |
        +--> Validation
        |      index 白名单
        |      DSL allowlist
        |      forbidden DSL key 检查
        |      tool allowlist
        |
        +--> Execution
        |      IndexRepository.search_dsl()
        |      RecordService
        |      AttachmentService
        |
        +--> Observation / Repair / Reflection
        |      empty results
        |      unknown fields
        |      tool errors
        |      deterministic refine
        |      LLM reflection retry
        |
        +--> Summarizer
        |      LLM summary
        |      fallback summary
        |
        v
Compact / Debug Response
```

## 3. 目录与模块划分

### 3.1 Agent 主服务

```text
text2es_search/service/text2es_agent_service.py
```

这是 Agent 的主状态机和总调度器。它负责串起规划、校验、执行、观察、修复、工具调用、总结和记忆保存。

该类通过 mixin 组合多个能力：

```python
class Text2ESAgentService(
    Text2ESPlanningMixin,
    Text2ESExecutionMixin,
    Text2ESSchemaMixin,
    Text2ESMemoryMixin,
    Text2ESResponseMixin,
    Text2ESValidationMixin,
):
```

其中核心方法有两个：

```text
plan()
agent_query()
```

`plan()` 只生成计划，不执行查询，主要服务于 `/text2es/llm-plan`。

`agent_query()` 执行完整 Agent 闭环，主要服务于 `/text2es/agent-query`。

### 3.2 API 层

```text
text2es_search/api/routes.py
text2es_search/api/schemas.py
```

`routes.py` 中暴露了 Agent 相关接口：

```text
POST /api/v1/text2es/llm-plan
POST /api/v1/text2es/agent-query
```

`schemas.py` 定义请求体。`Text2ESAgentRequestBody` 支持：

```text
question
size
offset
context
indices
max_reflection_rounds
session_id
reset
candidate_count
response_mode
confirm_download
selected_file_ids
```

其中：

```text
max_reflection_rounds
```

控制最多允许多少轮反思重试。

```text
session_id
```

用于多轮对话记忆。

```text
confirm_download
selected_file_ids
```

用于附件下载确认。

### 3.3 LLM 调用层

```text
text2es_search/infrastructure/llm_client.py
```

这里定义了 `OpenAICompatibleLLMClient`，通过 OpenAI-compatible `/chat/completions` 调用外部 LLM。

它要求模型返回 JSON，并支持：

```text
json_schema
json_object
```

两类 response format。

### 3.4 依赖组装

```text
text2es_search/infrastructure/container.py
```

这里负责创建并注入：

```text
llm_client
index_repository
template_index_repository
template_repository
conversation_repository
record_service
attachment_service
```

最终组装出：

```python
self.text2es_agent_service = Text2ESAgentService(...)
```

### 3.5 Agent 内部模块

Agent 内部模块位于：

```text
text2es_search/service/text2es_agent/
```

主要文件职责如下：

```text
service_planning.py
  LLM planning、候选计划生成和选择。

planner.py
  operation_plan 标准化、operation 推断、target level 映射、workflow 生成、constraints 编译。

dsl.py
  将 constraints 编译成安全 Elasticsearch DSL。

service_execution.py
  执行 ES 查询、只读工具调用、附件候选选择和下载确认。

observation.py
  构建 execution observation，检测空结果、未知字段、工具错误，并执行保守修复。

service_schema.py
  收集 ES mapping、template_index、scope_catalog，构造 schema_context。

service_memory.py
  加载、压缩和保存 conversation memory。

service_response.py
  LLM summarization、fallback summary、响应压缩和 trace 日志。

validation.py
  DSL、operation_plan、下载确认等底层校验逻辑。

service_validation.py
  对完整 plan 和 tool_calls 做校验。

prompts.py
  构造 planning prompt 和 summarization prompt。

constants.py
  定义 plan schema、summary schema、operation、target level、工具白名单和安全常量。

refs.py
  解析 tool args 中的 `$results...` 引用。

attachments.py
  附件候选抽取、过滤、下载候选选择和确认提示。
```

## 4. 主状态机设计

`Text2ESAgentService.agent_query()` 是完整 Agent 主状态机。

所谓主状态机，是指该方法不是简单顺序执行，而是根据当前阶段的结果在不同状态之间切换。每个状态都有明确的进入条件、退出条件和下一步。

主要状态包括：

```text
生成计划
  -> 校验计划
  -> 判断是否需要澄清
  -> 执行查询
  -> 构造执行观察
  -> 判断是否需要修复或重试
  -> 判断是否需要下载确认
  -> 执行工具调用
  -> 总结回答
  -> 保存 memory
```

完整执行流程可以表示为：

```text
1. 选择允许查询的 ES index
2. 收集 schema_context
3. 加载 conversation_memory
4. 调用 LLM 生成候选计划
5. 通过 deterministic planner 编译计划
6. 校验计划
7. 若计划非法，进入 reflection 重试
8. 若范围不清楚，返回 needs_clarification
9. 执行 ES DSL 查询
10. 构造 execution_observation
11. 尝试确定性修复
12. 必要时进行 LLM reflection
13. 执行 operation-level tools
14. 若涉及下载，先返回 needs_confirmation
15. 用户确认后再生成下载链接
16. 执行显式 tool_calls
17. 调用 LLM summarizer
18. 保存 session memory
19. 返回 compact 或 debug response
```

该状态机保证了 LLM 不能直接绕过服务端安全控制执行任意查询或工具调用。

## 5. 多阶段闭环机制

该 Agent 的核心特点是多阶段闭环，而不是一次性生成答案。

闭环结构如下：

```text
Planning
  -> Execution
  -> Observation
  -> Repair / Reflection
  -> Re-planning / Re-execution
  -> Summarization
```

其中：

```text
Planning
```

由 LLM 根据用户问题、schema context、memory 生成 operation_plan。

```text
Execution
```

由服务端执行安全校验后的 ES DSL 和只读工具。

```text
Observation
```

对执行结果进行结构化观察，识别结果为空、字段不存在、工具失败、结果过多等情况。

```text
Repair
```

优先由服务端执行确定性修复。

```text
Reflection
```

如果确定性修复不足，再把失败原因反馈给 LLM，让它重新生成计划。

这种闭环避免了盲目信任第一次 LLM 输出。

例如用户输入：

```text
找包含水稳定性的 cif 文件
```

Agent 可能经历：

```text
LLM 生成计划：
  查询“水稳定性”相关记录，筛选 cif 附件

服务端编译：
  operation_plan -> constraints -> safe ES DSL

执行查询：
  Elasticsearch 返回结果

观察结果：
  发现结果为空或字段不存在

确定性修复：
  将不存在的字段改为全文搜索
  或将非严格 term 查询放宽为 match

必要时 reflection：
  将 observation 反馈给 LLM 重新规划

再次执行：
  使用修正后的计划重新查询

总结：
  根据真实结果生成最终回答
```

## 6. Schema Context 机制

Schema Context 是 Agent 的环境感知层。它在调用 LLM 之前，将系统真实可查字段、模板字段、数据范围和历史上下文整理成 planning 背景资料。

在 `agent_query()` 中对应：

```python
selected_indices = self._selected_indices(indices)
schema_context = self._schema_context(selected_indices)
memory = self._load_memory(session_id=session_id, reset=reset)
agent_context = self._context_with_memory(context or {}, memory)
```

最终会生成：

```text
schema_context:
  allowed_indices
  mappings
  template_index
  scope_catalog

agent_context:
  用户传入 context
  conversation_memory
  download_confirmation 信息
```

这些内容会一起进入 LLM planning prompt。

### 6.1 ES Mapping

ES mapping 来自：

```python
self.index_repository.get_mapping(index=index)
```

它告诉 LLM 哪些字段是真实存在于 Elasticsearch 中的。

常见字段包括：

```text
record_id
key_template_id
key_project_id
key_subject_id
meta_titles
meta_abstracts
meta_keywords
meta_text
content_text
attachment_file_names
attachment_extensions
has_attachments
```

这可以防止 LLM 随意编造 DSL 字段。

例如“水稳定性”可能是业务模板字段，不一定是 ES 物理字段。因此 LLM 不应直接生成：

```json
{
  "term": {
    "水稳定性": "..."
  }
}
```

### 6.2 Template Index

`template_index` 来自：

```text
TemplateIndexRepository
```

它不是 Elasticsearch index，而是系统内部维护的模板字段索引。

它提供：

```text
业务字段名
字段所属 template
字段路径
字段类型
是否必填
是否多值
单位
```

例如：

```text
template_id: 123
template_title: 某实验模板
field_name: 水稳定性
field_path: 性能参数 > 水稳定性
field_type: ...
unit: ...
```

LLM 应该将这类业务字段输出成 `template_field` constraint：

```json
{
  "type": "template_field",
  "field": "水稳定性",
  "operator": "contains",
  "value": "..."
}
```

然后服务端在 `dsl.py` 中通过模板字段索引查找匹配的 record_id，并编译成安全过滤条件：

```json
{
  "terms": {
    "record_id": [...]
  }
}
```

如果没有匹配记录，则生成一个不会命中的过滤条件，避免误查：

```json
{
  "term": {
    "record_id": "__no_template_field_match__"
  }
}
```

### 6.3 Scope Catalog

`scope_catalog` 用于帮助 LLM 判断用户问题涉及哪个业务范围。

它来自：

```text
template_repository.list_templates()
template_repository.category_tree()
template_repository.project_context()
```

包含：

```text
category 样本
project 样本
subject 信息
template 数量
```

它服务于 L0-L5 target level 判断和 operation planning。

### 6.4 Conversation Memory

如果请求带 `session_id`，Agent 会加载会话 memory。

memory 中保存：

```text
最近几轮对话
上一轮 plan
上一轮结果 observation
已知 constraints
模板字段映射经验
最近失败原因
成功 planning strategy
上一轮 answer
```

压缩后的 memory 会放入：

```python
context["conversation_memory"]
```

这样 Agent 可以理解多轮追问。

例如：

```text
第一轮：找水稳定性相关的记录
第二轮：只要 cif 文件
```

在同一个 `session_id` 下，第二轮可以继承第一轮的“水稳定性”条件。

## 7. Operation Plan 与 L0-L5 数据层级

Agent 不是直接从自然语言跳到 Elasticsearch DSL，而是先生成 `operation_plan`。

`operation_plan` 会描述：

```text
operation
target_level
scope
query
filters
field_filters
attachment_filters
download_selection
tools
need_confirmation
risk
workflow
explain
```

其中 `target_level` 使用 L0-L5 层级：

```text
L0_corpus
  全库 / 整体数据集合

L1_category
  分类层

L2_project_subject
  项目 / 课题层

L3_template
  模板层

L4_record_meta
  记录 / 元数据层

L5_file
  附件文件层
```

示例：

```text
“这个系统里总共有多少条数据？”
  -> L0_corpus

“有哪些钙钛矿相关模板？”
  -> L3_template

“查找水稳定性相关记录”
  -> L4_record_meta

“下载这些记录里的 cif 文件”
  -> L5_file
```

L0-L5 表示用户想操作的数据对象层级。

`operation` 表示用户想做什么操作。

`workflow` 表示完成该操作需要经过哪些阶段。

三者关系可以理解为：

```text
L0-L5 = 操作对象层级
operation = 操作类型
workflow = 执行步骤
```

## 8. Operation 与 Workflow

代码中 workflow 不是直接由 L0-L5 决定，而是由 `operation_plan.operation` 决定。

典型 operation 到 target level 的映射如下：

```text
scope_resolution     -> L1_category
template_resolution  -> L3_template
field_query          -> L4_record_meta
record_search        -> L4_record_meta
attachment_search    -> L5_file
download             -> L5_file
aggregation          -> L0_corpus
```

不同 operation 对应不同 workflow。

### scope_resolution

```text
SCOPE_RESOLUTION
INTENT_CLASSIFICATION
ANSWER_SUMMARY
```

### template_resolution

```text
SCOPE_RESOLUTION
INTENT_CLASSIFICATION
SCHEMA_RESOLUTION
ANSWER_SUMMARY
```

### field_query / record_search

```text
SCOPE_RESOLUTION
INTENT_CLASSIFICATION
SCHEMA_RESOLUTION
QUERY_PLANNING
RECORD_SEARCH
ANSWER_SUMMARY
```

### attachment_search

```text
SCOPE_RESOLUTION
INTENT_CLASSIFICATION
SCHEMA_RESOLUTION
QUERY_PLANNING
RECORD_SEARCH
RESULT_REVIEW
ATTACHMENT_SELECTION
ANSWER_SUMMARY
```

### download

```text
SCOPE_RESOLUTION
INTENT_CLASSIFICATION
SCHEMA_RESOLUTION
QUERY_PLANNING
RECORD_SEARCH
RESULT_REVIEW
ATTACHMENT_SELECTION
DOWNLOAD_CONFIRMATION
DOWNLOAD_EXECUTION
ANSWER_SUMMARY
```

### aggregation

```text
SCOPE_RESOLUTION
INTENT_CLASSIFICATION
QUERY_PLANNING
RECORD_SEARCH
ANSWER_SUMMARY
```

`L0_corpus` 常见于全局统计类任务，例如 `aggregation`，但最终 workflow 仍以 `operation_plan.operation` 为准。

## 9. Planning 逻辑

Planning 主要由以下文件实现：

```text
service_planning.py
planner.py
prompts.py
constants.py
```

### 9.1 LLM Planning

`service_planning.py` 中的 `_generate_plan()` 调用 LLM。

LLM 收到：

```text
用户问题
size / offset
用户 context
schema_context
conversation_memory
planning_strategy
available_tools
output_schema
reflection_context
```

然后输出结构化 JSON，包括：

```text
intent
queries
operation_plan
tool_calls
subtasks
constraints
postprocess_python
answer_format
assumptions
warnings
```

### 9.2 Candidate Planning

Agent 可以生成多个候选计划。

`candidate_count` 最大为 3。

不同候选使用不同 planning strategy：

```text
precision_first
recall_first
tool_augmented
```

每个候选都会经过：

```text
LLM generate
deterministic compile
validation
score
```

最后选择得分最高的计划。

### 9.3 Deterministic Planner

`planner.py` 中的 `_compile_plan_with_deterministic_planner()` 是 LLM 后置的确定性 planner。

它负责：

```text
标准化 operation_plan
从 operation_plan 提取 constraints
合并 LLM constraints
创建默认查询
把 constraints 编译到 query DSL
从 constraints 编译 tool_calls
为 aggregation 编译聚合 DSL
```

这一步保证即使 LLM 输出不完整，服务端也能补齐安全结构。

## 10. DSL 编译逻辑

DSL 编译主要在：

```text
text2es_search/service/text2es_agent/dsl.py
```

它将 constraints 转换为安全 ES DSL。

常见转换包括：

```text
file_extension
  -> attachment_extensions filter

record_id
  -> record_id filter

template_id
  -> key_template_id filter

project_id
  -> key_project_id filter

subject_id
  -> key_subject_id filter

meta_method
  -> meta_methods filter

meta_source
  -> meta_sources filter

has_attachments
  -> has_attachments filter

attachment_file_name
  -> attachment_file_names text search

text
  -> meta_titles / meta_abstracts / meta_keywords / meta_text / content_text / template_title multi_match

template_field
  -> TemplateIndexRepository 查 record_id
  -> record_id terms filter
```

`template_field` 是业务字段查询的关键机制。它避免了 LLM 把业务字段名错误地当成 ES 字段使用。

## 11. Tool Calling 逻辑

工具定义在：

```text
constants.py
```

执行在：

```text
service_execution.py
```

当前支持的只读工具有：

```text
get_record
get_attachment_info
get_attachment_metadata
build_attachment_download_url
```

工具调用有几个特点：

```text
只允许白名单工具
工具参数必须是结构化 args
支持 `$results...` 引用查询结果
工具执行失败会进入 observation
下载 URL 需要用户确认后才生成
```

例如 LLM 可以输出：

```json
{
  "alias": "record_detail",
  "name": "get_record",
  "args": {
    "dataset_id": "$results.records.hits[0].source.record_id"
  },
  "purpose": "Fetch full record details."
}
```

服务端会解析 `$results...`，再调用 `RecordService.get_record()`。

## 12. 附件检索与下载控制

附件相关逻辑分布在：

```text
service_execution.py
attachments.py
attachment_service.py
```

对于 `attachment_search` 和 `download` 操作，Agent 会先执行记录查询，再从记录中扩展附件候选。

流程如下：

```text
记录查询结果
  -> record_id
  -> RecordService.get_record()
  -> 展开 record.metas[].files
  -> 生成 attachment candidates
  -> 根据 extension / image / filename / downloadable 过滤
```

下载任务有额外安全控制。

如果 operation 是 `download`，或者计划中包含 `need_download_url` / `build_attachment_download_url`，且用户没有确认，Agent 不会直接生成下载链接，而是返回：

```text
status = needs_confirmation
```

并给出候选文件和可下载性报告。

用户需要再次请求，并传入：

```json
{
  "confirm_download": true,
  "selected_file_ids": [...]
}
```

确认后才会生成下载 URL。

## 13. Validation 安全边界

安全校验主要在：

```text
validation.py
service_validation.py
```

校验内容包括：

```text
intent 是否合法
operation_plan.operation 是否在允许集合中
operation_plan.target_level 是否在 L0-L5 中
query index 是否在 allowed_indices 中
queries 是否非空
query alias 是否重复
DSL 顶层 key 是否在 allowlist 中
DSL 是否包含 forbidden key
DSL size 是否超过限制
from 是否合法
tool_calls 是否为数组
tool 数量是否超过上限
tool name 是否在白名单中
tool args 是否为 object
```

允许的 DSL 顶层 key：

```text
query
aggs
aggregations
size
from
sort
_source
track_total_hits
```

禁止的 DSL key：

```text
script
script_fields
runtime_mappings
knn
suggest
profile
explain
```

## 14. Observation / Repair / Reflection

执行后，Agent 会构造 `execution_observation`。

包含：

```text
result_observation
empty_results
unknown_fields
tool_errors
too_many_results
failure_reasons
```

### 14.1 Observation

`observation.py` 会统计：

```text
每个 query alias 的 total
sample_count
是否所有结果为空
DSL 是否用了不存在的字段
tool 是否失败
结果是否超过阈值
```

### 14.2 Deterministic Repair

Agent 优先做确定性修复。

常见修复：

```text
unknown_fields
  -> 将未知字段查询替换为安全全文搜索

empty_results
  -> 将非严格 term 查询放宽为 match

download tool error
  -> 增加 has_attachments=true 过滤
```

### 14.3 LLM Reflection

如果 observation 仍显示问题，并且没有超过 `max_reflection_rounds`，Agent 会构造 `reflection_context`，重新调用 LLM planner。

reflection_context 包含：

```text
reason
previous_plan
validation_errors 或 execution_observation
instruction
```

LLM 会基于失败原因生成新的安全计划。

## 15. Memory 机制

Memory 主要在：

```text
service_memory.py
conversation_repository.py
response.py
```

只有请求带 `session_id` 时才启用。

保存内容包括：

```text
turns
last_turn
last_plan
last_result_observation
last_answer
known_constraints
field_mappings
last_failure_reasons
successful_strategies
```

最大保留轮数由 `_MAX_MEMORY_TURNS` 控制，当前为 8。

Memory 的作用是支持追问和继承条件。

例如：

```text
第一轮：找水稳定性相关记录
第二轮：只要 cif 文件
```

第二轮可以通过 memory 继承第一轮约束，避免把追问理解成孤立请求。

## 16. Summarization 与响应

总结逻辑在：

```text
service_response.py
prompts.py
response.py
```

Agent 执行完查询和工具调用后，会把压缩后的：

```text
raw_results
tool_results
execution_trace
selected_plan
```

交给 LLM summarizer。

summarizer 只允许基于查询结果、工具结果和 trace 回答，不能编造事实。

如果 LLM summarizer 不可用，则使用 fallback summary。

响应支持两种模式：

```text
compact
debug
```

`compact` 返回面向用户的精简结果。

`debug` 返回完整调试信息，包括：

```text
schema_context
llm_plan
plan_candidates
raw_results
tool_results
llm_summary
execution_observation
execution_trace
```

## 17. 检索 / RAG 边界

本项目没有发现传统向量库、embedding 或典型 RAG pipeline。

它的检索增强方式主要是结构化的：

```text
ES mapping
  作为物理字段上下文

template_index
  作为业务字段上下文

scope_catalog
  作为数据范围上下文

conversation_memory
  作为历史对话上下文

Elasticsearch
  作为实际记录检索后端

TemplateIndexRepository
  作为模板字段到 record_id 的检索后端
```

因此可以把它理解为：

```text
Schema-aware Text2ES Agent
```

或者：

```text
结构化检索增强的 Text2ES Agent
```

而不是向量 RAG Agent。

## 18. 普通业务服务与 Agent 的关系

以下模块本身不是 Agent planning 逻辑，但会被 Agent 复用：

```text
SearchService
RecordService
AttachmentService
TemplateService
ImportService
Repository 层
Domain models
```

例如：

```text
RecordService.get_record()
AttachmentService.get_attachment_info()
AttachmentService.get_attachment_metadata()
AttachmentService.build_attachment_download_url()
IndexRepository.search_dsl()
TemplateIndexRepository.search_record_ids_for_mappings()
```

Agent 将这些能力包装成受控的只读工具或确定性查询能力。

## 19. 扩展建议

如果需要快速修改或扩展 Agent，推荐按以下顺序阅读：

```text
1. text2es_search/README.md
   了解 Text2ES Agent 功能和接口示例。

2. text2es_search/service/text2es_agent_service.py
   理解 agent_query() 主状态机。

3. text2es_search/service/text2es_agent/prompts.py
   理解 LLM planning 和 summarization prompt。

4. text2es_search/service/text2es_agent/constants.py
   查看 operation、target level、plan schema、tool 白名单、安全常量。

5. text2es_search/service/text2es_agent/service_planning.py
   理解候选计划生成和选择。

6. text2es_search/service/text2es_agent/planner.py
   修改 operation_plan、workflow、constraints 编译逻辑。

7. text2es_search/service/text2es_agent/dsl.py
   修改 text-to-query 和 template_field 到 DSL 的编译逻辑。

8. text2es_search/service/text2es_agent/service_execution.py
   增加或修改工具调用、查询执行、附件处理逻辑。

9. text2es_search/service/text2es_agent/observation.py
   修改 retry、reflection、自修复策略。

10. text2es_search/service/text2es_agent/service_memory.py
    修改多轮对话 memory 策略。

11. text2es_search/tests/test_text2es_agent_service.py
    查看现有测试，理解预期行为和回归边界。
```

## 20. 总结

该项目的 Agent 设计重点不是让 LLM 自由执行任务，而是将 LLM 放在受控 planning 和 summarization 位置上。

核心特点包括：

```text
operation_plan 优先
schema-aware planning
deterministic planner 后置编译
ES DSL 安全校验
只读工具白名单
执行 observation
确定性 repair
LLM reflection retry
下载确认机制
conversation memory
compact/debug 双响应模式
```

整体上，它是一个面向科学数据平台的、模板字段感知的、安全受控 Text2ES Agent。
```