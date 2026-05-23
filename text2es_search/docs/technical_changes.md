# Technical Change Log

本文档用于维护 Text2ES Search / Text2ES 项目的技术改动记录。每次新增功能、调整架构、修改索引结构、改变 API 行为或修复关键缺陷后，都应追加一条记录。

## 记录规范

每条记录建议包含：

- 日期：使用 `YYYY-MM-DD`
- 类型：`Feature`、`Fix`、`Refactor`、`Docs`、`Test`、`Ops`
- 背景：为什么需要这次改动
- 改动：具体改了哪些模块、接口、索引字段或数据结构
- 影响：对导入、查询、API、测试、部署的影响
- 验证：运行过的测试或手工验证方式
- 后续：遗留问题或下一步计划

推荐格式：

```text
## YYYY-MM-DD - 标题

类型：Feature / Fix / Refactor / Docs / Test / Ops

背景：
- ...

改动：
- ...

影响：
- ...

验证：
- ...

后续：
- ...
```

## 2026-05-23 - 整理 Text2ES Agent 服务结构和文档

类型：Refactor / Docs / Test

背景：
- `text2es_llm_service.py` 已经演进为完整 Text2ES Agent 编排入口，原文件名和 3000+ 行单文件结构不再贴合实际职责。
- Agent 内部包含 planner、DSL 编译、附件下载控制、执行观察、response/memory 等多个职责，需要按模块拆分以便维护。

改动：
- 将 `service/text2es_llm_service.py` 重命名为 `service/text2es_agent_service.py`。
- 将对外服务类从 `Text2ESLLMService` 重命名为 `Text2ESAgentService`。
- 将容器属性改为 `AppContainer.text2es_agent_service`，路由继续保留原有 `/text2es/llm-plan` 和 `/text2es/agent-query` API path。
- 新增 `service/text2es_agent/` 内部包：
  - `constants.py`、`prompts.py`、`planner.py`、`dsl.py`、`observation.py`、`attachments.py`、`refs.py`、`response.py`、`utils.py`、`validation.py`。
  - `service_planning.py`、`service_execution.py`、`service_schema.py`、`service_memory.py`、`service_response.py`、`service_validation.py`，作为 `Text2ESAgentService` 的 mixin。
- 删除临时兼容文件 `service/text2es_llm_helpers.py`。
- 将测试文件重命名为 `tests/test_text2es_agent_service.py`。
- 为 Text2ES Agent 相关模块补充英文 module/class/function docstring，并更新 README、架构文档和用户手册。

影响：
- 对外 HTTP API 不变。
- Python 内部导入路径变更为 `service.text2es_agent_service.Text2ESAgentService`。
- 文档中的 Text2ES 描述从“LLM planner -> ES DSL”更新为“自然语言 -> 数据操作计划 -> 安全工具调用 -> 可解释结果”。

验证：
- `python3 -m compileall text2es_search/service/text2es_agent_service.py text2es_search/service/text2es_agent text2es_search/api text2es_search/infrastructure`
- `python3 -m pytest -q`

后续：
- 如果对外客户端已经直接 import 旧 Python 类名，需要提供迁移说明或单独兼容层；当前项目内部已经没有旧引用。

## 2026-05-22 - Text2ES Agent 改为数据操作计划驱动

类型：Feature / Fix / Test / Docs

背景：
- Text2ES Agent 不能只把自然语言翻译成 ES DSL；当前数据集是模板驱动、多对象层级和强附件依赖结构。
- 用户请求需要先判断 L0-L5 操作对象层级，再判断范围定位、模板定位、字段查询、记录检索、附件检索、下载或统计聚合。

改动：
- 扩展 `service/text2es_agent_service.py`：
  - plan schema 新增 `operation_plan`，包含 `operation`、`target_level`、`scope`、`query`、`filters`、`field_filters`、`attachment_filters`、`download_selection`、`need_confirmation`、`workflow` 和 `explain`。
  - 服务端确定性 planner 先编译 `operation_plan`，再生成安全 DSL / constraints / tool_calls。
  - 支持将 project、subject、scope_flag、vis_flag、meta_methods、meta_sources、has_attachments、attachment_file_name 等计划约束编译为受控过滤或受控全文检索。
  - 附件检索执行“记录检索 -> 回源 record -> 展开 files[] -> 附件候选过滤”。
  - 下载请求默认返回 `needs_confirmation`，确认后才执行 `build_attachment_download_url`。
  - 聚合请求复用安全 `aggs`，MVP 支持模板、项目、课题、方法、来源、附件类型、是否有附件和 scope_flag 维度。
- 扩展 `AttachmentService`：
  - 新增 `check_download_availability(...)` 和 `build_attachment_download_url(...)`。
  - 生成下载链接前检查 `file_id`、`dangling`、对象存储或本地文件是否可读。
  - 附件新增/替换后重建索引时补齐 `attachment_extensions`、`attachment_file_names`、`has_attachments`、`meta_methods` 和 `meta_sources` 等字段。
- 扩展 `Text2ESAgentRequestBody`：
  - 新增 `confirm_download` 和 `selected_file_ids`，用于受控下载确认。

