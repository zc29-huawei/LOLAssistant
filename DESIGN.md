# LOLassistent — 英雄联盟海克斯大乱斗 RAG 决策助手架构设计文档

> **版本**：v2.0 (准商用实战演进架构 — 阶段一落地)  
> **目标路径**：`D:\LOLassistent`  
> **定位**：基于 **LangGraph + Qdrant + PostgreSQL + 本地 BGE 模型** 构建的**全链路工程可追溯化**《英雄联盟》海克斯大乱斗（符文大乱斗）RAG 决策助手。

---

## 1. 项目概述与核心设计原则

### 1.1 项目定位
本项目面向《英雄联盟》海克斯大乱斗模式，构建一个最小化闭环（MVP）但具备生产级工程规范的 Web 应用。系统将互联网与本地收集的海克斯大乱斗攻略文档经过**解析、清洗、结构感知父子切分与向量化**存入双引擎存储层，再通过 **LangGraph 状态图**编排“查询改写 → 子块混合召回 → 父块关联去重 → 跨编码器重排 → 条件路由与有据生成”，为玩家提供清晰、可溯源的海克斯强化符文选择与出装联动建议。

### 1.2 四大核心设计原则
1. **采集与入库两阶段解耦（数据血缘可审阅）**
   - **阶段一（URL 提取落盘）**：输入网页攻略 URL 后，仅提取正文与来源元数据并保存为本地 `.md` 归档文件（`data/extracted_urls/`），**不直接静默灌入向量库**，确保开发者可先人工检查或修订原始语料。
   - **阶段二（本地统一上传入库）**：无论是 URL 提取落盘的 `.md` 文件，还是开发者整理的多格式文档（PDF、Word、图片、Markdown/TXT），统一经由开发者“本地文档上传”入口走标准解析、清洗、切分与双库索引流水线。
2. **子块检索、父块召回（Small-to-Big）**
   - **子块（Child Chunk）**粒度小、语义集中，且在向量化前自动注入「文档标题 + 章节路径」上下文前缀（解决子块脱离章节标题后丢失英雄/海克斯主语的问题），负责在 Qdrant 中做高召回率的稠密+稀疏混合检索。
   - **父块（Parent Chunk）**保留完整英雄攻略章节或海克斯组合解析上下文，持久化在 PostgreSQL 中；子块命中后按 `parent_id` 回库关联去重，再对完整父块执行 Rerank 重排并送入 LLM，兼顾检索精度与生成上下文完整性。
3. **双库分离与跨库一致性**
   - **PostgreSQL 16** 负责关系型血缘数据（文档元数据、原始/清洗文本、父块全文、子块映射、问答执行 Trace）。
   - **Qdrant** 负责子块稠密向量（Dense）与稀疏词权向量（Sparse）的混合检索（RRF 融合）与按 `doc_id` 精确过滤。
   - 写入采用“PG 预写 `indexing` 状态 → Qdrant Upsert → PG 标记 `ready`”的状态机与异常回滚补偿；删除文档时先按 `doc_id` 清理 Qdrant 向量，再通过 PG 外键 `ON DELETE CASCADE` 级联清理，避免跨库脏数据。
4. **可观测与防幻觉（全链路工程可追溯化）**
   - **入库侧可追溯**：任意文档均可查看原始文件归档、清洗前后字符对比、父块→子块树状切分结果及向量化注入前缀。
   - **问答侧可追溯**：LangGraph 每个节点的输入、输出、耗时、子块 RRF 得分、父块 Rerank 前后排名与得分变化全部持久化写入 PostgreSQL `query_traces` 表，并在前端实时可视化；当知识库无高相关证据时触发低分改写重试或诚实兜底，杜绝编造虚假海克斯数值与引用。

---

## 2. 整体系统架构与技术栈选型

### 2.1 系统整体架构图

```mermaid
flowchart TB
    subgraph FE["前端双工作台 (React 18 + TS + Vite + Tailwind)"]
        UI_Chat["视图一: 海克斯决策问答 + Trace 可视化抽屉"]
        UI_Admin["视图二: RAG 工程工作台 (URL提取 / 多格式上传 / 父子块预览 / Trace回放)"]
    end

    subgraph API["后端服务层 (FastAPI + Pydantic v2)"]
        EP_Ext["URL 提取接口 (/api/extractor)"]
        EP_Doc["文档入库与管理接口 (/api/documents)"]
        EP_Chat["LangGraph 问答与溯源接口 (/api/chat, /api/traces)"]
    end

    subgraph ING["两阶段入库管线 (Ingestion Pipeline)"]
        S1["阶段一: Trafilatura 提取 -> 本地归档 data/extracted_urls/*.md"]
        S2["阶段二: 多格式解析 (PyMuPDF / python-docx / RapidOCR) -> 清洗 -> 结构感知父子切分"]
    end

    subgraph GRAPH["LangGraph 问答编排 (StateGraph)"]
        N1["Query 解析改写 (analyze_query)"]
        N2["Qdrant 子块混合检索 (retrieve_children)"]
        N3["PG 父块关联去重 (fetch_parents)"]
        N4["本地 Rerank 父块重排 (rerank_parents)"]
        N5["条件路由 -> 有据生成 / 改写重试 / 诚实兜底"]
        N1 --> N2 --> N3 --> N4 --> N5
    end

    subgraph MODELS["本地推理 & 云端 LLM"]
        GPU_EMB["本地 GPU (RTX 5060 FP16): BAAI/bge-m3 (Dense + Sparse)"]
        GPU_RR["本地 GPU (RTX 5060 FP16): BAAI/bge-reranker-v2-m3"]
        CLOUD_LLM["云端 LLM API (OpenAI 兼容接口 / Gemini)"]
    end

    subgraph STORAGE["双引擎持久化存储层 (Docker Compose)"]
        PG["PostgreSQL 16 (documents / parent_chunks / child_chunks / query_traces)"]
        QD["Qdrant (hextech_children: Dense 1024d + Sparse + Payload Index)"]
    end

    UI_Admin --> EP_Ext --> S1
    UI_Admin --> EP_Doc --> S2
    UI_Chat --> EP_Chat --> N1

    S2 --> GPU_EMB
    S2 --> PG
    S2 --> QD

    N1 --> CLOUD_LLM
    N2 --> GPU_EMB
    N2 --> QD
    N3 --> PG
    N4 --> GPU_RR
    N5 --> CLOUD_LLM
    N5 --> PG
```

### 2.2 核心技术栈选型清单

