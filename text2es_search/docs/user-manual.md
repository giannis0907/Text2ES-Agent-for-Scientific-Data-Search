# Text2ES Search 使用手册

## 1. 服务用途

Text2ES Search 提供科学数据记录的导入、全文检索、记录详情查询、模板查询、附件下载和 Text2ES 自然语言查询能力。服务通过 FastAPI 暴露 HTTP API，接口前缀是 `/api/v1`。

## 2. 运行前准备

### Python 依赖

仓库提供 `requirements.txt`。在实际启动服务的 Python 环境中安装：

```bash
python -m pip install -r requirements.txt
```

如果使用 Conda，先激活目标环境：

```bash
conda activate ObjectSearch
python -m pip install -r requirements.txt
python -c "import uvicorn, boto3, elasticsearch; print('ok')"
```

如果你的环境名是 `ObjectService`，把命令中的 `ObjectSearch` 替换成 `ObjectService`。

`requirements.txt` 包含 FastAPI、Uvicorn、Pydantic、Elasticsearch Python client 和 boto3。即使本地调试使用 `USE_IN_MEMORY_INDEX=true`，保留完整依赖也能避免切换到 RustFS/Elasticsearch 时再次补包。

### 输入数据目录

导入服务要求 `export_root` 下存在以下文件：

- `templates.json`
- `users.json`
- `projects_subjects.json`
- `category_tree.json`
- `datasets/` 目录，或通过请求体传入单独的 `datasets_dir`

默认路径来自 `infrastructure/config.py`。这些路径位于项目根目录，而不是 `text2es_search/` 代码包内：

- `EXPORT_ROOT` 默认是项目根目录下的 `data/export_18withFiles`
- `MEDIA_ROOT` 默认是项目根目录下的 `data/media`

附件路径从原始数据中的 `files[].path` 读取，并相对于 `MEDIA_ROOT` 解析。

## 3. 配置项

服务通过环境变量配置，默认值定义在 `infrastructure/config.py`。

### 应用配置

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `APP_NAME` | `text2es-search` | FastAPI 应用名 |
| `APP_ENV` | `dev` | 应用环境标识 |
| `LOG_LEVEL` | `INFO` | 日志级别；设为 `DEBUG` 时会输出 Text2ES 完整 trace 日志 |
| `APP_HOST` | `0.0.0.0` | Uvicorn 监听地址 |
| `APP_PORT` | `8001` | Uvicorn 监听端口 |
| `APP_DB_PATH` | 项目根目录 `runtime/state.sqlite3` | SQLite 状态库路径，保存导入状态、模板索引、附件缓存和 Text2ES 会话历史 |
| `IMPORT_BATCH_SIZE` | `500` | 批量写入索引的文档数 |

### 数据路径

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `EXPORT_ROOT` | 项目根目录 `data/export_18withFiles` | 导出数据根目录 |
| `MEDIA_ROOT` | 项目根目录 `data/media` | 附件媒体文件根目录 |
| `OBJECT_STORAGE_ROOT` | 项目根目录 `runtime/object_store` | 本地对象存储根目录 |

### 搜索索引

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `USE_IN_MEMORY_INDEX` | `false` | 为 true 时使用内存索引 |
| `ES_URL` | `http://localhost:9200` | Elasticsearch 地址 |
| `ES_INDEX_NAME` | `multi_object_records` | Elasticsearch 索引名 |
| `ES_USERNAME` | 空 | Elasticsearch 用户名 |
| `ES_PASSWORD` | 空 | Elasticsearch 密码 |

### 对象存储

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `OBJECT_STORAGE_BACKEND` | `localfs` | `rustfs` 时使用 RustFS/S3，其他值使用本地文件系统 |
| `RUSTFS_ENDPOINT_URL` | `http://127.0.0.1:9000` | RustFS/S3 endpoint |
| `RUSTFS_BUCKET` | `multi-object-records` | RustFS bucket |
| `RUSTFS_REGION` | `us-east-1` | RustFS region |
| `RUSTFS_ACCESS_KEY` | 空 | RustFS access key |
| `RUSTFS_SECRET_KEY` | 空 | RustFS secret key |
| `RUSTFS_SESSION_TOKEN` | 空 | RustFS session token |
| `RUSTFS_VERIFY_SSL` | `true` | 是否校验证书 |
| `RUSTFS_ADDRESSING_STYLE` | `path` | S3 addressing style |
| `RUSTFS_AUTO_CREATE_BUCKET` | `true` | 启动时是否自动创建 bucket |

