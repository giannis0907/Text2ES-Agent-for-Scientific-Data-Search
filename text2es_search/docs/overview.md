# Text2ES Search MVP

模板驱动 + 多对象存储 + Elasticsearch 检索 + Text2ES Agent 自然语言查询的可运行后端。系统从导出数据集中导入多对象科学数据记录，将完整 `RecordObject` 写入对象存储，将可检索字段写入 Elasticsearch 或内存索引，并支持按 `dataset_id` 回源完整记录、按 `file_id` 查询附件元数据与流式下载附件，以及通过 OpenAI-compatible API 执行受控的 Text2ES Agent 查询、附件定位、下载确认和结果总结。

## 功能范围

- 解析项目根目录 `data/export_18withFiles/datasets/*.json` 的行包装结构：`[]` 跳过，`[record_object]` 导入。
- 加载参考数据：`templates.json`、`users.json`、`projects_subjects.json`、`category_tree.json`。
- `category_tree.json` 采用多编码尝试（`gb18030`、`utf-8`）。
- 解析多维记录 key：`user_id`、`template_id`、`project_id`、`subject_id`、`scope_flag`、`vis_flag`。
- 校验 `scope_flag` 与 `vis_flag`，异常值写入导入统计 warning，不中断整体导入。
- 递归提取 `content` 中 UUID，并校验 `content -> files[].file_id` 引用完整性。
- 完整记录写入对象存储：`records/{dataset_id}.json`。
- 附件元数据写入对象存储：`attachment_metadata/{file_id}.json`。
- 附件二进制写入对象存储：`attachments/{file_id}`。
- 附件定位信息写入 SQLite 缓存，并额外保存兼容定位索引：`attachment_locators/{file_id}.json`。
- 构建检索索引文档（模板标题、meta 文本、content 文本、附件摘要）。
- 构建附件扩展名、附件文件名、方法、来源、贡献者、审核人等过滤字段。
- 提供基于 OpenAI-compatible API 的 Text2ES Agent 查询入口：自然语言 → 数据操作计划 → 确定性安全编译 → Elasticsearch DSL / 只读工具 → 执行观察与受控修复 → LLM summarize → final answer。
- 提供可追踪的 Text2ES Curriculum Evaluation 外层实验框架：自动生成 oracle-checked 任务、运行 debug agent、规则评分、失败归因、技能记忆、课程采样和学习曲线统计。详见 [evaluation-framework.md](evaluation-framework.md) 和 [evaluation-experiment-manual.md](evaluation-experiment-manual.md)。
- 支持对象存储后端：`localfs` 和 `rustfs`。
- 支持索引后端：`Elasticsearch` 和 `in-memory`（调试场景）。
- 导入过程提供进度与最终统计（`/import/progress`、`/import/stats`）。

## 技术栈

- Python 3
- FastAPI + Uvicorn
- Pydantic
- SQLite
- Elasticsearch
- boto3（RustFS/S3 兼容访问）

## 快速开始

### 1) 安装依赖

仓库提供最小运行依赖清单 `requirements.txt`。在实际启动服务的 Python 环境中安装依赖：

```bash
cd text2es_search
conda activate ObjectSearch
python -m pip install -r requirements.txt
```

确认依赖安装在当前 Conda 环境中：

```bash
python -c "import uvicorn, boto3, elasticsearch; print('ok')"
```

如果你的环境名不是 `ObjectSearch`，把上面的环境名替换成实际 Conda 环境名。后续启动命令也默认在这个已激活的 Conda 环境中执行。

### 2) 准备数据

默认导入根目录位于项目根目录，而不是 `text2es_search/` 代码包内：

```text
data/export_18withFiles
```

该目录下需要包含：

```text
templates.json
users.json
projects_subjects.json
category_tree.json
datasets/*.json
```

默认附件根目录位于项目根目录：

```text
data/media
```

原始数据中的 `files[].path` 会相对于 `MEDIA_ROOT` 解析。

### 3) 启动 API

先选择一种启动方式。

#### 方式 A：`localfs` + `in-memory`（最小本地调试，无需外部服务）

```bash
cd text2es_search
export USE_IN_MEMORY_INDEX=true
export OBJECT_STORAGE_BACKEND=localfs
python .
```

#### 方式 B：`localfs` + Elasticsearch