影响：
- `/text2es/agent-query` 普通查询、附件查询和统计仍可直接执行。
- 下载相关请求不再默认返回 URL；未确认时返回候选 file_id、可下载性和确认提示。
- 现有 `/records/search`、`/templates`、`/template-index/*`、`/records/{id}`、`/attachments/{file_id}/*` 路径保持不变。

验证：
- `python3 -m compileall text2es_search/api text2es_search/service text2es_search/infrastructure text2es_search/repository text2es_search/domain`
- `python3 -m pytest -q`

后续：
- 可继续增强 category/project/subject 的前端显式选择体验，以及批量下载打包导出能力。

## 2026-05-21 - Agent Query 增加 LLM 后置确定性 Planner

类型：Feature / Docs / Test

背景：
- 之前的 External Planner 讨论容易被理解为“LLM 前置 planner”。实际更合适的链路是 LLM 先表达目标/约束，服务端确定性 planner 再在 LLM 之后做安全编译。
- 目标是减少 LLM 直接把业务字段误当 ES 物理字段的风险，同时保留 LLM 对用户意图的理解能力。

改动：
- 扩展 `service/text2es_agent_service.py`：
  - plan schema 新增可选 `constraints`。
  - 在 `_select_plan(...)` 中新增 `LLM plan -> deterministic compile -> validate/score` 流程。
  - 支持将 `file_extension` 编译为 `attachment_extensions` 安全过滤。
  - 支持将 `template_field` 通过 `TemplateIndexRepository` 编译为 `record_id` 安全过滤。
  - 支持将 `record_id`、`template_id`、`text` 编译为受控查询约束。
  - 支持将 `need_download_url`、`need_record_detail` 编译为白名单只读工具调用。
  - `plan_candidates` 中新增 `raw_llm_plan` 和 `planner_output`，保留 LLM 原始计划和确定性编译动作。
- 扩展测试，覆盖 LLM 输出 `constraints` 后，服务端补充 DSL 过滤、模板字段索引过滤和下载工具调用。
- 更新 README、用户手册和架构文档，明确 planner 位于 LLM 之后。

影响：
- 旧 plan 不含 `constraints` 时行为保持不变。
- 含 `constraints` 时，最终执行的是服务端编译后的 `llm_plan`，原始模型输出保存在 `raw_llm_plan`。

验证：
- `python3 -m pytest tests/test_text2es_agent_service.py -q`
- `python3 -m pytest -q`
- `PYTHONPYCACHEPREFIX=/private/tmp/text2es_pycache python3 -m compileall service/text2es_agent_service.py api/routes.py api/schemas.py infrastructure/container.py`

## 2026-05-21 - 强化 Reflection/Refinement 与结构化 Memory

类型：Feature / Docs / Test

背景：
- 之前 Reflection 主要覆盖空结果，Memory 主要保存最近问答摘要；与目标方案中的“执行后自检和修复”“保存约束、字段映射、失败原因和成功策略”仍有差距。

改动：
- 扩展 `Text2ESAgentService.agent_query(...)`：
  - 每次 DSL 和工具执行后生成 `execution_observation`。
  - observation 覆盖空结果、未知 DSL 字段、工具错误和结果过多。
  - 对未知 ES 字段执行受控 refinement：将未知字段条件改写为 `content_text/meta_text` 等安全全文检索。
  - 对空结果中的非严格 `term` 条件尝试放宽为 `match`。
  - 对下载工具失败尝试补 `has_attachments=true` 过滤后重试。
  - 修复动作写入 `execution_trace` 的 `refine` 阶段。
- 强化会话 memory：
  - 保存 `known_constraints`。
  - 保存模板字段映射经验 `field_mappings`。
  - 保存最近失败原因 `last_failure_reasons`。
  - 保存成功策略 `successful_strategies`。
  - 下一轮 planner context 注入这些结构化记忆。
- 扩展测试：
  - 覆盖未知业务字段被改写为安全全文检索。
  - 覆盖模板字段映射经验和成功策略进入 memory。
- 更新 README、用户手册和架构文档。

影响：
- 响应新增 `execution_observation`。
- `max_reflection_rounds > 0` 时，agent 会先尝试确定性修复，再考虑 LLM reflection。

验证：
- `python3 -m pytest tests/test_text2es_agent_service.py -q`
- `python3 -m pytest -q`
- `PYTHONPYCACHEPREFIX=/private/tmp/text2es_pycache python3 -m compileall service/text2es_agent_service.py api/routes.py api/schemas.py infrastructure/container.py`

## 2026-05-21 - Agent Query 增加多候选计划选择与任务拆解

类型：Feature / Docs / Test

背景：
- 第一版 agent query 仍是单计划执行，面对复杂自然语言查询时容易被一次 LLM 规划质量限制。
- 需要对应规划增强方向中的 `Task Decomposition` 和 `Multi-plan Selection`，让 LLM 显式拆任务，并让服务端从多个候选中选择更安全、更可执行的计划。