## 4. 启动服务

### 使用内存索引启动

适合本地调试，不需要 Elasticsearch。内存索引只存在于当前进程内，服务重启后需要重新导入。

```bash
USE_IN_MEMORY_INDEX=true python .
```

也可以显式使用 Conda 环境中的 Python：

```bash
/opt/anaconda3/envs/ObjectSearch/bin/python .
```

### 使用 Elasticsearch 启动

需要 Elasticsearch 可访问，并且已安装 `elasticsearch` Python 包。

```bash
ES_URL=http://localhost:9200 ES_INDEX_NAME=multi_object_records python .
```

### 指定端口和本地对象存储目录

```bash
APP_HOST=127.0.0.1 APP_PORT=8001 OBJECT_STORAGE_ROOT=../runtime/object_store python .
```

### 与 SingleObjectSearch 同时运行

SingleObjectSearch 默认 API 端口是 `8000`，Text2ES Search 默认 API 端口是 `8001`。Elasticsearch `9200` 和 RustFS `9000` 是共享基础服务端口；两个项目通过不同的 Elasticsearch index 和 RustFS bucket 隔离数据。

| 项目 | API 地址 | ES index | RustFS bucket |
| --- | --- | --- | --- |
| SingleObjectSearch | `http://127.0.0.1:8000` | `single_object_records` | `single-object-records` |
| Text2ES Search | `http://127.0.0.1:8001` | `multi_object_records` | `multi-object-records` |

## 5. 基础检查

### 健康检查

```bash
curl http://127.0.0.1:8001/api/v1/health
```

返回内容包含：

- `status`
- `index`
- `last_import`

`index.backend` 会显示当前使用的是 `in-memory` 还是 `elasticsearch`。

### 查看导入进度

```bash
curl http://127.0.0.1:8001/api/v1/import/progress
```

返回内容包含：

- `running`
- `current`
- `last_import`

当前导入实现是同步执行；导入请求未返回前，进度接口只有在另一个请求中访问时才有意义。

### 查看最近一次导入结果

```bash
curl http://127.0.0.1:8001/api/v1/import/stats
```

## 6. 导入数据

### 使用默认路径导入

```bash
curl -X POST http://127.0.0.1:8001/api/v1/import \
  -H 'Content-Type: application/json' \
  -d '{"recreate_index": true}'
```

默认读取：

- `EXPORT_ROOT` 指向的目录
- `EXPORT_ROOT/datasets/*.json`

### 指定导入路径

```bash
curl -X POST http://127.0.0.1:8001/api/v1/import \
  -H 'Content-Type: application/json' \
  -d '{
    "export_root": "/absolute/path/to/export_root",
    "datasets_dir": "/absolute/path/to/datasets",
    "recreate_index": true
  }'
```

`datasets_dir` 可省略；省略时使用 `export_root/datasets`。

### 导入结果说明

导入接口返回 `stats`。常用字段包括：

- `dataset_files_total`：发现的数据集 JSON 文件数
- `dataset_files_processed`：成功读取并处理的文件数
- `rows_total`：处理的原始行数
- `records_total`：生成的记录数
- `metas_total`：生成的 meta 数
- `templates_total`：模板数
- `dangling_attachment_count`：媒体根目录下找不到的附件数量
- `content_uuid_refs_total`：content 中提取到的 UUID 引用数
- `content_uuid_unresolved_count`：content 引用但未在当前 meta 文件列表中解析到的 UUID 数
- `image_flag_mismatch_count`：原始图片标记与路径推断结果不一致的数量
- `es_indexed_docs` / `es_docs_written`：写入索引的文档数
- `warnings`：导入期间收集的告警，最多保存 `ImportStats.warning_limit` 条

## 7. 模板查询

### 查询模板列表

```bash
curl http://127.0.0.1:8001/api/v1/templates
```

### 按标题关键词过滤

```bash
curl 'http://127.0.0.1:8001/api/v1/templates?keyword=material'
```

过滤逻辑在 `TemplateService.list_templates()` 中实现，只对模板标题做大小写不敏感匹配。

### 查询模板详情

```bash
curl http://127.0.0.1:8001/api/v1/templates/123
```