| 层级 | 技术组件 | 选型理由与适配说明 |
| :--- | :--- | :--- |
| **后端与编排** | Python 3.11+、`FastAPI`、`LangGraph`、`SQLAlchemy 2.0` + `psycopg (v3)`、`Pydantic v2` | LangGraph 原生提供结构化 `StateGraph`、条件边路由与节点级状态追踪，天然契合工程可追溯化需求。 |
| **关系型数据库** | **PostgreSQL 16**（Docker Compose 部署） | 持久化文档血缘元数据、清洗后 Markdown、完整父块全文、子块映射及历史 `query_traces`，利用 `JSONB` 与外键级联保障一致性。 |
| **向量数据库** | **Qdrant**（Docker Compose 部署，预留本地磁盘模式开关） | 架构轻量，原生支持 Named Dense + Sparse 向量与 RRF 混合检索，支持按 `doc_id` 高效过滤删除；通过 `.env` 可无缝切换独立服务端或本地持久化模式。 |
| **本地 Embedding** | `FlagEmbedding` 加载 **`BAAI/bge-m3`**（1024 维 Dense + Lexical Sparse） | 适配本机 **NVIDIA RTX 5060 (8GB 显存)**，FP16 加载显存占用可控且单次前向即可同时产出语义稠密向量与关键词稀疏权重；支持无 GPU 时自动回退 CPU。 |
| **本地 Reranker** | `FlagEmbedding` 加载 **`BAAI/bge-reranker-v2-m3`** | 支持最长 8192 tokens 上下文，可直接对去重后的完整父块做 Cross-Encoder 精排，中文游戏术语与长段语义判别力强。 |
| **云端大模型** | OpenAI 兼容协议（`langchain-openai` `ChatOpenAI`） | 通过 `.env` 配置 `LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL`，统一兼容 DeepSeek、通义千问、硅基流动、OpenAI 及 Gemini OpenAI 兼容端点。 |
| **多格式解析** | `trafilatura`、`PyMuPDF (fitz)`、`python-docx`、`rapidocr-onnxruntime` | 全本地离线运行、零额外 API 费用：网页正文转 Markdown，PDF 文本/表格提取（扫描页自动降级 OCR），Word 保留标题与表格，图片/一图流攻略走本地中文 OCR。 |
| **前端界面** | **React 18 + TypeScript + Vite + Tailwind CSS** | 轻量现代单页应用，便于实现“玩家问答 + 可展开 Trace 面板”与“开发者知识库工作台 + 父子块树状预览”双视图交互。 |

---

## 3. 项目工程目录结构规划 (`D:\LOLassistent`)

```text
D:\LOLassistent\
├── DESIGN.md                         # 本文档：完整架构与工程设计蓝图
├── README.md                         # 本地环境安装、Docker 启动与使用指南
├── docker-compose.yml                # 一键拉起 PostgreSQL 16 与 Qdrant 服务
├── .env.example                      # 环境变量模板（LLM、PG、Qdrant、BGE 路径与阈值）
├── .gitignore                        # 忽略 .env、venv、node_modules、运行时上传/模型缓存
│
├── data\                             # 本地数据与工程血缘归档目录
│   ├── seed_docs\                    # 内置海克斯大乱斗种子攻略文档（开箱上传测试）
│   ├── extracted_urls\               # 阶段一：URL 抓取落盘的待审阅 .md 文件归档
│   ├── uploads\                      # 阶段二：开发者上传的原始多格式文件归档（按 doc_id 命名）
│   └── cleaned\                      # 阶段二：数据清洗后生成的标准结构化 .md 归档
│
├── backend\                          # Python FastAPI + LangGraph 后端工程
│   ├── pyproject.toml                # 依赖管理（uv / pip 兼容）
│   └── app\
│       ├── main.py                   # FastAPI 入口、生命周期（建表、Qdrant 初始化、模型加载）
│       ├── config.py                 # Pydantic Settings 集中配置管理
│       ├── db\
│       │   ├── session.py            # PostgreSQL SQLAlchemy 引擎与会话管理
│       │   ├── models.py             # ORM 模型（Document / ParentChunk / ChildChunk / QueryTrace）
│       │   └── qdrant_store.py       # Qdrant Collection 管理、混合检索与按 doc_id 删除封装
│       ├── models\
│       │   ├── bge_embedder.py       # 本地 BAAI/bge-m3 封装（输出 Dense + Sparse 向量）
│       │   ├── bge_reranker.py       # 本地 BAAI/bge-reranker-v2-m3 封装（批量父块重排）
│       │   └── llm_client.py         # 云端 OpenAI 兼容 LLM 客户端封装
│       ├── ingestion\
│       │   ├── url_extractor.py      # 阶段一：Trafilatura 网页抓取与 Frontmatter .md 落盘
│       │   ├── parsers.py            # 阶段二：MD / TXT / PDF / DOCX / Image(RapidOCR) 统一解析
│       │   ├── cleaner.py            # 文本去噪、OCR 断行修复、表格转 Markdown、字数统计
│       │   ├── chunker.py            # 结构感知父子块切分 + 子块上下文标题前缀注入
│       │   └── indexer.py            # PG + Qdrant 跨库写入编排、去重校验与异常补偿
│       ├── rag_graph\
│       │   ├── state.py              # LangGraph RAGGraphState 定义
│       │   ├── prompts.py            # Query 规范化改写、重试改写、海克斯建议与兜底 Prompt
│       │   ├── nodes.py              # 各节点实现（带精确耗时统计与 Trace 采集）
│       │   └── graph.py              # StateGraph 构图、条件边路由与 Trace 持久化
│       └── api\
│           ├── extractor.py          # URL 提取与本地归档文件列表/下载接口
│           ├── documents.py          # 文档上传、列表、详情（清洗文本+父子块树）、级联删除
│           ├── chat.py               # 玩家海克斯问答接口（返回建议 + 完整 Trace）
│           └── traces.py             # 历史问答 Trace 查询与 Bad Case 回放接口
│
└── frontend\                         # React + Vite + Tailwind 双工作台前端
    ├── package.json
    ├── vite.config.ts
    └── src\
        ├── api\                      # 后端 REST API 请求封装与 TS 类型定义
        ├── pages\
        │   ├── AdvisorPage.tsx       # 视图一：海克斯决策问答 + 右侧/抽屉式全链路 Trace 面板
        │   └── WorkbenchPage.tsx     # 视图二：URL 提取落盘 + 上传切分配置 + 文档血缘预览 + Trace 列表
        └── components\
            ├── TraceDrawer.tsx       # LangGraph 节点耗时、子块命中、父块重排前后对比可视化
            ├── ChunkTreeModal.tsx    # 文档清洗对比与父块->子块（含注入前缀）树状预览弹窗
            └── UploadConfigPanel.tsx # 多格式拖拽上传与父/子块长度、重叠度可调表单
```