改动：
- 扩展 `service/text2es_agent_service.py`：
  - plan schema 新增可选 `subtasks`，用于描述任务拆解。
  - `agent_query(...)` 新增 `candidate_count`，最大 3。
  - 新增 planning strategies：`precision_first`、`recall_first`、`tool_augmented`。
  - 新增候选评分：优先选择校验错误少、query/tool/subtask 结构更完整、DSL size 合规的计划。
  - 响应新增 `plan_candidates`，记录每个候选的策略、评分、校验错误和计划内容。
- 扩展 `api/schemas.py` 和 `api/routes.py`：
  - `Text2ESAgentRequestBody` 新增 `candidate_count`。
- 更新 README、用户手册和架构文档。
- 扩展测试，覆盖非法候选与合法候选并存时选择合法候选执行。

影响：
- 默认 `candidate_count=1`，旧调用行为保持不变。
- 多候选会增加 LLM 调用次数，建议只在复杂查询或演示 agent 能力时启用。

验证：
- `python3 -m pytest tests/test_text2es_agent_service.py -q`
- `python3 -m pytest -q`
- `PYTHONPYCACHEPREFIX=/private/tmp/text2es_pycache python3 -m compileall service/text2es_agent_service.py api/routes.py api/schemas.py infrastructure/container.py`

## 2026-05-21 - 为 Agent Query 增加会话记忆

类型：Feature / Docs / Test

背景：
- 第一版 `/text2es/agent-query` 已具备计划、执行、工具调用、空结果反思和总结能力，但请求之间没有记忆，仍难以处理“只要 cif 文件”这类依赖上一轮条件的追问。
- 项目中已存在 `ConversationRepository` 和 SQLite 表结构，可作为轻量会话记忆存储。

改动：
- 扩展 `Text2ESAgentService.agent_query(...)`：
  - 新增 `session_id` 和 `reset` 参数。
  - 当请求携带 `session_id` 时，读取最近会话记忆并注入 planner context。
  - 每轮结束后保存问题、状态、答案、计划摘要、结果观察、工具 alias 和校验错误。
  - 限制最多保留最近 8 轮，避免 prompt 上下文无界增长。
- 扩展 `infrastructure/container.py`：
  - 创建 SQLite-backed `ConversationRepository`。
  - 注入 `Text2ESAgentService`。
- 扩展 `api/schemas.py` 和 `api/routes.py`：
  - `Text2ESAgentRequestBody` 新增 `session_id` 和 `reset`。
- 更新 README、用户手册和架构文档，补充多轮调用示例。
- 扩展测试，覆盖同一 `session_id` 下记忆持久化和下一轮 planner context 注入。

影响：
- 未传 `session_id` 时，`agent-query` 行为保持单轮无状态。
- 传入 `reset=true` 会清空当前 `session_id` 的旧记忆后开始新一轮。
- 当前记忆是摘要式短期记忆，不会把历史 raw_results 全量塞入 prompt。

验证：
- `python3 -m pytest tests/test_text2es_agent_service.py -q`
- `python3 -m pytest -q`
- `PYTHONPYCACHEPREFIX=/private/tmp/text2es_pycache python3 -m compileall service/text2es_agent_service.py api/routes.py api/schemas.py infrastructure/container.py`

## 2026-05-21 - 增加受控 LLM Text2ES Agent Query 闭环

类型：Feature / Docs / Test

背景：
- 运行时当前只保留 `/text2es/llm-plan`，只能让 LLM 生成查询计划，无法体现 agent 的执行、观察、工具调用和反思闭环。
- 需要在不放开写操作、不绕过 DSL 安全边界的前提下，让 LLM 能从“回答/计划”升级为“规划并完成查询任务”。

改动：
- 扩展 `service/text2es_agent_service.py`：
  - 新增 `agent_query(...)`，执行 `plan -> validate -> search_dsl -> optional reflect -> read-only tools -> summarize`。
  - 支持空结果时最多受控反思重试，要求 LLM 生成更保守的修订计划。
  - 执行白名单只读工具：`get_record`、`get_attachment_info`、`get_attachment_metadata`、`build_attachment_download_url`。
  - 支持 `$results.<alias>.hits[0].source...` 结果引用解析。
  - 新增 summary schema，将压缩后的查询结果、工具结果和 trace 交给 LLM 生成最终 `answer`。
- 扩展 `api/schemas.py` 和 `api/routes.py`：
  - 新增 `Text2ESAgentRequestBody`。
  - 新增 `POST /api/v1/text2es/agent-query`。
- 扩展 `infrastructure/container.py`：
  - 将 `RecordService` 和 `AttachmentService` 注入 `Text2ESAgentService`，作为只读工具依赖。
- 更新 `README.md`、`docs/user_manual.md`、`docs/architecture.md`。
- 扩展 `tests/test_text2es_agent_service.py`，覆盖执行、工具引用和空结果反思。

影响：
- `/text2es/llm-plan` 行为保持不变，仍只生成和校验计划。
- `/text2es/agent-query` 会执行安全校验通过的 DSL 和只读工具；`postprocess_python` 仍不执行。
- 工具层不开放新增、替换、删除附件等写操作。

