# Text2ES Search 代码架构文档

更新时间：2026-05-23

## 1. Overview

Text2ES Search 是一个基于 FastAPI 的科学数据导入、检索、附件访问和 Text2ES Agent 计划生成 / 受控查询后端。

当前 Text2ES 保留两条对外链路：

- `POST /api/v1/text2es/llm-plan`
- `POST /api/v1/text2es/agent-query`

规则版 Text2ES planner、单轮 agent 和多轮 conversation 接口已从运行时入口移除。

## 2. Runtime Layers

- API 层：`api/routes.py` 定义 HTTP 路由，`api/schemas.py` 定义请求体。
- Service 层：`service/*.py` 编排导入、搜索、模板、记录、附件、健康检查和 Text2ES Agent。
- Repository 层：`repository/*.py` 封装 SQLite、对象存储、模板字段索引、Elasticsearch 或内存索引访问。
- Infrastructure 层：`infrastructure/config.py` 读取环境变量，`infrastructure/container.py` 装配依赖，`infrastructure/sqlite_db.py` 初始化表结构。
- Domain 层：`domain/models.py`、`domain/errors.py`、`domain/parsers.py` 提供核心数据模型、错误类型和导入辅助逻辑。

## 3. Main API Surface

当前主要接口包括：

- `GET /api/v1/health`
- `GET /api/v1/import/stats`
- `GET /api/v1/import/progress`
- `POST /api/v1/admin/clear`
- `POST /api/v1/import`
- `GET /api/v1/templates`
- `GET /api/v1/templates/{template_id}`
- `GET /api/v1/template-index/stats`
- `POST /api/v1/records/search`
- `GET /api/v1/records/{dataset_id}`
- `GET /api/v1/attachments/{file_id}`
- `GET /api/v1/attachments/{file_id}/metadata`
- `GET /api/v1/attachments/{file_id}/stream`
- `POST /api/v1/records/{dataset_id}/metas/{meta_id}/attachments`
- `PUT /api/v1/attachments/{file_id}/content`
- `DELETE /api/v1/attachments/{file_id}/content`
- `POST /api/v1/text2es/llm-plan`
- `POST /api/v1/text2es/agent-query`

## 4. Text2ES Agent Flow

`/api/v1/text2es/llm-plan` 的执行路径如下：

1. FastAPI 在 `api/routes.py` 中接收 `Text2ESLLMRequestBody`。
2. 路由调用 `AppContainer.text2es_agent_service.plan(...)`。
3. `Text2ESAgentService` 收集允许查询的 Elasticsearch mapping、模板字段索引摘要和 category/project/subject/template scope catalog。
4. `OpenAICompatibleLLMClient` 调用 OpenAI-compatible `/chat/completions`，请求结构化 JSON 计划。计划核心是 `operation_plan`，先表达对象层级和操作类型，再表达 DSL。
5. `Text2ESAgentService` 校验：
   - `operation_plan.operation` 是否属于 `scope_resolution`、`template_resolution`、`field_query`、`record_search`、`attachment_search`、`download` 或 `aggregation`
   - `operation_plan.target_level` 是否属于 `L0_corpus` 到 `L5_file`
   - index 是否在 `TEXT2ES_ALLOWED_ES_INDICES` 白名单内
   - DSL 顶层 key 是否受限
   - 禁止的 DSL 能力是否被使用
   - `size` / `from` 是否在允许范围内
   - 工具调用是否属于只读白名单
6. 服务返回 `llm_plan`、`schema_context`、`validation_errors` 和 `execution_trace`。

当前这个接口只生成计划，不执行 DSL，也不执行 `postprocess_python`。

`/api/v1/text2es/agent-query` 在同一安全边界上继续执行：

1. 按 `candidate_count` 生成 1 到 3 个 LLM plan 候选；每个候选会收到不同 planning strategy，例如 precision-first、recall-first、tool-augmented。
2. 每个 LLM 候选计划先进入后置确定性 planner，服务端把 `operation_plan` 和 `constraints` 编译成安全 DSL 过滤和只读工具调用，例如 `file_extension` -> `attachment_extensions` 过滤、`template_field` -> 模板字段索引 -> `record_id` 过滤、`need_download_url` -> `build_attachment_download_url`。
3. 校验编译后的候选计划，并按校验错误、query/tool/subtask 完整性和 DSL size 等启发式评分选择执行计划。
4. 对每个 query alias 调用 `IndexRepository.search_dsl(...)`。
5. 生成 `execution_observation`，检查空结果、未知 DSL 字段、工具错误和结果过多等信号。
6. 根据 observation 做受控修复：未知 ES 字段改写为安全全文检索、非严格 `term` 可放宽为 `match`、下载工具失败时补 `has_attachments=true`。
7. 如果修复后仍有空结果、未知字段或工具错误，且 `max_reflection_rounds > 0`，将 observation 反馈给 LLM，要求生成更保守的修订计划。
8. 如果操作是 `attachment_search` 或 `download`，先回源记录并展开 `files[]`，再按扩展名、文件名、图片标记、dangling 状态和可下载性筛选附件候选。
9. 下载操作必须进入确认流程：未确认时返回 `needs_confirmation`；确认后才执行 `build_attachment_download_url`。
10. 对 `tool_calls` 执行白名单只读工具：`get_record`、`get_attachment_info`、`get_attachment_metadata`、`build_attachment_download_url`。
11. 将压缩后的查询结果、工具结果和执行 trace 交给 LLM summarizer，返回 `llm_summary` 和 `answer`。
12. 如果请求携带 `session_id`，将本轮问题、计划摘要、约束、字段映射经验、失败原因、成功策略、结果观察和最终回答保存到 `ConversationRepository`；下一轮同一 `session_id` 会把最近记忆注入 planner context。