未找到时返回统一错误结构，错误码为 `NOT_FOUND`。

## 8. 记录搜索

### 全文搜索

```bash
curl -X POST http://127.0.0.1:8001/api/v1/records/search \
  -H 'Content-Type: application/json' \
  -d '{
    "query": "perovskite",
    "size": 20,
    "offset": 0
  }'
```

Elasticsearch 后端会搜索以下字段：

- `meta_titles`
- `meta_abstracts`
- `meta_keywords`
- `meta_text`
- `content_text`
- `template_title`

内存索引后端会在整条索引文档的 JSON 字符串中做包含匹配。

### 带过滤条件搜索

```bash
curl -X POST http://127.0.0.1:8001/api/v1/records/search \
  -H 'Content-Type: application/json' \
  -d '{
    "query": "solar",
    "filters": {
      "template_id": "123",
      "key_scope_flag": "public"
    },
    "size": 10,
    "offset": 0
  }'
```

过滤字段必须对应索引文档中的字段名。常用字段包括：

- `record_id`
- `user_id`
- `template_id`
- `project_id`
- `subject_id`
- `key_user_id`
- `key_template_id`
- `key_project_id`
- `key_subject_id`
- `key_scope_flag`
- `key_vis_flag`
- `attachment_ids`

### 搜索返回字段

搜索接口返回：

- `total`
- `items[].record_id`
- `items[].record_object_key`
- `items[].score`
- `items[].key`
- `items[].template_title`
- `items[].meta_titles`
- `items[].attachment_ids`
- `items[].attachment_summary`

## 9. Text2ES Agent 计划与查询

`POST /api/v1/text2es/llm-plan` 只生成结构化计划并做安全校验。虽然接口名保留 `llm-plan`，当前计划已经不是简单的“自然语言到 ES DSL”，而是先生成数据操作计划，再由服务端做确定性安全编译。

```bash
curl -X POST http://127.0.0.1:8001/api/v1/text2es/llm-plan \
  -H 'Content-Type: application/json' \
  -d '{
    "question": "统计每种附件类型的数据量",
    "indices": ["multi_object_records"]
  }'
```

这个接口不会直接执行用户输入的 DSL，也不会运行 `postprocess_python`。服务端会返回：

- `llm_plan`：模型生成的结构化查询计划。
- `llm_plan.operation_plan`：标准数据操作计划，包含操作对象层级、操作类型、范围、模板/字段/附件过滤、下载选择、所需工具、确认要求和解释。
- `schema_context`：允许查询的 index mapping 和模板字段索引摘要。
- `validation_errors`：index 白名单和 DSL 安全校验错误。
- `execution_trace`：当前保留为空数组。

`POST /api/v1/text2es/agent-query` 会在同一安全边界下执行计划、只读工具和最终总结：

```bash
curl -X POST http://127.0.0.1:8001/api/v1/text2es/agent-query \
  -H 'Content-Type: application/json' \
  -d '{
    "question": "查找水稳定性数据，并返回第一条记录的附件下载链接",
    "indices": ["multi_object_records"],
    "max_reflection_rounds": 1,
    "candidate_count": 2
  }'
```

默认返回面向用户的精简结构，包含 `answer`、用户可读的 `search_plan`、精简 `results`、精简 `tool_results`、`warnings` 和 `trace_id`。完整调试信息（`schema_context`、原始 `llm_plan`、`plan_candidates`、`raw_results`、`llm_summary`、`execution_observation`、`execution_trace`）会按 `trace_id` 写入 DEBUG 日志；如果需要接口直接返回完整调试包，在请求体中传 `"response_mode": "debug"`。如果查询结果全部为空，服务端最多按 `max_reflection_rounds` 进行受控反思重试。

Agent 查询的标准阶段包括：

```text
SCOPE_RESOLUTION -> INTENT_CLASSIFICATION -> SCHEMA_RESOLUTION
-> QUERY_PLANNING -> RECORD_SEARCH -> RESULT_REVIEW
-> ATTACHMENT_SELECTION -> DOWNLOAD_CONFIRMATION
-> DOWNLOAD_EXECUTION -> ANSWER_SUMMARY
```

不是每个请求都会走完整链路。普通记录查询通常停在 `ANSWER_SUMMARY`，附件查询会进入 `ATTACHMENT_SELECTION`，下载会在生成 URL 前进入 `DOWNLOAD_CONFIRMATION`。