验证：
- `python3 -m pytest tests/test_text2es_agent_service.py -q`
- `python3 -m pytest -q`
- `PYTHONPYCACHEPREFIX=/private/tmp/text2es_pycache python3 -m compileall service/text2es_agent_service.py api/routes.py api/schemas.py infrastructure/container.py`

## 2026-05-20 - 为 LLM Text2ES 增加只读 Tool 层

类型：Feature / Docs / Test

背景：
- 系统已有记录详情、附件元数据和附件下载等 API 能力，但自然语言查询链路之前只能执行 ES DSL、Python 后处理和 LLM 总结。
- 需要让 LLM 在受控边界内调用系统自身能力，例如“查到 cif 附件后返回下载链接”。

改动：
- 扩展 `service/text2es_agent_service.py`：
  - LLM plan schema 新增可选 `tool_calls`。
  - 新增白名单只读工具：`get_record`、`get_attachment_info`、`get_attachment_metadata`、`build_attachment_download_url`。
  - 支持工具参数引用 DSL 结果，例如 `$results.records.hits[0].source.attachment_ids[0]`。
  - 工具结果写入 `tool_results`，并传给最终 LLM summarizer。
- 扩展 `infrastructure/container.py`：
  - 将 `RecordService` 和 `AttachmentService` 注入 `Text2ESAgentService`，tool 执行继续复用业务服务层。
- 扩展 `tests/test_text2es_agent_service.py`：
  - 覆盖工具调用、结果引用解析、下载 URL 构造和非白名单工具拒绝。
- 更新 `README.md` 和 `docs/architecture.md`，补充工具列表、引用语法、返回字段和安全边界。

影响：
- 下载类工具只返回 stream URL，不把附件二进制内容塞入 JSON 响应。
- 当前 tool 层只开放只读能力，不支持新增、替换或删除附件。

验证：
- `python3 -m pytest tests/test_text2es_agent_service.py -q`
- `python3 -m pytest -q`

## 2026-05-19 - 打通 LLM Text2ES 最终总结链路

类型：Feature / Docs / Test

背景：
- 目标链路需要完整覆盖：Natural Language -> Planner (LLM) -> Generate ES DSL -> Execute DSL -> Get results -> LLM summarize -> Final Answer。

改动：
- 扩展 `service/text2es_agent_service.py`：
  - 新增 LLM summary schema 和 summary prompt。
  - DSL 执行和 Python 后处理后，将结果压缩为 summary payload，再调用同一个 OpenAI-compatible LLM 生成 `llm_summary`。
  - `answer` 现在来自 `llm_summary.answer`，保留 `raw_results`、`postprocess_result` 和 `execution_trace`。
- 更新 `tests/test_text2es_agent_service.py`：
  - fake LLM 支持 planner 与 summarizer 两次调用。
  - 覆盖 summarizer trace、最终 answer 和 postprocess timeout trace。
- 更新 `README.md` 和 `docs/architecture.md`，同步新链路和返回字段。

影响：
- API 响应新增 `llm_summary` 字段，`answer` 语义调整为最终总结结果。

验证：
- `python3 -m pytest tests/test_text2es_agent_service.py -q`
- `python3 -m pytest -q`

## 2026-05-19 - 增加持久化多轮 Text2ES 会话 Agent

类型：Feature / Docs / Test

背景：
- 现有 `Text2ESAgentService` 只能在单次请求内执行“计划 -> 执行 -> 观察 -> 修复”，没有会话记忆。
- 项目需要体现会自主反思、多轮对话推进的 Text2ES agent：用户第二轮补充“只要 cif 文件”时，应继承上一轮“水稳定性数据”的查询条件。
- 会话状态需要持久化，避免服务实例重建后丢失 `session_id` 对应的查询上下文。

改动：
- 新增 `service/conversational_text2es_agent_service.py`：
  - 定义 `ConversationState` 和 `ConversationTurn`。
  - 按 `session_id` 恢复上一轮 `query_plan`、`search_request`、`result` 和 turn history。
  - 识别新查询与补充条件，支持将后续消息合并到上一轮 `Text2ESQueryPlan`。
  - 执行搜索后，如果结果为空，写入 `reflect` trace，并按受控 repair policy 修复后重试。
  - 每轮结束返回 `status`、`answer`、`query_plan`、`search_request`、`result`、`agent_trace` 和 `memory`。
- 新增 `repository/conversation_repository.py`：
  - 支持 SQLite 或内存后端。
  - 提供 `get()`、`save()`、`clear()`。
- 扩展 `infrastructure/sqlite_db.py`：
  - 新增 `text2es_conversation_sessions(session_id, payload_json, updated_at)`。
- 扩展 `api/schemas.py`：
  - 新增 `Text2ESConversationRequestBody`，字段包括 `message`、`session_id`、`size`、`offset`、`context`、`reset`。
- 扩展 `api/routes.py`：
  - 新增 `POST /api/v1/text2es/conversation`。
- 扩展 `infrastructure/container.py`：
  - 创建 SQLite-backed `ConversationRepository`。
  - 注入 `ConversationalText2ESAgentService`。