---

## 4. 两阶段可追溯数据入库管线设计

### 4.1 两阶段入库流程图

```mermaid
flowchart LR
    subgraph Stage1["阶段一: URL 提取落盘 (不静默入库)"]
        U1["输入攻略 URL"] --> U2["Trafilatura 抓取正文与元数据"]
        U2 --> U3["写入 YAML Frontmatter + Markdown"]
        U3 --> U4["落盘归档 data/extracted_urls/*.md"]
        U4 --> U5["开发者审阅 / 下载 / 修订"]
    end

    subgraph Stage2["阶段二: 开发者本地上传入库"]
        F1["上传多格式文档 (MD / TXT / PDF / DOCX / Image)"] --> F2["SHA-256 哈希去重校验"]
        F2 --> F3["多格式统一解析 (PyMuPDF / python-docx / RapidOCR)"]
        F3 --> F4["数据清洗转标准 Markdown 并落盘 data/cleaned/"]
        F4 --> F5["结构感知父子块切分 + 子块注入标题前缀"]
        F5 --> F6["PG 事务写入 documents / parent_chunks / child_chunks (status=indexing)"]
        F6 --> F7["本地 bge-m3 批量生成 Dense + Sparse 向量"]
        F7 --> F8["Qdrant Upsert 子块向量 (Point ID = child_id)"]
        F8 --> F9["PG 更新 documents.status = ready"]
    end

    U5 -. "由开发者主动选择上传" .-> F1
```

### 4.2 阶段一：URL 网页提取落盘（不直接入库）
- **抓取与提取**：开发者在工作台提交攻略文章 URL（如 B站专栏、社区攻略页、百科页面等），后端通过 `trafilatura` 下载并提取主正文、标题、站点域名与抓取时间。
- **标准 Frontmatter 落盘**：生成规范文件名（如 `20261213_203000_海克斯大乱斗棱彩梯度攻略.md`）并写入 `data/extracted_urls/`，文件头部自动注入来源元数据：
  ```markdown
  ---
  source_url: "https://example.com/hextech-aram-guide"
  title: "海克斯大乱斗全英雄棱彩强化选择攻略"
  extracted_at: "2026-12-13T20:30:00+08:00"
  ---
  ```
- **人工审核闭环**：前端展示落盘后的本地路径、正文预览与下载按钮。开发者可直接审阅或下载到本地微调，确认质量后再经由阶段二“本地文档上传”入口入库（上传解析该 `.md` 时会自动读取 Frontmatter 中的 `source_url` 写入 PG 血缘字段）。
- **内置种子语料**：项目在 `data/seed_docs/` 下预置几篇结构清晰的海克斯大乱斗种子攻略（涵盖核心机制、顶级棱彩/黄金海克斯解析、分定位英雄联动与避坑指南），方便系统启动后零外部依赖直接上传测试。

### 4.3 阶段二：多格式解析、数据清洗与结构感知父子切分

#### 1. 文件去重与原始归档
- 支持格式：`.md`、`.txt`、`.pdf`、`.docx`、`.png`、`.jpg`、`.jpeg`、`.webp`。
- 计算文件二进制 `SHA-256` 哈希并查询 `documents.file_hash`：
  - 若哈希已存在且未勾选“强制覆盖”，直接返回重复提示，防止向量库膨胀。
  - 若勾选“强制覆盖重入库”，先级联清理旧文档在 Qdrant 与 PG 中的数据，再执行重新入库。
- 原始上传文件按 `{doc_id}_{原始文件名}` 归档保存至 `data/uploads/`，确保随时可回溯原文件。

#### 2. 多格式统一转 Markdown 规则
| 输入格式 | 解析引擎 | 处理规则 |
| :--- | :--- | :--- |
| `.md` / `.txt` | 原生 UTF-8 / `chardet` 解码 | 识别并提取可选 YAML Frontmatter（`source_url`、`title`），保留 Markdown 标题结构。 |
| `.pdf` | `PyMuPDF (fitz)` + `RapidOCR` 降级 | 逐页提取文本与表格并转为 Markdown；若某页有效文本少于阈值（如 `< 20` 字符）且含大图，自动渲染该页为图像走 `RapidOCR` 提取文字。 |
| `.docx` | `python-docx` | 将 Word 标题样式（Heading 1~3）映射为 `# / ## / ###`，遍历文档表格转为标准 Markdown Table，保持段落与表格原始顺序。 |
| `.png` / `.jpg` / `.jpeg` / `.webp` | `rapidocr-onnxruntime` | 本地离线执行中文文本检测与识别，按纵坐标聚类合并同行文本，输出清洗友好的文本段落（适配一图流梯度榜与游戏截图）。 |

#### 3. 数据清洗流水线
- 统一换行符与全角/不可见控制字符（`\x00`、零宽空格等）。
- 去除常见网页抓取残余噪声（版权声明行、连续无意义符号分隔线、重复广告引导语）。
- 修复 OCR 造成的中文硬换行断句（非句末标点且前后均为中文字符时平滑拼接）。
- 保留清洗后完整 Markdown 归档至 `data/cleaned/{doc_id}.md`，同时在 PG 记录 `raw_char_count` 与 `cleaned_char_count`，便于前端展示清洗效果对比。

#### 4. 结构感知父子块切分与上下文前缀注入
- **可调切分参数**（后端提供合理默认值，前端上传面板支持按文档覆盖微调，并将本次参数写入 `documents.chunk_config` JSONB 留档）：
  - `parent_chunk_size`：默认 `800` 字符，`parent_chunk_overlap`：默认 `100` 字符。
  - `child_chunk_size`：默认 `200` 字符，`child_chunk_overlap`：默认 `30` 字符。
- **父块切分逻辑（Structure-Aware）**：
  - 按 Markdown 标题层级（`#` / `##` / `###`）切分逻辑章节，实时维护层级面包屑路径 `section_path`（例如 `海克斯大乱斗攻略 > 铁血战士 > 盖伦`）。
  - 小于 `parent_chunk_size` 的完整章节尽量保留为单个父块，避免把同一英雄的推荐海克斯割裂；超长章节在自然段落边界按 `parent_chunk_size` + `parent_chunk_overlap` 滑动聚合。