```bash
cd text2es_search
export OBJECT_STORAGE_BACKEND=localfs
export ES_URL=http://127.0.0.1:9200
python .
```

#### 方式 C：`rustfs` + Elasticsearch

使用这组配置前，必须先确认 RustFS 和 Elasticsearch 已启动，否则 `python .` 会在应用初始化阶段直接失败，并报 `Connection refused` 或 `Failed to validate RustFS bucket`。

推荐直接使用仓库内的 [docker-compose.yml](../docker-compose.yml)：

```bash
cd text2es_search
docker compose up -d
```

停止服务：

```bash
cd text2es_search
docker compose down
```

查看日志：

```bash
cd text2es_search
docker compose logs -f elasticsearch
docker compose logs -f rustfs
```

可先检查端口：

```bash
nc -vz 127.0.0.1 9000
nc -vz 127.0.0.1 9200
```

两个端口都连通后再启动 API：

```bash
cd text2es_search
conda activate ObjectSearch
export OBJECT_STORAGE_BACKEND=rustfs
export RUSTFS_ENDPOINT_URL=http://127.0.0.1:9000
export RUSTFS_BUCKET=multi-object-records
export RUSTFS_REGION=us-east-1
export RUSTFS_ACCESS_KEY=rustfsadmin
export RUSTFS_SECRET_KEY=rustfsadmin
export RUSTFS_VERIFY_SSL=false
export RUSTFS_ADDRESSING_STYLE=path
export RUSTFS_AUTO_CREATE_BUCKET=true
export ES_URL=http://127.0.0.1:9200
export LLM_API_KEY=sk-...
export LLM_BASE_URL=https://api.deepseek.com
export LLM_MODEL=deepseek-v4-flash
export LLM_RESPONSE_FORMAT=auto
python .
```

如果修改了 `LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL` 等环境变量，需要先停止当前服务，再重新执行上面的启动命令。环境变量只会在 `python .` 启动进程时读取一次。

服务默认地址：`http://127.0.0.1:8001`  
健康接口：`GET /api/v1/health`

### 4) 与 SingleObjectSearch 同时运行

Text2ES Search 的默认 API 端口是 `8001`，用于避开 SingleObjectSearch 的默认 `8000`：

```bash
# SingleObjectSearch
http://127.0.0.1:8000

# Text2ES Search
http://127.0.0.1:8001
```

Elasticsearch `9200` 和 RustFS `9000` 是共享基础服务端口，不需要为两个 API 各启动一份。隔离通过不同的 index 和 bucket 完成：

```bash
# SingleObjectSearch
ES_INDEX_NAME=single_object_records
RUSTFS_BUCKET=single-object-records

# Text2ES Search
ES_INDEX_NAME=multi_object_records
RUSTFS_BUCKET=multi-object-records
```

## 关键配置

以下配置来自 `infrastructure/config.py`：

- `APP_NAME`（默认 `text2es-search`）
- `APP_ENV`（默认 `dev`）
- `LOG_LEVEL`（默认 `INFO`；设为 `DEBUG` 时会输出 Text2ES 完整 trace 日志）
- `APP_HOST`（默认 `0.0.0.0`）
- `APP_PORT`（默认 `8001`）
- `APP_DB_PATH`（默认项目根目录 `runtime/state.sqlite3`）
- `OBJECT_STORAGE_BACKEND`（`localfs` 或 `rustfs`，默认 `localfs`）
- `OBJECT_STORAGE_ROOT`（默认项目根目录 `runtime/object_store`）
- `EXPORT_ROOT`（默认项目根目录 `data/export_18withFiles`）
- `MEDIA_ROOT`（默认项目根目录 `data/media`）
- `ES_URL`（默认 `http://localhost:9200`）
- `ES_INDEX_NAME`（默认 `multi_object_records`）
- `ES_USERNAME`
- `ES_PASSWORD`
- `USE_IN_MEMORY_INDEX`（默认 `false`）
- `IMPORT_BATCH_SIZE`（默认 `500`）
- RustFS 相关：`RUSTFS_ENDPOINT_URL`、`RUSTFS_BUCKET`、`RUSTFS_REGION`、`RUSTFS_ACCESS_KEY`、`RUSTFS_SECRET_KEY`、`RUSTFS_SESSION_TOKEN`、`RUSTFS_VERIFY_SSL`、`RUSTFS_ADDRESSING_STYLE`、`RUSTFS_AUTO_CREATE_BUCKET`
- Text2ES Agent 相关：
  - `LLM_API_KEY`：OpenAI-compatible API key，由使用者自行填写。
  - `LLM_BASE_URL`（默认 `https://api.openai.com/v1`）
  - `LLM_MODEL`
  - `LLM_RESPONSE_FORMAT`（默认 `auto`；遇到 DeepSeek 自动切换到 `json_object`，其他默认 `json_schema`）
  - `LLM_TIMEOUT_SECONDS`（默认 `30`）
  - `LLM_MAX_RETRIES`（默认 `1`）
  - `TEXT2ES_ALLOWED_ES_INDICES`（逗号分隔，默认当前 `ES_INDEX_NAME`）
  - `TEXT2ES_DSL_MAX_SIZE`（默认 `100`）
  - `TEXT2ES_POSTPROCESS_TIMEOUT_SECONDS`（默认 `5`）