- 更新 `README.md`、`docs/user_manual.md` 和 `docs/architecture.md`，补充接口、流程、持久化表和当前边界。

影响：
- 新增多轮会话接口，不移除旧 `/text2es/plan`、`/text2es/query`、`/text2es/agent-query`。
- 会话状态保存到 `APP_DB_PATH` 对应的 SQLite 数据库；同一个 `session_id` 可在服务重启后恢复。
- 多实例部署时，需要共享 SQLite 文件或改造为集中式 session store。

验证：
- 新增测试覆盖：
  - 多轮继承上一轮 `query_text` 后追加附件过滤。
  - 多轮补充样品字段后，空结果触发 `reflect` 并将 `eq` 放宽为 `contains`。
  - 使用同一个 SQLite `ConversationRepository` 的第二个 service 实例可恢复第一实例写入的 session。
- 全量测试通过：`cd text2es_search && python -m pytest tests`，结果为 `19 passed`。

后续：
- 可将会话修复策略拆成独立 policy，方便实验 ablation。
- 可增加基于 LLM 的 reflection/verifier，但执行仍应保留 `Text2ESQueryPlan` 和 `SearchService` 安全边界。
- 可增加会话过期、会话列表、会话删除 API 和审计日志。

## 2026-05-19 - 增加 LLM Text2ES 研究版链路

类型：Feature

背景：
- 项目已有规则版 Text2ES、schema-aware `QueryPlan` 校验和 execution-guided agent，但缺少真实 LLM runtime 调用、受控 raw ES DSL、aggregation、多 index 查询和 Python post-processing。
- 本次目标是增加独立研究版接口，不改变原有 `/text2es/plan`、`/text2es/query` 和 `/text2es/agent-query` 行为。

改动：
- 在 `infrastructure/config.py` 中新增 LLM 与 Text2ES DSL 配置：
  - `LLM_API_KEY`
  - `LLM_BASE_URL`
  - `LLM_MODEL`
  - `LLM_TIMEOUT_SECONDS`
  - `LLM_MAX_RETRIES`
  - `TEXT2ES_ALLOWED_ES_INDICES`
  - `TEXT2ES_DSL_MAX_SIZE`
  - `TEXT2ES_POSTPROCESS_TIMEOUT_SECONDS`
- 新增 `infrastructure/llm_client.py`：
  - 定义 `LLMClient` 协议。
  - 实现 `OpenAICompatibleLLMClient`，直接调用 `/chat/completions`，使用 JSON Schema response format。
  - 当 `LLM_API_KEY` 或 `LLM_MODEL` 缺失时返回配置错误。
- 扩展 `repository/index_repository.py`：
  - `IndexRepository` 新增 `search_dsl()` 和 `get_mapping()`。
  - Elasticsearch 后端通过 `client.search(index, body)` 和 `indices.get_mapping()` 实现。
  - in-memory 后端实现测试用最小 DSL：`match_all`、`term`、`terms`、`match`、`multi_match`、`bool`，以及 `terms`、`value_count/count`、`avg`、`min`、`max`、`sum` 聚合。
- 新增 `service/text2es_agent_service.py`：
  - 构造 schema context。
  - 调用 LLM 生成结构化计划。
  - 校验 index 白名单、DSL 顶层 key、禁用 DSL key、`size` 上限和 `from`。
  - 执行单/多 index DSL 查询。
  - 使用本地 Python 子进程执行可信 post-processing，并记录 stdout、stderr、exit code 和 timeout。
- 在 `api/schemas.py` 中新增 `Text2ESLLMRequestBody`。
- 在 `api/routes.py` 中新增：
  - `POST /api/v1/text2es/llm-plan`
- 在 `infrastructure/container.py` 中挂载 `llm_client` 和 `text2es_agent_service`。
- 更新 `README.md` 和 `docs/architecture.md`。
- 新增 `tests/test_text2es_agent_service.py`。

影响：
- 原有规则版 Text2ES 和 agent 接口行为不变。
- 新 LLM 研究版接口允许执行受控 raw ES DSL，但服务端会先校验 index 白名单和 DSL 安全边界。
- `postprocess_python` 是可信环境执行，有子进程 timeout，但不是安全沙箱，不应暴露给不可信用户。

验证：
- 全量测试通过：`python3 -m pytest -q`，结果为 `16 passed`。

后续：
- 增加更完整的 ES DSL 子集与错误反馈修复。
- 增加候选计划多采样与 verifier/reranker。
- 针对 Text-to-ES Bench 的 LED/BirdES 输入输出格式增加评测入口。

## 2026-05-19 - 更新项目架构文档

类型：Docs

背景：
- 需要维护一份基于真实代码的系统级架构文档，避免后续写 Text2ES、agent 或 LLM 接入代码时不清楚已有模块边界。
- 现有 `docs/architecture.md` 已覆盖导入、搜索、附件和模板字段索引，但缺少新加入的 Text2ES QueryPlan 与 execution-guided agent 链路。