- **子块切分与上下文前缀注入（Contextual Header）**：
  - 在每个父块内部，按中文句末标点（`。！？；\n`）切分并聚合为约 `child_chunk_size` 的子块。
  - 每个子块同时保存两个字段：
    - `raw_content`：原始子块文本（用于前端展示高亮）。
    - `embedded_content`：`[{doc_title} | {section_path}] {raw_content}`（真正送入 `BAAI/bge-m3` 计算 Dense + Sparse 向量的文本）。
  - **核心价值**：即使原段落只写了“拿到逃跑计划配合转圈能轻松贴脸秒后排”，注入 `[海克斯大乱斗攻略 | 铁血战士 > 盖伦]` 前缀后，玩家搜索“盖伦 逃跑计划”依然能被稠密与稀疏双路精准命中。

#### 5. PG + Qdrant 跨库写入与级联删除一致性
- **写入流程**：
  1. PG 开启事务写入 `documents`（`status='indexing'`）、全部 `parent_chunks` 与 `child_chunks` 并提交（拿到确定性的 `doc_id`、`parent_id`、`child_id` UUID）。
  2. 本地 `BAAI/bge-m3` 分批编码 `child_chunks.embedded_content`，生成 Dense（1024 维）与 Sparse（token id → weight）向量。
  3. 批量 Upsert 到 Qdrant `hextech_children` Collection，Point ID 严格等于 `child_chunks.id`。
  4. 写入成功后更新 PG `documents.status='ready'`；若向量编码或 Qdrant 写入异常，立即执行补偿删除（按 `doc_id` 清理 Qdrant 已写点），并将 PG `documents.status` 置为 `'failed'` 且记录 `error_message`（供前端排查与重试）。
- **级联删除流程**：
  1. 先按 Payload Filter `doc_id == target_doc_id` 删除 Qdrant 中对应子块向量。
  2. 再删除 PG 中 `documents` 记录，由外键 `ON DELETE CASCADE` 自动原子级联清理所有 `parent_chunks` 与 `child_chunks`。
  3. 同步清理对应 `data/uploads/` 与 `data/cleaned/` 归档文件（保留 `data/extracted_urls/` 原始抓取归档不受影响）。

---

## 5. PostgreSQL 与 Qdrant 数据模型设计

### 5.1 PostgreSQL ER 关系图

```mermaid
erDiagram
    documents ||--o{ parent_chunks : "contains (CASCADE)"
    parent_chunks ||--o{ child_chunks : "splits into (CASCADE)"
    documents ||--o{ child_chunks : "owns (CASCADE)"

    documents {
        uuid id PK
        varchar filename
        varchar file_ext
        varchar file_hash UK
        text source_url
        text raw_file_path
        text cleaned_md_path
        text cleaned_content
        int raw_char_count
        int cleaned_char_count
        jsonb chunk_config
        int parent_count
        int child_count
        varchar status
        text error_message
        timestamptz created_at
    }

    parent_chunks {
        uuid id PK
        uuid doc_id FK
        int chunk_index
        varchar section_path
        text content
        int char_count
        jsonb metadata
    }

    child_chunks {
        uuid id PK
        uuid parent_id FK
        uuid doc_id FK
        int chunk_index
        text raw_content
        text embedded_content
        int char_count
    }

    query_traces {
        uuid id PK
        text user_query
        jsonb rewritten_queries
        jsonb retrieved_children
        jsonb recalled_parents
        jsonb reranked_parents
        varchar route_decision
        text final_answer
        jsonb node_timings_ms
        int total_latency_ms
        timestamptz created_at
    }
```

### 5.2 PostgreSQL 四张核心表字段说明

#### 1. `documents`（文档血缘与入库状态表）
| 字段名 | 类型 | 约束 / 说明 |
| :--- | :--- | :--- |
| `id` | `UUID` | 主键，默认 `uuid4` |
| `filename` | `VARCHAR(255)` | 上传原始文件名（用于标题提取与展示） |
| `file_ext` | `VARCHAR(16)` | 扩展名（`.md` / `.pdf` / `.docx` / `.png` 等） |
| `file_hash` | `VARCHAR(64)` | 文件内容 SHA-256 哈希，建唯一索引防重复入库 |
| `source_url` | `TEXT` | 可空，若来自 URL 提取落盘 `.md` 则自动提取 Frontmatter 中的原始链接 |
| `raw_file_path` | `TEXT` | 原始文件在 `data/uploads/` 下的本地相对路径 |
| `cleaned_md_path` | `TEXT` | 清洗后 Markdown 在 `data/cleaned/` 下的相对路径 |
| `cleaned_content` | `TEXT` | 清洗后的完整 Markdown 文本（便于前端直接查阅对比） |
| `raw_char_count` / `cleaned_char_count` | `INTEGER` | 清洗前后字符数统计 |
| `chunk_config` | `JSONB` | 本次入库使用的父/子块切分参数快照（`parent_size`, `parent_overlap`, `child_size`, `child_overlap`） |
| `parent_count` / `child_count` | `INTEGER` | 实际生成的父块数与子块数 |
| `status` | `VARCHAR(20)` | 状态机：`indexing` / `ready` / `failed` |
| `error_message` | `TEXT` | 可空，入库失败时的异常堆栈摘要 |
| `created_at` | `TIMESTAMPTZ` | 入库时间 |

#### 2. `parent_chunks`（父块全文表）
| 字段名 | 类型 | 约束 / 说明 |
| :--- | :--- | :--- |
| `id` | `UUID` | 主键（被 Qdrant 子块 Payload `parent_id` 引用） |
| `doc_id` | `UUID` | 外键 → `documents.id` (`ON DELETE CASCADE`)，建普通索引 |
| `chunk_index` | `INTEGER` | 父块在文档内的顺序编号（从 0 开始） |
| `section_path` | `VARCHAR(512)` | 所属章节面包屑路径（如 `海克斯攻略 > 法师 > 拉克丝`） |
| `content` | `TEXT` | 父块完整文本内容（供 Reranker 重排与 LLM 生成） |
| `char_count` | `INTEGER` | 父块字符数 |
| `metadata` | `JSONB` | 扩展元信息（如原文档页码范围、表格标记等） |

#### 3. `child_chunks`（子块映射与向量化文本表）
| 字段名 | 类型 | 约束 / 说明 |
| :--- | :--- | :--- |
| `id` | `UUID` | 主键，**与 Qdrant Point ID 一一对应** |
| `parent_id` | `UUID` | 外键 → `parent_chunks.id` (`ON DELETE CASCADE`)，建普通索引 |
| `doc_id` | `UUID` | 外键 → `documents.id` (`ON DELETE CASCADE`)，建普通索引 |
| `chunk_index` | `INTEGER` | 子块在父块内的顺序编号 |
| `raw_content` | `TEXT` | 原始切分子块文本 |
| `embedded_content` | `TEXT` | 注入 `[doc_title \| section_path]` 标题前缀后的实际向量化文本 |
| `char_count` | `INTEGER` | 子块字符数 |