## API 一览

前缀：`/api/v1`

- `GET /health`：服务状态、索引状态、最近导入统计
- `GET /import/stats`：最近一次导入结果
- `GET /import/progress`：当前导入进度快照
- `POST /admin/clear`：清理索引/统计/附件缓存/对象存储前缀
- `POST /import`：执行导入
- `GET /templates`：模板列表（支持 `keyword`）
- `GET /templates/{template_id}`：模板详情
- `POST /text2es/llm-plan`：调用 OpenAI-compatible LLM 生成结构化 Text2ES 数据操作计划，不执行 DSL/Python
- `POST /text2es/agent-query`：执行受控 Text2ES Agent 链路：操作计划、校验、安全 DSL、只读工具、附件/下载控制、总结
- `POST /records/search`：全文检索 + 过滤
- `GET /records/{dataset_id}`：按 `dataset_id` 回源完整记录
- `GET /attachments/{file_id}`：附件信息与引用数量
- `GET /attachments/{file_id}/metadata`：附件元数据
- `GET /attachments/{file_id}/stream`：附件流式下载
- `POST /records/{dataset_id}/metas/{meta_id}/attachments`：新增单个附件对象并更新记录引用
- `PUT /attachments/{file_id}/content`：替换单个附件二进制对象并更新元数据
- `DELETE /attachments/{file_id}/content`：删除单个附件二进制对象并标记元数据为 dangling

## 常用操作示例

### 1) 健康检查

```bash
curl http://127.0.0.1:8001/api/v1/health
```

### 2) 清理状态

```bash
curl -X POST http://127.0.0.1:8001/api/v1/admin/clear \
  -H 'Content-Type: application/json' \
  -d '{
    "es_index": true,
    "import_stats": true,
    "attachments": true,
    "object_store": false
  }'
```

如需同时清理对象存储中的记录、附件元数据、附件二进制和兼容定位索引：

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

### 3) 执行导入

使用默认 `EXPORT_ROOT`：

```bash
curl -X POST http://127.0.0.1:8001/api/v1/import \
  -H 'Content-Type: application/json' \
  -d '{
    "recreate_index": true
  }'
```

指定导入路径：

```bash
curl -X POST http://127.0.0.1:8001/api/v1/import \
  -H 'Content-Type: application/json' \
  -d '{
    "export_root": "../data/export_18withFiles",
    "datasets_dir": "../data/export_18withFiles/datasets",
    "recreate_index": true
  }'
```

### 4) 查询导入进度

```bash
curl http://127.0.0.1:8001/api/v1/import/progress
curl http://127.0.0.1:8001/api/v1/import/stats
```

### 5) 检索记录

```bash
curl -X POST http://127.0.0.1:8001/api/v1/records/search \
  -H 'Content-Type: application/json' \
  -d '{
    "query": "材料",
    "filters": {"key_scope_flag": "subject"},
    "size": 5,
    "offset": 0
  }'
```

常用过滤字段：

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
- `has_attachments`
- `attachment_file_names`
- `attachment_extensions`
- `meta_methods`
- `meta_sources`
- `meta_contributors`
- `meta_reviewers`

模板字段过滤走 `field_filters`，由 `SearchService` 结合模板字段索引解析：