改动：
- 更新 `docs/architecture.md`：
  - 补充更新时间。
  - 在项目概览、技术栈、核心功能、API 层、Domain 层、Service 层中加入 Text2ES 与 agent 相关模块。
  - 新增 `Text2ESQueryPlan` 数据结构说明。
  - 新增 Text2ES Plan Flow、Text2ES Query Flow、Text2ES Agent Flow。
  - 在模块关系中明确 `Text2ESService`、`SearchService`、`Text2ESAgentService` 的依赖边界。
  - 在当时的 Current Boundaries 中明确尚未接入 LLM runtime、多轮会话持久化、aggregation / multi-index join / post-processing Python 链路；这些边界后来已有部分功能补齐，详见后续变更记录。

影响：
- 不改变运行时代码。
- 后续新增 LLM structured planner、verifier/reranker 或 ES DSL 生成能力时，应先对照该架构文档，避免绕过 `QueryPlan` 与 `SearchService` 安全边界。

验证：
- 全量测试通过：`python3 -m pytest -q`，结果为 `9 passed`。

后续：
- 每次新增主要 API、service、repository、索引字段或 Text2ES/agent 行为时，同步更新 `docs/architecture.md` 和本变更日志。

## 2026-05-19 - 增加 Execution-guided Text2ES Agent

类型：Feature

背景：
- 现有 Text2ES 已有规则 Planner、Schema-aware `QueryPlan` 校验和受控 `SearchService` 执行链路。
- 为了对应 Text-to-ES Agent 方向，需要在不放开任意 ES DSL 执行权限的前提下，引入“计划 -> 执行 -> 观察 -> 修复”的 agent loop。

改动：
- 新增 `service/text2es_agent_service.py`：
  - 调用现有 `Text2ESService.plan()` 生成受控查询计划。
  - 调用 `SearchService.search_records()` 执行计划。
  - 当结果为空时，按受控策略修复查询计划并重试。
  - 返回 `agent_trace`，记录 plan、execute、repair 每一步。
- 在 `infrastructure/container.py` 中挂载 `text2es_agent_service`。
- 在 `api/routes.py` 中新增 `POST /api/v1/text2es/agent-query`。
- 更新 `tests/test_text2es_service.py`：
  - 覆盖字段值过度捕获后的 agent 修复。
  - 覆盖无法校验通过时返回 clarification trace。
- 更新 `README.md` 中 Text2ES 查询说明和接口清单。

当前支持的修复策略：
- 字段值过度捕获时，修剪如 `ZIF 的水稳定性` 这类尾部描述。
- 精确字段匹配为空时，将 `eq` 放宽为 `contains` 后重新执行。
- 结构化过滤存在但全文关键词过度约束时，暂时移除残留全文关键词后重试。

影响：
- 新 agent 接口不破坏原 `/text2es/plan`、`/text2es/query`、`/records/search` 行为。
- Agent 仍通过 `QueryPlan` 和 `SearchService` 执行，不接受用户或模型提供的裸 ES DSL。
- 该功能可作为后续接入 LLM structured planner、verifier/reranker 和多轮修复的稳定外壳。

验证：
- 全量测试通过：`python3 -m pytest -q`，结果为 `9 passed`。

后续：
- 将 repair policy 拆成独立策略类，便于 ablation。
- 增加候选计划多采样和 verifier/reranker。
- 增加 Elasticsearch 异常信息驱动的字段类型、keyword/text 和聚合修复。

## 2026-05-19 - 增加 Text2ES Schema-aware QueryPlan 校验

类型：Feature

背景：
- 当前 Text2ES 规则 Planner 可以生成 `field_filters`，但此前缺少独立校验层。
- 当 Planner 生成的模板字段没有实际映射时，系统会继续交给 `SearchService` 执行，通常得到空结果，用户难以判断是无数据还是字段解析错误。
- 该改动对应 Text-to-ES Agent 中“索引元数据检索 + QueryPlan 校验”的一部分。

改动：
- 扩展 `domain/query_plan.py` 中的 `Text2ESQueryPlan`：
  - 新增 `validation_errors`
  - 新增 `schema_context`
- 在 `service/text2es_service.py` 中新增 `_validate_plan()`：
  - 检查过滤字段是否在允许的索引过滤字段集合内。
  - 检查 `field_filters` 是否为合法列表。
  - 通过 `TemplateIndexRepository.search_field_mappings()` 校验模板字段是否存在真实映射。
  - 将字段映射结果压缩写入 `schema_context.template_fields`，供 `/text2es/plan` 返回。
  - 当字段无映射时写入 `validation_errors`，并设置 `need_clarification=true`。
  - 对数值比较操作检查字段类型，避免在非数值字段上使用 `gt/gte/lt/lte`。
- 更新 `tests/test_text2es_service.py`：
  - 验证正常字段过滤会返回 schema context。
  - 验证未映射字段如 `材料为 Ni` 会被拦截，不再执行搜索。

影响：
- `/api/v1/text2es/plan` 返回更丰富，可展示字段实际映射到哪些模板路径。
- `/api/v1/text2es/query` 在计划校验失败时不会继续执行查询，而是返回澄清提示和 `validation_errors`。
- 该改动不影响原有 `/records/search` 接口。