#### 4. `query_traces`（问答全链路可追溯日志表）
| 字段名 | 类型 | 约束 / 说明 |
| :--- | :--- | :--- |
| `id` | `UUID` | 主键（返回给前端作为 `trace_id`） |
| `user_query` | `TEXT` | 玩家原始提问 |
| `rewritten_queries` | `JSONB` | 查询解析与重试改写历史数组（含提取的英雄/海克斯关键词） |
| `retrieved_children` | `JSONB` | Qdrant 混合检索命中的子块明细（`child_id`, `parent_id`, `doc_id`, `rrf_score`, `snippet`） |
| `recalled_parents` | `JSONB` | 回 PG 去重后的候选父块列表（含 `pre_rerank_rank`、命中子块数量、最高子块 RRF 分） |
| `reranked_parents` | `JSONB` | `bge-reranker-v2-m3` 打分重排后的父块列表（含 `post_rerank_rank`, `rerank_score`, `passed_threshold`, `doc_title`, `source_url`, `section_path`） |
| `route_decision` | `VARCHAR(32)` | LangGraph 路由结果：`answered` / `retried_and_answered` / `fallback_no_evidence` |
| `final_answer` | `TEXT` | LLM 生成的最终海克斯选择建议（含角标引用） |
| `node_timings_ms` | `JSONB` | LangGraph 各节点耗时明细（单位毫秒） |
| `total_latency_ms` | `INTEGER` | 端到端总耗时（毫秒） |
| `created_at` | `TIMESTAMPTZ` | 问答时间戳 |

### 5.3 Qdrant Collection 设计 (`hextech_children`)
- **Collection 名称**：`hextech_children`
- **Point ID**：直接复用 PostgreSQL `child_chunks.id`（UUID 字符串），实现 PG 与 Qdrant 1:1 精确溯源。
- **双路命名向量（Named Vectors）**：
  - `dense`：稠密向量，`size = 1024`，`distance = Cosine`（由 `BAAI/bge-m3` 生成）。
  - `sparse`：稀疏向量，`SparseVectorParams`（由 `BAAI/bge-m3` 的 `lexical_weights` 转换，支持精确词项与专有名词匹配）。
- **Payload 字段与索引**：
  ```json
  {
    "doc_id": "uuid-string",
    "parent_id": "uuid-string",
    "doc_title": "海克斯大乱斗棱彩梯度攻略",
    "section_path": "铁血战士 > 盖伦",
    "chunk_index": 2
  }
  ```
  - 为 `doc_id` 与 `parent_id` 建立 `keyword` Payload Index，确保按文档删除与过滤检索为毫秒级。

---

## 6. LangGraph 问答与重排编排设计

### 6.1 LangGraph 状态图（StateGraph）流转图

```mermaid
flowchart TD
    START(["开始: 玩家提问 (user_query)"]) --> N1["analyze_query: 术语规范化与检索词提取"]
    N1 --> N2["retrieve_children: bge-m3 编码 + Qdrant 稠密/稀疏 RRF 混合召回 Top-20 子块"]
    N2 --> N3["fetch_parents: 回 PG 批量拉取并按 parent_id 去重父块"]
    N3 --> N4["rerank_parents: bge-reranker-v2-m3 对父块打分重排并阈值过滤"]
    N4 --> ROUTE{"route_after_rerank: 是否存在达标父块?"}

    ROUTE -- "是 (top_score >= 阈值)" --> N5["generate_advice: 基于 Top-K 证据父块生成结构化海克斯建议与引用"]
    ROUTE -- "否 且 retry_count < 1" --> N6["rewrite_query: 放宽条件/换词改写重试 (retry_count + 1)"]
    N6 --> N2
    ROUTE -- "否 且已重试" --> N7["generate_fallback: 诚实提示知识库未覆盖 + 通用机制提醒"]

    N5 --> SAVE["persist_trace: 写入 PG query_traces 表"]
    N7 --> SAVE
    SAVE --> END(["结束: 返回建议与完整 Trace"])
```

### 6.2 `RAGGraphState` 状态定义

```python
from typing import Any, Literal, TypedDict


class RAGGraphState(TypedDict, total=False):
    # 输入
    user_query: str

    # 查询解析与重试控制
    search_query: str
    rewritten_queries: list[dict[str, Any]]
    retry_count: int

    # 检索与父块召回中间态
    retrieved_children: list[dict[str, Any]]
    recalled_parents: list[dict[str, Any]]

    # 重排与路由决策
    reranked_parents: list[dict[str, Any]]
    selected_parents: list[dict[str, Any]]
    route_decision: Literal[
        "answered", "retried_and_answered", "fallback_no_evidence"
    ]

    # 输出与工程可追溯指标
    final_answer: str
    citations: list[dict[str, Any]]
    node_timings_ms: dict[str, int]
    trace_id: str
```

### 6.3 各节点职责与防幻觉细节

1. **`analyze_query`（查询理解与术语规范化）**
   - 调用云端 LLM（轻量 Prompt、低温度 `temperature=0`）识别玩家提问中的英雄简称/黑话与核心场景，输出规范检索词（例如：“光辉拿了珠光护手和尤里卡选哪个” → 提取英雄 `拉克丝`、海克斯 `珠光护手` / `尤里卡`，补充别名与定位关键词）。
   - 记录原始词与规范化结果到 `rewritten_queries`，并记录节点耗时。
2. **`retrieve_children`（Qdrant 稠密+稀疏混合检索）**
   - 本地 `BAAI/bge-m3` 对 `search_query` 一次前向同时计算 `dense` 与 `sparse` 向量。
   - 调用 Qdrant `query_points`：并行执行 `Prefetch(using="dense", limit=20)` 与 `Prefetch(using="sparse", limit=20)`，经 `FusionQuery(fusion=Fusion.RRF)` 融合召回 Top-20 子块。
   - 相比纯稠密检索，稀疏路能精确锁死“珠光护手”“一板一眼”“由心及物”“你摸不到”等游戏专有名词。
3. **`fetch_parents`（PG 父块关联去重）**
   - 提取 Top-20 子块对应的唯一 `parent_id` 列表，一次性从 PostgreSQL 关联查询 `parent_chunks` + `documents`（获取 `filename`, `source_url`, `section_path`, `content`）。
   - 按 `parent_id` 去重聚合，保留每个候选父块的**重排前名次（`pre_rerank_rank`）**、**命中的子块列表与最高 RRF 分数**，供前端直观展示“是哪几个子块把这段父块拉出来的”。