`operation_plan.operation` 支持以下类型：

- `scope_resolution`
- `template_resolution`
- `field_query`
- `record_search`
- `attachment_search`
- `download`
- `aggregation`

`candidate_count` 最大为 3。大于 1 时，服务端会让 LLM 按不同策略生成多个候选计划，并选择校验通过且评分更高的计划执行。LLM 计划可包含 `subtasks` 字段，用于展示任务拆解。

Agent 查询还支持 LLM 后置确定性 planner。LLM 可以在计划里输出 `constraints`，服务端再把这些目标/约束编译成安全查询与只读工具，例如：

```json
{
  "constraints": [
    {
      "type": "file_extension",
      "field": "attachment_extensions",
      "operator": "eq",
      "value": "cif",
      "purpose": "只返回 cif 附件"
    },
    {
      "type": "need_download_url",
      "field": null,
      "operator": null,
      "value": true,
      "purpose": "为第一条结果生成下载链接"
    }
  ]
}
```

服务端会在 LLM 输出之后编译这些约束，并在 `plan_candidates[].planner_output` 中记录具体编译动作。

如果用户查询涉及模板业务字段，LLM 可以输出 `template_field` 约束：

```json
{
  "constraints": [
    {
      "type": "template_field",
      "field": "样品名称",
      "operator": "contains",
      "value": "ZIF",
      "purpose": "通过模板字段索引筛选样品名称"
    }
  ]
}
```

服务端会通过模板字段索引查到匹配记录，再编译成 `record_id` 过滤，避免把“样品名称”直接误当成 Elasticsearch 物理字段。

附件检索和下载规则：

- 附件检索先通过记录检索找到候选记录，再回源记录并展开 `files[]`。
- 候选附件会按扩展名、文件名关键词、图片标记、`dangling` 状态和可下载性过滤。
- 下载必须有明确 `file_id`；`dangling=true` 或对象内容不可读时不会生成下载 URL。
- 批量下载必须确认；MVP 单次确认上限为 20 个候选附件。
- 未确认时接口返回 `status=needs_confirmation`、候选附件和可用性报告。

确认下载示例：

```bash
curl -X POST http://127.0.0.1:8001/api/v1/text2es/agent-query \
  -H 'Content-Type: application/json' \
  -d '{
    "question": "下载这些 cif 文件",
    "indices": ["multi_object_records"],
    "confirm_download": true,
    "selected_file_ids": ["example-file-id"]
  }'
```

执行后自检与修复：

- `execution_observation.empty_results`：查询结果为空。
- `execution_observation.unknown_fields`：DSL 使用了 mapping 中不存在的字段。
- `execution_observation.tool_errors`：只读工具执行失败，例如附件缺失或引用无法解析。
- `execution_observation.too_many_results`：结果数量超过当前请求阈值。

服务端会优先做确定性修复，例如未知字段转安全全文检索、非严格 `term` 放宽为 `match`、下载失败时增加 `has_attachments=true`。如果仍无法修复，再触发 LLM reflection。

如果需要多轮追问，可以传入稳定的 `session_id`：

```bash
curl -X POST http://127.0.0.1:8001/api/v1/text2es/agent-query \
  -H 'Content-Type: application/json' \
  -d '{
    "session_id": "demo-session-1",
    "question": "查找水稳定性数据",
    "indices": ["multi_object_records"]
  }'

curl -X POST http://127.0.0.1:8001/api/v1/text2es/agent-query \
  -H 'Content-Type: application/json' \
  -d '{
    "session_id": "demo-session-1",
    "question": "只要 cif 文件，并返回下载链接",
    "indices": ["multi_object_records"]
  }'
```

第二轮会自动携带上一轮的最近问题、答案、计划摘要、约束、字段映射经验、失败原因、成功策略和结果观察。传入 `"reset": true` 可以清空该 `session_id` 的旧记忆后重新开始。

## 10. 记录详情

```bash
curl http://127.0.0.1:8001/api/v1/records/{dataset_id}
```

记录对象从对象存储中的 `records/{dataset_id}.json` 读取。返回内容包括：

- `record_id`
- `key`
- `dataset_id`
- `metas`
- `attachment_ids`