验证：
- 全量测试通过：`python3 -m pytest -q`，结果为 `7 passed`。

后续：
- 将 `_validate_plan()` 进一步拆分为独立 `QueryPlanValidator`。
- 将硬编码允许字段集合迁移到 Schema Catalog。
- 增加字段相似度推荐，帮助用户从无映射字段跳转到可用字段。

## 2026-05-19 - Text2ES 规则 Planner 局限性分析

类型：Analysis

背景：
- 当前 Text2ES 是规则版 Planner，优点是确定性强、可控、易测试，可以快速接入现有 `SearchService`。
- 规则版实现不具备完整自然语言理解能力，适合作为 MVP 和后续 LLM Planner 的受控中间层基线。

当前限制：
- 语义理解有限：只能识别预设规则中的表达，例如 `样品名称为 ...`、`带 cif 文件`、`方法为 ...`。换一种说法、同义词、缩写或口语表达可能无法识别。
- 字段别名有限：字段别名目前硬编码在 `service/text2es_service.py` 的 `_FIELD_ALIASES` 和 `_STANDARD_FIELD_PHRASES` 中，没有独立的可维护 Schema Catalog。
- 模板字段匹配依赖字段名表面文本：Planner 从 `TemplateIndexRepository` 读取字段名后做字符串匹配，不能理解字段含义、单位、业务口径或跨模板语义等价关系。
- 歧义处理较弱：当用户说“稳定性最好”“性能最高”“结构文件”等模糊问题时，系统还不能稳定追问“按哪个指标/字段/附件类型判断”。
- 查询意图有限：当前主要支持 `search` 和简单 `count`，尚未支持真正的 ES aggregation、top-k 指标排序、date histogram、趋势分析、对比分析。
- 数值和时间解析不足：虽然字段值过滤支持 `gt/gte/lt/lte` 运算符，但 Planner 还不能稳定解析“最近 7 天”“上个月”“大于 100 MPa”“温度 300K 到 500K”等复杂表达。
- 文件查询能力有限：当前支持按附件扩展名和是否有附件过滤，尚未支持 MIME、dangling 状态、图片类型、文件名模糊匹配、文件内容检索。
- 多轮上下文当时尚未持久化：这是本次分析时的限制；后续已通过 `ConversationRepository` 和 `/text2es/conversation` 补齐 SQLite 会话存储、历史问题继承和反思修复。
- QueryPlan 校验层较薄：目前依赖已有 `SearchService` 和 repository 边界，没有独立的 `QueryPlanValidator` 来统一检查字段白名单、size 上限、权限过滤、查询成本。
- 权限与安全尚未生产化：项目整体尚未实现认证、鉴权、租户过滤、敏感字段屏蔽和审计日志；Text2ES 也尚未自动注入权限过滤。
- 结果解释较简单：`explanation` 主要拼接规则命中的解释文本，尚不能解释字段匹配路径、模板候选、空结果原因或建议放宽条件。
- 索引粒度仍是 `RecordObject`：当前普通索引文档以记录为粒度聚合多个 meta，适合当前搜索服务，但对 meta 级结果排序、meta 级高亮、meta 级统计会有天然限制。
- 新索引字段需要重建：`attachment_extensions`、`has_attachments`、`meta_methods` 等新增字段需要重新导入并设置 `recreate_index=true` 后才能在 Elasticsearch 后端生效。
- 规则之间仍可能冲突：虽然已修复短字段过度匹配，但复杂句子中仍可能出现字段片段消费不准确、多个条件边界切分错误、全文关键词残留不理想等问题。

影响：
- 当前实现适合演示和验证“受控 Text2ES Pipeline”思路，不适合直接承担开放域自然语言查询。
- 对高频、格式相对固定的科研数据查询可用性较好；对模糊分析型、统计型、跨模板语义型问题覆盖不足。
- 后续接入 LLM 时，仍应保留 `Text2ESQueryPlan` 和 `SearchService` 作为安全边界，避免 LLM 直接生成并执行任意 ES DSL。

改进方向：
- 建立独立 Schema Catalog，维护字段别名、描述、单位、样本值、可聚合性和敏感级别。
- 增加 `QueryPlanValidator`，统一校验字段、操作符、分页大小、权限过滤和查询成本。
- 将规则 Planner 升级为 hybrid planner：规则优先处理确定模式，LLM structured output 处理复杂语义和追问。
- 增加 clarification 机制，对“最好”“最高”“性能”“稳定性”“结构文件”等模糊表达主动追问。
- 扩展 `IndexRepository` aggregation 能力，支持 terms、sum、avg、min、max、date histogram 等统计查询。
- 增加 session repository，支持多轮上下文继承和追问状态恢复。
- 增强 Explainer，解释字段映射、模板路径、过滤条件、空结果原因和放宽建议。
- 评估是否引入 meta 粒度索引，以支持 meta 级高亮、排序、统计和更精细的结果解释。

验证：
- 本条为设计分析记录，无代码改动。
- 当前 Text2ES 回归测试仍以 `tests/test_text2es_service.py` 为主。