4. **`rerank_parents`（本地父块级 Cross-Encoder 重排）**
   - 将 `(user_query, parent["content"])` 构造文本对，送入本地 **`BAAI/bge-reranker-v2-m3`** 批量打分（sigmoid 归一化至 `0~1` 区间便于阈值配置与前端直观阅读）。
   - 按重排得分降序排列，写入 `post_rerank_rank` 与 `rerank_score`，过滤低于配置阈值 `RERANK_SCORE_THRESHOLD`（默认建议 `0.35`，可在 `.env` 调整）的低相关噪声块，最多保留 Top-4 作为证据父块（`selected_parents`）。
5. **条件路由 `route_after_rerank`**
   - **有达标证据**：进入 `generate_advice`。
   - **无达标证据且 `retry_count < 1`**：进入 `rewrite_query`，放宽过于具体的词面约束（例如把具体装备/细碎描述泛化为“英雄定位 + 海克斯名称/机制”），将 `retry_count` 加 1 后重新回到 `retrieve_children`。
   - **重试后仍无达标证据**：进入 `generate_fallback`，明确向玩家说明当前知识库暂未收录该英雄或该组合的专项攻略，仅给出谨慎的通用机制参考，**严禁伪造引用来源或编造未检索到的具体海克斯数值**，同时提示开发者可在工作台补充对应文档。
6. **`generate_advice` & `persist_trace`**
   - 将 `selected_parents` 按 `[1]`, `[2]` 编号注入上下文（附带来源文档名与章节路径），要求 LLM 输出结构化海克斯选择建议：
     1. **推荐结论与优先级**（直接给出三选一排序，以及是否建议点刷新）
     2. **核心机制与英雄联动解析**（严格结合证据原文与角标 `[1][2]` 说明为何强/为何不推荐）
     3. **配套出装与实战避坑建议**（如是否走暴击流/法核/半肉，避开无脑心之钢等常见误区）
     4. **参考攻略来源清单**
   - 执行完毕后将本次全链路状态持久化写入 PostgreSQL `query_traces` 表并返回 `trace_id`。

---

## 7. RESTful API 与前端双工作台界面设计

### 7.1 核心 REST API 规范

| 模块 | 方法与路径 | 功能说明 |
| :--- | :--- | :--- |
| **URL 提取（阶段一）** | `POST /api/extractor/extract-url` | 接收 `{ "url": "..." }`，抓取网页正文并保存为 `data/extracted_urls/*.md`，返回文件名、本地路径与 Markdown 预览 |
| **URL 归档查询** | `GET /api/extractor/files` | 列出 `data/extracted_urls/` 中所有已落盘待上传的 `.md` 文件（含抓取时间、标题、来源 URL、大小） |
| **URL 归档下载** | `GET /api/extractor/files/{filename}` | 下载或读取指定落盘 `.md` 文件内容，供开发者审阅修订 |
| **文档上传（阶段二）** | `POST /api/documents/upload` | `multipart/form-data` 上传多格式本地文件，支持传参 `parent_chunk_size`、`parent_chunk_overlap`、`child_chunk_size`、`child_chunk_overlap`、`force_overwrite`，执行解析→清洗→切分→PG+Qdrant 双写 |
| **文档列表** | `GET /api/documents` | 分页返回所有已入库文档元数据、清洗前后字数统计、父/子块数量与入库状态 |
| **文档血缘详情** | `GET /api/documents/{doc_id}` | 返回文档完整清洗后 Markdown，以及按顺序组织的「父块 → 关联子块（同时展示 `raw_content` 与 `embedded_content`）」树状明细 |
| **文档级联删除** | `DELETE /api/documents/{doc_id}` | 原子清理 Qdrant 对应向量 + PG `documents`/`parent_chunks`/`child_chunks` + 本地上传/清洗归档 |
| **海克斯问答** | `POST /api/chat/ask` | 接收 `{ "query": "..." }`，运行 LangGraph 状态图，返回结构化建议、角标引用列表以及完整的 `trace` 明细与 `trace_id`（后续可扩展 SSE 节点进度推送） |
| **Trace 历史与回放** | `GET /api/traces`、`GET /api/traces/{trace_id}` | 查询历史问答 Trace 列表及单次问答完整检索重排明细，用于 Bad Case 分析与阈值调优 |

### 7.2 前端双工作台界面设计

应用顶部提供简洁导航切换两个核心工作台，视觉风格采用深色科技感（契合海克斯蓝金主题）：

1. **视图一：海克斯决策问答（Player Advisor + Live Trace）**
   - **左侧/主区（问答交互区）**：
     - 玩家提问输入框（预置几个海克斯大乱斗快捷示例问题，如“拉克丝刷出珠光护手、尤里卡、你摸不到选哪个？”）。
     - 结构化 Markdown 渲染的推荐建议，支持点击角标 `[1][2]` 高亮定位对应参考父块。
     - 若触发知识库未命中兜底，顶部展示醒目的橙色“知识库未命中强相关攻略（已兜底）”徽章。
   - **右侧/可折叠抽屉（LangGraph 全链路 Trace 面板）**：
     - **节点耗时瀑布条**：直观展示 `analyze_query` → `retrieve_children` → `fetch_parents` → `rerank_parents` → `generate_advice` 各阶段毫秒耗时与路由结果。
     - **Query 改写对比**：展示原问题与规范化/重试检索词。
     - **子块召回表**：展示 Qdrant 混合检索命中的 Top 子块摘要、RRF 分数及归属 `parent_id`。
     - **父块 Rerank 对比卡片**：展示每个候选父块的**重排前排名 → 重排后排名**、`bge-reranker-v2-m3` 得分、是否通过阈值标记、来源文档/URL，点击可展开父块原文及带出它的命中子块。

2. **视图二：RAG 知识库工程工作台（Developer Workbench）**
   - **Tab 1 — URL 网页提取落盘**：输入攻略 URL 一键提取保存至本地 `data/extracted_urls/`，下方表格列出全部历史落盘文件，支持在线预览 Markdown、下载到本地编辑。
   - **Tab 2 — 本地文档上传与切分配置**：支持拖拽上传 `.md` / `.txt` / `.pdf` / `.docx` / 图片文件；提供可折叠的“父子块切分参数配置”（父块大小/重叠、子块大小/重叠、覆盖重入库开关）；展示实时入库结果与切分统计。
   - **Tab 3 — 文档血缘与父子块预览管理**：表格展示全部已入库文档（文件名、格式、来源 URL、清洗前/后字数、父块数、子块数、状态、入库时间），支持点击打开 **Chunk Tree 详情弹窗**查看清洗后文本与完整「父块 → 子块（含注入的标题前缀）」结构，以及一键同步删除 PG + Qdrant 数据。
   - **Tab 4 — 历史问答 Trace 回放**：按时间倒序查看 PG 中落盘的 `query_traces`，重点筛选 `fallback_no_evidence` 或低分 Bad Case，辅助开发者定位“是缺攻略文档、切分太碎还是重排阈值过高”。