```bash
curl -X POST http://127.0.0.1:8001/api/v1/records/search \
  -H 'Content-Type: application/json' \
  -d '{
    "query": "水稳定性",
    "filters": {
      "field_filters": [
        {
          "field": "样品名称",
          "value": "ZIF-1003",
          "operator": "eq"
        }
      ],
      "attachment_extensions": "cif"
    },
    "size": 10,
    "offset": 0
  }'
```

### 6) Text2ES Agent 计划与查询

服务端提供两种 Text2ES Agent 入口：

- `/text2es/llm-plan`：只生成结构化 JSON 计划，并执行 index 白名单、operation plan 和 DSL 安全边界校验。
- `/text2es/agent-query`：执行受控 Agent 链路：范围/意图/模板字段解析、数据操作计划、安全 DSL 编译、记录检索、附件定位、下载确认、统计聚合、执行观察、必要修复和最终总结。

环境变量示例：

```bash
export LLM_API_KEY=sk-...
export LLM_BASE_URL=https://api.openai.com/v1
export LLM_MODEL=gpt-4o-mini
export LLM_RESPONSE_FORMAT=auto
export TEXT2ES_ALLOWED_ES_INDICES=multi_object_records,other_records
```

兼容其他 OpenAI-compatible 提供方，例如 DeepSeek：

```bash
export LLM_API_KEY=sk-...
export LLM_BASE_URL=https://api.deepseek.com
export LLM_MODEL=deepseek-v4-flash
export LLM_RESPONSE_FORMAT=auto
export TEXT2ES_ALLOWED_ES_INDICES=multi_object_records,other_records
```

最小启动示例：

```bash
cd text2es_search
conda activate ObjectSearch
docker compose up -d
export OBJECT_STORAGE_BACKEND=rustfs
export RUSTFS_ENDPOINT_URL=http://127.0.0.1:9000
export RUSTFS_BUCKET=multi-object-records
export RUSTFS_REGION=us-east-1
export RUSTFS_ACCESS_KEY=rustfsadmin
export RUSTFS_SECRET_KEY=rustfsadmin
export RUSTFS_VERIFY_SSL=false
export RUSTFS_ADDRESSING_STYLE=path
export RUSTFS_AUTO_CREATE_BUCKET=true
export ES_URL=http://127.0.0.1:9200
export LLM_API_KEY=sk-eef81511fb0c41b3bc439f6ae92c391f
export LLM_BASE_URL=https://api.deepseek.com
export LLM_MODEL=deepseek-v4-flash
export LLM_RESPONSE_FORMAT=auto
python .
```

注意：

- `LLM_API_KEY` 需要填写真实可用的 key，不要写成 `sk` 这样的占位短串。
- 需要先 `export LLM_*`，再执行 `python .`。
- 如果服务已经在运行，后续再修改 `LLM_*` 不会自动生效，必须重启服务。

只生成 LLM 计划：

```bash
curl -X POST http://127.0.0.1:8001/api/v1/text2es/llm-plan \
  -H 'Content-Type: application/json' \
  -d '{
    "question": "统计每种附件类型的数据量",
    "indices": ["multi_object_records"]
  }'
```

返回结构包含：

- `llm_plan`：模型生成的结构化计划。
- `llm_plan.operation_plan`：标准数据操作计划，包含 `operation`、`target_level`、`scope`、`query`、`filters`、`field_filters`、`attachment_filters`、`download_selection`、`tools`、`need_confirmation`、`risk`、`workflow` 和 `explain`。
- `schema_context`：调用 LLM 前由服务端收集的查询上下文，包含允许查询的 ES index、这些 index 的 mapping，以及模板字段索引摘要。
- `validation_errors`：服务端 DSL 与 index 白名单校验错误。
- `execution_trace`：当前保留为空数组，便于后续扩展执行链路。

执行 agent 查询：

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
```bash
curl -X POST http://127.0.0.1:8001/api/v1/text2es/agent-query \
  -H 'Content-Type: application/json' \
  -d '{
    "question": "查找水稳定性数据，并返回第一条记录的附件下载链接",
    "indices": ["multi_object_records"],
    "max_reflection_rounds": 1,
    "candidate_count": 2
    "response_mode": "debug"
  }'
```