## 2026-05-18 - 增加 Text2ES 受控查询入口

类型：Feature

背景：
- 项目已有 `SearchService`、`TemplateIndexRepository`、`IndexRepository` 等受控搜索底座。
- Text2ES 不应让模型或用户直接执行任意 ES DSL，而应先生成受控中间查询计划，再复用现有搜索服务执行。

改动：
- 新增 `domain/query_plan.py`，定义 `Text2ESQueryPlan`。
- 新增 `service/text2es_service.py`，实现规则版自然语言 Planner。
- 在 `infrastructure/container.py` 中挂载 `text2es_service`。
- 在 `api/schemas.py` 中新增 `Text2ESRequestBody`。
- 在 `api/routes.py` 中新增：
  - `POST /api/v1/text2es/plan`
  - `POST /api/v1/text2es/query`

当前支持的自然语言能力：
- 模板字段过滤，例如 `样品名称为 ZIF-1003`。
- 附件类型过滤，例如 `带 cif 文件`、`有 pdf 附件`。
- 身份维度过滤，例如 `template_id`、`project_id`、`subject_id`、`user_id`。
- meta 字段过滤，例如 `方法为 实验`、`来源为 引用`、`贡献者为 宋泽阳`。
- 数量统计，例如 `统计水稳定性数据数量`。

影响：
- 新增 API 不破坏原有 `/records/search` 行为。
- Text2ES 当前调用现有 `SearchService.search_records()`，不会直接执行裸 ES DSL。
- Text2ES 当前是规则版 Planner，后续可保持 `QueryPlan` 结构不变并接入 LLM Planner。

验证：
- 新增 `tests/test_text2es_service.py`。
- 全量测试通过：`python3 -m pytest -q`，结果为 `6 passed`。

后续：
- 增加多轮上下文管理。
- 增加 LLM structured output Planner。
- 增加 QueryPlan Validator。
- 增加结果解释器的字段命中说明。

## 2026-05-18 - 增强附件与 meta 字段索引

类型：Feature

背景：
- Text2ES 高频问题会涉及“带 cif/pdf/xlsx 文件的数据”、“方法为实验的数据”等表达。
- 原始索引文档只有 `attachment_summary`，无法直接用 `attachment_extensions`、`has_attachments` 等字段过滤。

改动：
- 在 `service/import_service.py` 的 `_build_index_doc()` 中新增可检索字段：
  - `attachment_file_names`
  - `attachment_extensions`
  - `has_attachments`
  - `meta_methods`
  - `meta_sources`
  - `meta_contributors`
  - `meta_reviewers`
- 在 `repository/index_repository.py` 的 Elasticsearch mapping 中新增对应字段。

影响：
- Elasticsearch 后端需要重新导入并设置 `recreate_index=true`，新字段才会写入真实索引。
- `in-memory` 后端只需重新导入数据。
- 原有查询字段保持兼容。

验证：
- Text2ES 附件扩展名过滤测试覆盖 `attachment_extensions = cif`。
- 全量测试通过：`python3 -m pytest -q`，结果为 `6 passed`。

后续：
- 支持按附件 MIME、dangling 状态、图片类型过滤。
- 支持附件文件名模糊搜索。

## 2026-05-18 - 修复 Text2ES 模板字段过度匹配

类型：Fix

背景：
- 在真实模板字段较多时，规则 Planner 会把短字段名或子串字段名误识别为查询条件。
- 示例问题 `查找样品名称为 ZIF-1003 且带 cif 文件的水稳定性数据` 曾生成多余字段过滤，如 `样品名`、`名称`、`数据`、`1`、`c`、`F` 等。

改动：
- 调整 `service/text2es_service.py` 的模板字段抽取逻辑：
  - 长字段优先。
  - 命中字段后消费对应文本片段，避免重复子串匹配。
  - 模板字段过滤必须包含明确操作和值。
  - 跳过过短字段名，尤其是单字符 ASCII 字段。
- 更新 `tests/test_text2es_service.py`，加入短字段干扰场景回归测试。

影响：
- Text2ES 生成的 `field_filters` 更收敛。
- 对 `样品名称为 ZIF-1003` 这类明确条件仍正常生成字段过滤。

验证：
- 全量测试通过：`python3 -m pytest -q`，结果为 `6 passed`。

## 2026-05-18 - 更新 README 的 Text2ES 使用说明

类型：Docs

背景：
- 项目新增 Text2ES API 和测试后，README 中原有 API 一览、常用过滤字段、测试说明已不完整。

改动：
- 在 `README.md` 中补充 Text2ES 功能说明。
- 增加 `/api/v1/text2es/plan` 和 `/api/v1/text2es/query` 示例。
- 增加 `attachment_extensions`、`has_attachments`、`meta_methods` 等新过滤字段说明。
- 修正测试说明为 `python3 -m pytest -q`。

影响：
- README 可作为当前功能的快速上手文档。

验证：
- 全量测试通过：`python3 -m pytest -q`，结果为 `6 passed`。

后续：
- 将 Text2ES 详细使用说明同步到 `docs/user_manual.md`。