`postprocess_python` 当前仍不执行。

## 5. Key Services

- `service/import_service.py`
  负责导入模板、记录、附件、模板字段索引和普通检索索引。
- `service/search_service.py`
  负责全文检索、普通过滤，以及基于 `field_filters` 的模板字段索引预过滤。
- `service/text2es_agent_service.py`
  负责 Text2ES Agent 对外编排，保留 `plan()` 和 `agent_query()` 主状态机。
- `service/text2es_agent/`
  负责 Text2ES Agent 内部实现，按职责拆分为：
  - `constants.py`：schema、工具定义和安全常量。
  - `prompts.py`：operation plan 和 summary prompt。
  - `planner.py`：operation-centric plan 标准化和确定性 query/tool 编译。
  - `dsl.py`：安全 ES DSL 组装。
  - `observation.py`：执行观察和受控自修复。
  - `attachments.py`：附件候选筛选和下载确认。
  - `refs.py`：工具参数结果引用解析。
  - `response.py`：响应压缩、search_plan 和 memory 合并。
  - `service_*.py`：`Text2ESAgentService` 的 planning、execution、schema、memory、response 和 validation mixin。
- `service/template_service.py`
  负责模板列表、模板详情和模板字段索引查询。
- `service/record_service.py`
  负责按 `dataset_id` 回源完整记录。
- `service/attachment_service.py`
  负责附件查询、流式读取以及新增、替换、删除附件内容。
- `service/health_service.py`
  聚合索引状态和最近导入统计。

## 6. Key Repositories

- `repository/index_repository.py`
  定义索引抽象，并实现 Elasticsearch / InMemory 两种后端。
- `repository/template_index_repository.py`
  维护模板内部字段索引、字段映射索引和字段值到记录的倒排索引。
- `repository/object_repository.py`
  管理 `records/` 前缀下的完整记录对象。
- `repository/attachment_metadata_repository.py`
  管理附件元数据和附件二进制对象。
- `repository/attachment_repository.py`
  管理附件 SQLite 缓存和定位信息。
- `repository/template_repository.py`
  管理模板、用户、项目课题和类别树。
- `repository/import_stats_repository.py`
  管理导入进度和最近导入结果。
- `repository/conversation_repository.py`
  管理 Text2ES agent 会话记忆，可使用 SQLite 或内存后端。

## 7. Container Wiring

`infrastructure/container.py` 是运行时装配中心。当前容器会创建：

- SQLite-backed repositories
- 对象存储适配器
- 普通索引 repository
- `SearchService`
- `OpenAICompatibleLLMClient`
- `Text2ESAgentService`
- `RecordService` 和 `AttachmentService` 作为 `Text2ESAgentService` 的只读工具依赖
- `ConversationRepository` 作为 `Text2ESAgentService` 的可选记忆依赖
- 模板、记录、附件、健康检查等其他 service

容器不再装配规则版 Text2ES planner 或 agent。

## 8. Testing Focus

当前 Text2ES 相关回归测试以 `tests/test_text2es_agent_service.py` 为主，重点覆盖：

- 缺失 LLM 配置时报错
- 不安全 DSL 拒绝
- 非法工具调用拒绝
- `schema_context` 可序列化
- 模板字段索引摘要进入 LLM 上下文
- agent 查询执行 DSL、调用只读工具、空结果反思重试和最终总结
- agent 查询按 `session_id` 持久化并复用最近会话记忆
- agent 查询在 `candidate_count > 1` 时选择校验通过且评分最高的候选计划
- agent 查询在 LLM 之后用确定性 planner 编译 `constraints`，避免直接信任模型生成的业务字段 DSL；其中 `template_field` 约束会复用 `TemplateIndexRepository` 解析业务字段和值
- agent 查询生成 `execution_observation` 并进行受控 refinement，memory 会保存 constraints、字段映射、失败原因和成功策略