---

## 8. 本地基础设施与分阶段开发路线图

### 8.1 基础设施与环境配置规划

#### 1. `docker-compose.yml` 编排规划
项目根目录将提供开箱即用的 `docker-compose.yml` 一键启动双存储服务（带本地命名卷持久化，重启不丢数据）：
- **`postgres`**（`postgres:16-alpine`）：映射端口 `5432:5432`，默认库 `hextech_rag`。
- **`qdrant`**（`qdrant/qdrant:latest`）：映射 HTTP 端口 `6333:6333` 与 gRPC 端口 `6334:6334`，内置 Web Dashboard (`http://localhost:6333/dashboard`) 方便直接核验子块向量与 Payload。

> **无 Docker 备选方案**：若暂未安装 Docker Desktop，可在 Windows 原生安装 PostgreSQL 16，并将 `.env` 中 `QDRANT_MODE` 切换为 `local`（使用 `QdrantClient(path="./storage/qdrant")` 本地磁盘持久化），代码层面零改动即可运行。

#### 2. `.env` 核心环境变量清单
```ini
# 云端 LLM（OpenAI 兼容接口）
LLM_API_KEY=your_api_key_here
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_MODEL=deepseek-chat

# PostgreSQL 16 连接配置
DATABASE_URL=postgresql+psycopg://hextech:hextech123@localhost:5432/hextech_rag

# Qdrant 连接配置（支持 server / local 双模式）
QDRANT_MODE=server
QDRANT_URL=http://localhost:6333
QDRANT_LOCAL_PATH=./storage/qdrant
QDRANT_COLLECTION=hextech_children

# 本地模型配置（自动检测 RTX 5060 CUDA，FP16 加速；无 GPU 时回退 CPU）
EMBEDDING_MODEL=BAAI/bge-m3
RERANKER_MODEL=BAAI/bge-reranker-v2-m3
MODEL_DEVICE=auto
MODEL_USE_FP16=true

# RAG 默认检索与切分参数
DEFAULT_PARENT_CHUNK_SIZE=800
DEFAULT_PARENT_CHUNK_OVERLAP=100
DEFAULT_CHILD_CHUNK_SIZE=200
DEFAULT_CHILD_CHUNK_OVERLAP=30
RETRIEVE_CHILD_TOP_K=20
RERANK_PARENT_TOP_K=4
RERANK_SCORE_THRESHOLD=0.35
```

#### 3. Windows 本地前置环境清单
在开始运行代码前，建议本机准备好以下基础工具：
1. **Git for Windows**：用于版本控制（当前系统尚未检测到 Git，可通过 `winget install --id Git.Git -e` 安装）。
2. **Docker Desktop**（推荐）：用于 `docker compose up -d` 一键启动 PostgreSQL 16 与 Qdrant。
3. **Python 3.11+**（推荐使用 `uv` 或 `Miniconda/venv`）：并安装匹配 RTX 5060 的 **PyTorch CUDA** 版本以启用 GPU 加速加载 BGE 模型（首次运行会自动从 HuggingFace / HF-Mirror 下载 `bge-m3` 与 `bge-reranker-v2-m3` 权重）。
4. **Node.js 20 LTS**：用于运行与构建 React + Vite 前端。

### 8.2 分阶段开发实施路线图

你确认本文档无误后，我将按以下 5 个清晰阶段依次落地代码与验收：

- **Phase 1：基础设施与数据库骨架**
  - 创建 `docker-compose.yml`、`.env.example`、`.gitignore`、`backend` 基础工程。
  - 实现 PostgreSQL 4 张 ORM 表与启动自动建表逻辑、Qdrant `hextech_children` Collection 初始化（Dense + Sparse + Payload 索引）与 `server/local` 双模式适配。
- **Phase 2：两阶段可追溯入库管线**
  - 实现阶段一 `url_extractor.py`（Trafilatura 抓取 + Frontmatter `.md` 落盘 `data/extracted_urls/`）。
  - 实现阶段二多格式解析（MD/TXT/PDF/DOCX/图片 RapidOCR）、清洗器、结构感知父子块切分器（含子块标题前缀注入）、本地 `BAAI/bge-m3` 编码器及 PG + Qdrant 双写/级联删除编排。
  - 编写 2~3 篇高质量海克斯大乱斗种子攻略放入 `data/seed_docs/`。
- **Phase 3：LangGraph 混合检索、父块重排与 Trace 持久化**
  - 实现本地 `BAAI/bge-reranker-v2-m3` 封装、云端 OpenAI 兼容 LLM 封装。
  - 搭建 LangGraph 完整 `StateGraph`（`analyze_query` → `retrieve_children` → `fetch_parents` → `rerank_parents` → 条件路由 `generate_advice` / `rewrite_query` / `generate_fallback` → `persist_trace`）。
  - 暴露全部 FastAPI REST 接口与 Swagger 文档。
- **Phase 4：前端双工作台与 Trace 可视化**
  - 构建 React + TypeScript + Vite + Tailwind 双视图应用：海克斯问答页 + 全链路 Trace 抽屉面板、开发者知识库工程工作台（URL 提取落盘、多格式上传与切分参数面板、文档清洗对比与父子块树状预览弹窗、历史 Trace 回放）。
- **Phase 5：端到端联调与文档完善**
  - 编写完整 `README.md` 启动指南，对解析、切分、混合检索、重排、路由兜底及级联删除做单元测试与全链路联调验证。

---

## 9. V2 准商用实战演进架构设计（三引擎融合 + 三级加速 + 局内零风控联动）

基于 v1.0 MVP 上线验证与实战反馈，V2 架构在不牺牲**国服反作弊绝对安全边界**的前提下，围绕**「免打字极速输入、官方数据+胜率+攻略三引擎融合、50ms 瞬时首屏与分桶缓存」**进行系统化升级，并采用纯本地高隐私部署（本地 FastAPI + Docker PostgreSQL 16 & Qdrant + 本地 RTX 5060 GPU）。