```bash
curl -X POST http://127.0.0.1:8001/api/v1/text2es/agent-query \
  -H 'Content-Type: application/json' \
  -d '{
    "question": "查找水稳定性数据，并返回第一条记录的附件下载链接",
    "indices": ["multi_object_records"],
    "max_reflection_rounds": 1,
    "candidate_count": 2,
    "confirm_download": true,
    "selected_file_ids": [
      "a5235519-fb22-4edb-9ed4-4e94f25d7484"
    ]
  }'
  ```
  
Agent 查询默认返回面向用户的精简结构：

- `answer`：基于结果和工具输出生成的最终回答。
- `search_plan`：用户可读的 LLM 搜索计划摘要，包含查询 index、关键词、搜索字段、size、工具调用和约束。
- `results`：按 query alias 保存的精简结果样本。
- `tool_results`：按 tool alias 保存的精简只读工具结果。
- `warnings`：结果过多、空结果、工具错误、计划校验等提示。
- `trace_id`：本次执行 trace 标识，可用于在日志中定位完整内部过程。
- `memory`：当请求带 `session_id` 时，返回精简会话记忆。

完整调试信息（`schema_context`、原始 `llm_plan`、`plan_candidates`、`raw_results`、`llm_summary`、`execution_observation`、`execution_trace`）会以 `trace_id` 写入 DEBUG 日志。需要接口直接返回完整调试包时，可在请求体中传 `"response_mode": "debug"`。

`candidate_count` 最大为 3。服务端会使用不同 planning strategy 生成候选计划，并优先选择通过安全校验且评分更高的计划。LLM plan 也可以返回可选 `subtasks` 字段，用于显式表达任务拆解。

Agent 查询现在以数据操作计划为核心，而不是直接从自然语言跳到 ES DSL。计划会先判断用户在操作哪一层对象：

| 层级 | 目标对象 | 典型操作 |
| --- | --- | --- |
| `L0_corpus` | 全局语料库 / ES index | 全库检索、统计 |
| `L1_category` | 领域 category | 限定查询范围 |
| `L2_project_subject` | 项目 / 课题 | 查某项目或课题数据 |
| `L3_template` | 模板 template | 查特定类型数据 |
| `L4_record_meta` | 记录 / meta | 查看、筛选、总结 |
| `L5_file` | 附件 file | 预览、定位、下载 |

`operation_plan.operation` 支持：

- `scope_resolution`
- `template_resolution`
- `field_query`
- `record_search`
- `attachment_search`
- `download`
- `aggregation`

普通记录查询通常走 `SCOPE_RESOLUTION -> SCHEMA_RESOLUTION -> QUERY_PLANNING -> RECORD_SEARCH -> ANSWER_SUMMARY`；附件查询会继续进入 `ATTACHMENT_SELECTION`；下载会在生成 URL 前进入 `DOWNLOAD_CONFIRMATION`。

Agent 查询还包含一个 LLM 后置的确定性 planner：LLM 可以在计划中声明 `constraints`，服务端再把这些目标/约束编译成安全 DSL 和只读工具调用。例如：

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

这层 planner 在 LLM 之后运行，会把 `file_extension` 编译为 `attachment_extensions` 安全过滤，把 `need_download_url` 编译为 `build_attachment_download_url` 只读工具调用。候选计划中的 `planner_output` 会记录编译动作。

对于业务模板字段，LLM 应使用 `template_field` 约束，而不是直接把字段名写入 ES DSL。例如：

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

服务端会先查询模板字段索引，得到匹配的 `record_id` 集合，再编译为安全的 `record_id` 过滤。

附件检索和下载是受控流程：

- 附件检索先执行记录检索，再回源记录并展开 `files[]`，按扩展名、文件名、图片标记、`dangling` 和可下载性过滤。
- 下载操作必须有明确 `file_id`，并会先检查 `dangling` 和对象内容是否可读。
- 批量下载默认需要确认，MVP 单次确认上限为 20 个候选附件。
- 未确认时 `/text2es/agent-query` 返回 `status=needs_confirmation`、候选附件和可用性报告；确认后传入 `confirm_download=true` 和可选 `selected_file_ids` 生成下载 URL。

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

- 如果查询结果为空，agent 会把 observation 反馈给 LLM 做受控重试。
- 如果发现 DSL 引用了不存在的 ES 字段，例如把“样品名称”误写成物理字段，服务端会把该字段条件改写为 `content_text/meta_text` 等安全全文检索。
- 如果下载工具失败，服务端会尝试增加 `has_attachments=true` 过滤后重试。
- 如果结果过多，`execution_observation.too_many_results` 会记录该风险，供 summarizer 和 memory 使用。