`metas[].content` 是导入时原样保存的结构化内容；`metas[].content_file_ids` 是从 content 中递归提取出的 UUID；`metas[].unresolved_content_file_ids` 是未能在当前 meta 文件列表中匹配到的 UUID。

## 11. 附件访问

### 查看附件信息

```bash
curl http://127.0.0.1:8001/api/v1/attachments/{file_id}
```

该接口返回附件元数据，并额外包含 `reference_count`，表示同一 `file_id` 的定位引用数量。

### 查看附件元数据

```bash
curl http://127.0.0.1:8001/api/v1/attachments/{file_id}/metadata
```

返回字段包括：

- `file_id`
- `dataset_id`
- `meta_id`
- `file_name`
- `original_relative_path`
- `abs_path`
- `object_key`
- `mime_type`
- `is_image`
- `inferred_image_type`
- `dangling`

### 下载附件

```bash
curl -L -o attachment.bin http://127.0.0.1:8001/api/v1/attachments/{file_id}/stream
```

如果导入时附件文件可读，服务优先从对象存储读取 `object_key` 对应的数据；如果对象存储中不存在但本地 `abs_path` 存在，则回退到本地文件。若 `dangling=true` 或两处都不存在，返回 `NOT_FOUND`。

## 12. 清理状态

### 清理默认缓存

```bash
curl -X POST http://127.0.0.1:8001/api/v1/admin/clear \
  -H 'Content-Type: application/json' \
  -d '{}'
```

`ClearRequestBody` 的默认值会清理：

- 搜索索引
- 导入统计
- SQLite 中的附件定位和附件元数据缓存

默认不会清理对象存储中的记录和附件对象。

### 连对象存储一起清理

```bash
curl -X POST http://127.0.0.1:8001/api/v1/admin/clear \
  -H 'Content-Type: application/json' \
  -d '{
    "es_index": true,
    "import_stats": true,
    "attachments": true,
    "object_store": true
  }'
```

`object_store=true` 会删除对象存储中的：

- `records/`
- `attachment_metadata/`
- `attachments/`
- `attachment_locators/`

## 13. 常见问题

### 启动时报 `elasticsearch package is not installed`

当前默认 `USE_IN_MEMORY_INDEX=false`，会创建 `ElasticsearchIndexRepository`。如果只是本地调试，使用：

```bash
USE_IN_MEMORY_INDEX=true python .
```

如果需要 Elasticsearch 后端，请安装 `elasticsearch` Python 包并确保 `ES_URL` 可访问。

### 导入后搜索不到数据

检查：

- `/api/v1/import/stats` 中 `es_indexed_docs` 是否大于 0
- `/api/v1/health` 中 `index.doc_count` 是否大于 0
- 是否使用内存索引并在导入后重启过服务
- 搜索 filters 是否使用了索引文档中真实存在的字段名

### 附件返回 `NOT_FOUND`

检查附件元数据：

```bash
curl http://127.0.0.1:8001/api/v1/attachments/{file_id}/metadata
```

如果 `dangling=true`，说明导入时 `MEDIA_ROOT` 下找不到原始文件。如果 `object_key` 为空，也说明导入时未保存附件二进制。

### `category_tree.json` 编码问题

代码在 `ImportService._load_reference_data()` 中先尝试 `gb18030`，再尝试 `utf-8`。实际使用的编码会被写入 `ImportStats.warnings`，格式为 `category_tree decoded with ...`。

### 记录详情存在但搜索不到

记录详情来自对象存储 `records/{dataset_id}.json`，搜索来自 Elasticsearch 或内存索引。可能原因包括索引被清理、服务重启导致内存索引丢失、导入时 `bulk_index` 失败或导入后使用了不同的索引配置。

## 14. 当前代码限制

- 未找到认证鉴权逻辑，所有 API 当前没有权限控制。
- 导入接口是同步执行，数据量大时 HTTP 请求会长时间占用。
- 已有 pytest 单元测试覆盖导入相关 repository、搜索、附件、Text2ES、会话记忆和 Text2ES Agent 受控执行链路。
- 多轮 Text2ES 会话状态持久化在 SQLite 中；多实例部署时需要共享同一个 `APP_DB_PATH` 或改造成集中式会话存储。
- `SearchRequestBody.size` 和 `offset` 没有在 schema 中设置最小值或最大值约束。
- 本手册仅基于当前代码行为编写；未在代码中出现的部署脚本、Docker 配置和外部运维流程均未假设。