### 9.1 国服反作弊合规与 100% 物理级零风控边界
针对国服《英雄联盟》同时启用的 **Riot Vanguard + 腾讯 ACE** 内核级反作弊机制，系统严格遵守以下安全红绿灯：
- **🟢 绝对绿灯（允许且推荐）**：
  - 仅以**只读（GET）**方式调用拳头官方局内开放接口 `https://127.0.0.1:2999/liveclientdata/allgamedata` 及只读 LCU 选人接口，实时获取我方英雄、敌我 10 人阵容与所有人当前已购装备；
  - 网页端通过标准浏览器事件 `Ctrl+V` 接收用户使用 Windows 原生截图工具截取的剪贴板图片并交由本地 `RapidOCR` 识别；
  - 网页端内置海克斯拼音首字母 / 银·金·彩颜色宫格 3 秒极速点选器，支持 Chrome/Edge 原生 `Document Picture-in-Picture` 画中画置顶小窗及局域网手机/平板战术副屏查看。
- **🔴 绝对红线（严禁实现）**：
  - 严禁读取游戏进程内存、DLL 注入、Hook DirectX；
  - 严禁挂载 Windows 全局底层键盘钩子（`WH_KEYBOARD_LL`）或后台高频持续截屏扫图；
  - 严禁自绘透明鼠标穿透置顶窗口（Overlay）覆盖在游戏主画面正上方；
  - 严禁调用 LCU 写接口或任何模拟键鼠自动点击操作。

### 9.2 三引擎融合数据底座与数据源规范
为了彻底解决纯社区攻略 RAG“长尾冷门英雄无语料即兜底”与“版本迭代导致旧文章数值过时”的两大痛点，V2 在 PostgreSQL 16 中新增 4 张结构化表，构建 **官方字典 + 胜率梯度 + 攻略 RAG** 三引擎架构：

| 引擎层 | PostgreSQL 核心表 | 核心数据源与同步机制 | 作用 |
| :--- | :--- | :--- | :--- |
| **引擎一：官方结构化字典** | `champions`、`items`、`augments` | 1. 腾讯国服官方静态 CDN（`game.gtimg.cn` `hero_list.js` / `items.js`）<br>2. ARAM Mayhem 简体中文全量索引（`arammayhem.com/search-index/zh-cn.json`，含 298 个海克斯精确数值、稀有度与 9 套套装羁绊）<br>3. CommunityDragon 客户端 `zh_cn` 解包包交叉校验<br>4. 内置 `data/dictionary_snapshot/latest_dictionary.json` 离线快照 + `pypinyin` 自动生成全拼/首字母 | 提供零幻觉的官方精确数值、稀有度与拼音检索，支持工作台手动覆写保护（`is_custom_override`） |
| **引擎二：英雄×海克斯胜率梯度** | `hero_augment_stats` | 1. 同步 415+ 英雄×海克斯专属 `S+/S/A/B/C` 协同与避坑短评（含 `C` 级陷阱警告）<br>2. 工作台支持 **CSV / JSON 批量导入**第三方统计站胜率与梯度数据 | 提供硬胜率与梯度排序依据，冷门英雄无攻略文章时仍可输出有据建议 |
| **引擎三：实体/版本感知攻略 RAG** | `documents` (`patch_version`)、`parent_chunks` / `child_chunks` + Qdrant `hextech_children` | 保持阶段一静态 URL 提取落盘 + 阶段二多格式本地上传；入库时对照引擎一词典自动打标 `hero_tags`、`augment_tags` 与 `patch_version` | 提供深度黑科技联动、装备路线取舍与实战对局思路 |

### 9.3 分块自动实体打标、版本提权与三路融合检索机制
1. **入库自动打标**：文档上传/归档入库时支持填写 `patch_version`（同时自动解析 Frontmatter）；`EntityTagger` 结合全量 `champions`（含中英文名、称号、俗称别名）与 `augments` 词典自动提取每个父块与子块的 `hero_tags`、`augment_tags`，同时写入 PG `metadata` 与 Qdrant Payload（并建立 `KEYWORD` 索引）。
2. **实体增强 RRF 混合召回**：`analyze_query` 在 `< 1ms` 内提取提问涉及的英雄与海克斯 ID；Qdrant `hybrid_search_children` 除全局 `dense` + `sparse` 召回外，当检测到明确实体时自动追加一路 `hero_tags / augment_tags` 匹配 `Prefetch` 参与 RRF 融合，既显著提升目标英雄/海克斯段落排序，又不误杀通用机制攻略。
3. **版本新鲜度微调与三路融合生成**：
   - `rerank_parents` 在本地 Cross-Encoder 原始得分基础上施加有界实体命中加权与新版本优先微调（保留 `raw_rerank_score` 与 `bonus_score` 全量写入 Trace）；
   - 生成阶段将 **「① 官方结构化字典精确数值 + ② 英雄×海克斯梯度/胜率/避坑短评 + ③ Qdrant 高分社区攻略证据」** 三路拼装注入 Prompt；当知识库暂缺某冷门英雄文章但命中了官方海克斯词典与梯度时，路由至 `structured_grounded` 输出严谨的有据分析，而完全无关提问仍保持 `fallback_no_evidence` 防幻觉兜底。

### 9.4 V2 四阶段分步实施路线图
- **V2 阶段一（本次落地）：三引擎结构化数据底座 + 官方/统计数据同步 + 分块自动打标与三路融合问答**
  - 完成 PG 4 张新表及无损自动建列升级、`DictionarySyncService`（一键在线同步 + 本地全量快照 + CSV/JSON 胜率导入 + 手动覆写保护）、`EntityTagger` 自动打标、Qdrant 实体增强 RRF 检索、三路融合 Prompt 与工作台 **Tab 5（三引擎字典与胜率库）**。
- **V2 阶段二：三级响应加速 + 快慢双模型路由 + 阵容特征分桶双层缓存**
  - SSE 50ms 首屏直推「3 张候选海克斯胜率梯度+官方数值对比卡」；结构化提问跳过 `analyze_query` 大模型改写；`.env` 支持 `LLM_FAST_MODEL` / `LLM_MODEL` 快慢双模型分层；落地「内存 LRU + PG `answer_cache`」阵容特征分桶缓存与知识库变更自动失效。
- **V2 阶段三：3 秒零打字极速点选器 + 网页 `Ctrl+V` 截图 OCR + 本局已选记忆**
  - 前端上线 3 卡槽海克斯拼音首字母/银·金·彩颜色宫格极速点选器、剪贴板粘贴截图 OCR 自动填槽与本局已选海克斯 Combo 状态栏。
- **V2 阶段四：局内 `2999` 实时阵容出装同步 + 画中画置顶窗 & 手机战术副屏**
  - 后端对接只读 `https://127.0.0.1:2999/liveclientdata/allgamedata` 实时读取 10 人阵容与出装自动归类敌方阵容画像；前端支持 `Document Picture-in-Picture` 置顶迷你小窗与移动端局域网战术副屏。