多轮记忆示例：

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

第二次请求会把 `demo-session-1` 的最近对话记忆写入 planner context。若需要清空该会话上下文，传入 `"reset": true`。

会话记忆会保存最近轮次、已知 constraints、模板字段映射经验、最近失败原因和成功 planning strategy，帮助后续追问继承条件和避开已知失败路径。

当前 LLM plan 可声明的只读工具：

- `get_record`：按 `dataset_id` / `record_id` 读取完整记录。
- `get_attachment_info`：按 `file_id` 读取附件信息和引用数量。
- `get_attachment_metadata`：按 `file_id` 读取附件元数据。
- `build_attachment_download_url`：按 `file_id` 返回 `GET /api/v1/attachments/{file_id}/stream` 下载 URL。

工具参数支持引用 DSL 执行结果，例如：

```json
{
  "alias": "cif_download",
  "name": "build_attachment_download_url",
  "args": {
    "file_id": "$results.records.hits[0].source.attachment_ids[0]"
  },
  "purpose": "为第一条 cif 查询结果生成附件下载链接"
}
```

安全边界：

- 只能查询 `TEXT2ES_ALLOWED_ES_INDICES` 白名单中的 index。
- LLM 上下文里的 `mappings` 来自 Elasticsearch 物理字段；`template_index` 来自模板字段索引，只用于理解业务字段，不能把模板字段名直接当作 ES DSL 字段，除非该字段同时存在于 ES mapping 中。
- DSL 顶层只允许 `query`、`aggs` / `aggregations`、`size`、`from`、`sort`、`_source`、`track_total_hits`。
- 禁止 `script`、`script_fields`、`runtime_mappings`、`knn`、`suggest`、`profile`、`explain`。
- `size` 不能超过 `TEXT2ES_DSL_MAX_SIZE`。
- `tool_calls` 只能声明上述白名单只读工具；`llm-plan` 只校验，`agent-query` 会在 DSL 执行后调用。
- `postprocess_python` 目前只作为计划字段保留，不会在服务端执行。

代码结构：

- `service/text2es_agent_service.py`：对外服务类 `Text2ESAgentService`，保留 `plan()` 和 `agent_query()` 主状态机。
- `service/text2es_agent/`：Agent 内部模块，按 `planner`、`dsl`、`observation`、`attachments`、`response`、`validation`、`refs` 和 service mixins 分层。
- `tests/test_text2es_agent_service.py`：覆盖 LLM plan 安全校验、operation plan 编译、模板字段索引、附件检索/下载确认、会话记忆和空结果修复。

注意：`attachment_extensions`、`has_attachments`、`meta_methods` 等新增索引字段需要重新执行导入并设置 `recreate_index=true` 后，在 Elasticsearch 后端中才会生效。

### 7) 模板查询

```bash
curl http://127.0.0.1:8001/api/v1/templates
curl 'http://127.0.0.1:8001/api/v1/templates?keyword=material'
curl http://127.0.0.1:8001/api/v1/templates/<template_id>
```

### 8) 回源与附件

```bash
curl http://127.0.0.1:8001/api/v1/records/<dataset_id>
curl http://127.0.0.1:8001/api/v1/attachments/<file_id>
curl http://127.0.0.1:8001/api/v1/attachments/<file_id>/metadata
curl -L -OJ http://127.0.0.1:8001/api/v1/attachments/<file_id>/stream
```

附件增删改使用 base64 内容：

```bash
curl -X POST http://127.0.0.1:8001/api/v1/records/<dataset_id>/metas/<meta_id>/attachments \
  -H 'Content-Type: application/json' \
  -d '{
    "file_id": "<file_id>",
    "filename": "example.txt",
    "content_base64": "aGVsbG8="
  }'

curl -X PUT http://127.0.0.1:8001/api/v1/attachments/<file_id>/content \
  -H 'Content-Type: application/json' \
  -d '{
    "filename": "example.txt",
    "content_base64": "dXBkYXRlZA=="
  }'

curl -X DELETE http://127.0.0.1:8001/api/v1/attachments/<file_id>/content
```

