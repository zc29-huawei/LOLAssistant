# LOLassistent — 英雄联盟海克斯大乱斗 RAG 决策助手

基于 **FastAPI + LangGraph + PostgreSQL 16 + Qdrant + 本地 BGE (`bge-m3` & `bge-reranker-v2-m3`) + React/Vite** 构建的**全链路工程可追溯化**《英雄联盟》海克斯大乱斗 RAG 决策助手。

详细架构、数据库 ER 图与状态机流转见 [DESIGN.md](./DESIGN.md)。

---

## 核心特性

1. **两阶段可追溯入库管线**
   - **阶段一（URL 提取落盘）**：输入攻略网页 URL，通过 `Trafilatura` 提取正文并生成带 YAML Frontmatter 的 `.md` 文件落盘至 `data/extracted_urls/`，供开发者审阅下载，不静默污染向量库。
   - **阶段二（多格式统一上传入库）**：支持 `.md` / `.txt` / `.pdf`（`PyMuPDF` + 扫描页自动 OCR）/ `.docx`（`python-docx`）/ 图片（本地 `RapidOCR`）上传 → 数据清洗 → **结构感知父子块切分**（子块自动注入 `[文档标题 | 章节路径]` 上下文前缀）→ 父块存 PostgreSQL、子块稠密+稀疏向量存 Qdrant。
2. **LangGraph 条件闭环编排**
   - `Query 术语规范化` → `Qdrant 稠密+稀疏 RRF 混合检索` → `PG 关联去重提取父块` → `本地 bge-reranker-v2-m3 父块级重排` → **条件路由**（高分有据生成建议；低分自动改写重试一次；仍未命中则诚实防幻觉兜底）。
3. **全链路工程可追溯化 UI**
   - **海克斯决策顾问页**：展示带角标引用的海克斯推荐建议，并在右侧实时可视化 LangGraph 节点耗时瀑布、Query 改写记录、子块 RRF 召回与父块 Rerank 前后排名得分对比。
   - **RAG 工程工作台**：URL 提取归档管理、可调切分参数上传、文档清洗对比与「父块 → 子块」树状切分预览、PG+Qdrant 一键级联删除、历史问答 Trace 回放（Bad Case 诊断）。

---

## 快速启动指南（Windows）

### 1. 启动 PostgreSQL 16 与 Qdrant

推荐使用 Docker Desktop 一键拉起双存储引擎：

```powershell
cd D:\LOLassistent
docker compose up -d
```

- PostgreSQL 16：`localhost:5432`（库 `hextech_rag`，用户 `hextech`，密码 `hextech123`）
- Qdrant Dashboard：`http://localhost:6333/dashboard`

> **无 Docker 备选方案**：如果本地暂未运行 Docker，可在本机安装 PostgreSQL 16，并将 `.env` 中 `QDRANT_MODE` 改为 `local`（自动使用 `./storage/qdrant` 本地磁盘持久化模式）。

### 2. 配置环境变量

```powershell
Copy-Item .env.example .env
```

编辑 `.env`，至少填入你的云端大模型配置（支持 DeepSeek / 通义千问 / 硅基流动 / OpenAI / Gemini OpenAI 兼容端点）：

```ini
LLM_API_KEY=sk-xxxxxxxx
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_MODEL=deepseek-chat
# 如在国内下载 HuggingFace 模型较慢，建议取消下行注释：
HF_ENDPOINT=https://hf-mirror.com
```

### 3. 安装本地 GPU 推理模型依赖（适配 RTX 5060 CUDA 12.8）

后端核心依赖已安装在 `backend\.venv`（Python 3.11）。如需在本地 RTX 5060 上启用 `BAAI/bge-m3` 与 `BAAI/bge-reranker-v2-m3` 的 FP16 GPU 加速，运行一键安装脚本：

```powershell
.\backend\scripts\install_gpu_models.ps1
```

### 4. 启动后端服务

```powershell
cd D:\LOLassistent\backend
.\.venv\Scripts\uvicorn.exe app.main:app --reload --port 8000
```

启动后可直接访问：
- 完整 Web 应用（已自动托管 `frontend/dist` 构建产物）：`http://localhost:8000`
- FastAPI Swagger 接口文档：`http://localhost:8000/docs`

### 5. （可选）前端热更新开发模式

如需二次开发前端，可单独启动 Vite Dev Server（已配置 `/api` 代理至 `8000`）：

```powershell
cd D:\LOLassistent\frontend
npm run dev
```

访问 `http://localhost:5173`。

---

## 运行自动化测试

```powershell
cd D:\LOLassistent\backend
.\.venv\Scripts\pytest.exe -v
```

测试套件会验证：DOCX/Markdown 解析与清洗、结构感知父子切分与标题前缀注入、3 篇内置海克斯大乱斗种子攻略入库、Qdrant Dense+Sparse RRF 混合检索、LangGraph 正常命中与低分重试兜底双路径、QueryTrace 落库以及 PG+Qdrant 级联删除一致性。