## 导入统计字段

导入接口返回 `stats`，常用字段如下：

- `dataset_files_total`：发现的数据集 JSON 文件数
- `dataset_files_processed`：成功读取并处理的数据集文件数
- `rows_total`：处理的原始行数
- `rows_empty_wrapper`：被跳过的空包装行数量
- `rows_invalid_wrapper`：无效包装行数量
- `records_total`：生成的记录数
- `metas_total`：生成的 meta 数
- `templates_total`：模板数
- `users_total`：用户数
- `projects_total`：项目数
- `subjects_total`：课题数
- `null_user_count`：key 中用户为空的记录数
- `missing_project_count`：项目映射缺失数量
- `missing_subject_count`：课题映射缺失数量
- `dangling_attachment_count`：媒体根目录下找不到的附件数量
- `content_uuid_refs_total`：content 中提取到的 UUID 引用数
- `content_uuid_unresolved_count`：content 引用但未在当前 meta 文件列表中解析到的 UUID 数
- `image_flag_mismatch_count`：原始图片标记与路径推断结果不一致的数量
- `object_store_writes`：对象存储写入次数
- `record_objects_written`：记录对象写入数
- `attachment_data_objects_written`：附件二进制写入数
- `attachment_metadata_objects_written`：附件元数据写入数
- `attachment_locator_writes`：兼容附件定位索引写入数
- `es_indexed_docs` / `es_docs_written`：写入索引的文档数
- `warnings`：导入期间收集的告警

## 测试

当前仓库包含 `pytest` 单元测试，覆盖附件操作、模板字段索引、字段检索和 Text2ES Agent 受控执行链路：

```bash
cd text2es_search
python3 -m pytest -q
```

可先用以下接口做最小可用性检查：

```bash
curl http://127.0.0.1:8001/api/v1/health
curl http://127.0.0.1:8001/api/v1/import/stats
```

## 项目结构

```text
Text2ES/
  text2es_search/
    api/                # 路由、请求模型、依赖注入
    service/            # 业务流程编排
    repository/         # 索引/对象/模板/附件/统计存取
    infrastructure/     # 配置、日志、容器、SQLite、对象存储适配
    domain/             # 领域模型、解析器、错误模型
    docs/               # 架构文档与使用手册
    main.py             # FastAPI 应用创建入口
    __main__.py         # Uvicorn 启动入口
  data/                 # 本地导入数据与媒体附件目录，Git 忽略
  runtime/              # SQLite 状态库与本地运行期数据，Git 忽略
```

## 相关文档

| 文档 | 说明 |
| --- | --- |
| [architecture.md](architecture.md) | 代码架构与分层设计 |
| [overview.md](overview.md) | API 与部署总览 |
| [user-manual.md](user-manual.md) | API 使用手册与运行配置 |
| [agent-capabilities.md](agent-capabilities.md) | Text2ES Agent 能力、流程和扩展说明 |
| [data-model-specification.md](data-model-specification.md) | 模板驱动科学数据模型规格 |
| [dataset-notes.md](dataset-notes.md) | 本地样例数据规模、字段与业务领域说明 |
| [technical-changes.md](technical-changes.md) | 技术改动记录 |
| [architecture-diagram-prompt.md](architecture-diagram-prompt.md) | 架构图绘制 prompt |

## 已知边界

- 未实现鉴权与权限控制。
- 当前导入接口同步执行，数据量大时 HTTP 请求会长时间占用。
- Text2ES Agent 依赖外部 OpenAI-compatible API；若未配置 `LLM_API_KEY` 和 `LLM_MODEL`，相关接口无法工作。
- `postprocess_python` 当前仅作为计划字段保留，不会在服务端执行。
- 默认索引后端为 Elasticsearch；如果未安装 `elasticsearch` 包或未启动 Elasticsearch，可设置 `USE_IN_MEMORY_INDEX=true` 进行本地调试。
- 使用 `OBJECT_STORAGE_BACKEND=rustfs` 时，必须先确保 RustFS 服务已监听 `RUSTFS_ENDPOINT_URL`，否则应用会在启动时初始化 bucket 失败。
- `in-memory` 索引只存在于当前进程内，服务重启后需要重新导入。
- 导入时发现缺失附件会记录为 `dangling_attachment_count`，不会中断整个导入流程。
