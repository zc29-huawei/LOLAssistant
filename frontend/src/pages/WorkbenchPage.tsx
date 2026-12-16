import { useEffect, useRef, useState } from 'react'
import {
  Activity,
  BookMarked,
  Database,
  Download,
  Eye,
  FileUp,
  Globe,
  Loader2,
  RefreshCw,
  Trash2,
} from 'lucide-react'
import {
  api,
  type DocumentDetail,
  type DocumentSummary,
  type ExtractedFile,
  type TraceDetailResponse,
  type TraceListItem,
} from '../api/client'
import { ChunkTreeModal } from '../components/ChunkTreeModal'
import { DictionaryPanel } from '../components/DictionaryPanel'
import { MarkdownContent } from '../components/MarkdownContent'
import { TracePanel, routeBadge } from '../components/TracePanel'

type TabKey = 'extract' | 'upload' | 'docs' | 'traces' | 'dictionary'

interface WorkbenchPageProps {
  onKnowledgeChange?: () => void
}

export function WorkbenchPage({ onKnowledgeChange }: WorkbenchPageProps) {
  const [tab, setTab] = useState<TabKey>('extract')

  // Stage 1: URL extractor & archives
  const [urlInput, setUrlInput] = useState('')
  const [extracting, setExtracting] = useState(false)
  const [extractedFiles, setExtractedFiles] = useState<ExtractedFile[]>([])
  const [seedFiles, setSeedFiles] = useState<ExtractedFile[]>([])
  const [previewFile, setPreviewFile] = useState<{
    filename: string
    local_path: string
    content: string
  } | null>(null)

  // Stage 2: Local upload + chunk params
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const [selectedFile, setSelectedFile] = useState<File | null>(null)
  const [parentSize, setParentSize] = useState(800)
  const [parentOverlap, setParentOverlap] = useState(100)
  const [childSize, setChildSize] = useState(200)
  const [childOverlap, setChildOverlap] = useState(30)
  const [patchVersion, setPatchVersion] = useState('')
  const [forceOverwrite, setForceOverwrite] = useState(false)
  const [uploading, setUploading] = useState(false)

  // Documents lineage
  const [documents, setDocuments] = useState<DocumentSummary[]>([])
  const [detailDoc, setDetailDoc] = useState<DocumentDetail | null>(null)

  // Traces replay
  const [traces, setTraces] = useState<TraceListItem[]>([])
  const [routeFilter, setRouteFilter] = useState('')
  const [selectedTrace, setSelectedTrace] = useState<TraceDetailResponse | null>(null)

  // Feedback toast
  const [notice, setNotice] = useState<{ type: 'ok' | 'err'; text: string } | null>(null)

  const showNotice = (type: 'ok' | 'err', text: string) => {
    setNotice({ type, text })
  }

  const refreshArchives = async () => {
    try {
      const [extRes, seedRes] = await Promise.all([
        api.listExtractedFiles(),
        api.listSeedFiles(),
      ])
      setExtractedFiles(extRes.files)
      setSeedFiles(seedRes.files)
    } catch (err) {
      showNotice('err', err instanceof Error ? err.message : '加载归档列表失败')
    }
  }

  const refreshDocuments = async () => {
    try {
      const res = await api.listDocuments()
      setDocuments(res.documents)
    } catch (err) {
      showNotice('err', err instanceof Error ? err.message : '加载文档列表失败')
    }
  }

  const refreshTraces = async (filter = routeFilter) => {
    try {
      const res = await api.listTraces(filter || undefined)
      setTraces(res.traces)
    } catch (err) {
      showNotice('err', err instanceof Error ? err.message : '加载历史 Trace 失败')
    }
  }

  useEffect(() => {
    refreshArchives()
    refreshDocuments()
    refreshTraces('')
  }, [])

  const handleExtractUrl = async () => {
    if (!urlInput.trim() || extracting) return
    setExtracting(true)
    setNotice(null)
    try {
      const res = await api.extractUrl(urlInput.trim())
      showNotice('ok', `已提取并落盘到本地：${res.local_path}（请审阅后再上传入库）`)
      setUrlInput('')
      await refreshArchives()
    } catch (err) {
      showNotice('err', err instanceof Error ? err.message : 'URL 提取失败')
    } finally {
      setExtracting(false)
    }
  }

  const handlePreviewArchive = async (filename: string, source: 'extracted' | 'seed') => {
    try {
      const res = await api.readArchiveFile(filename, source)
      setPreviewFile(res)
    } catch (err) {
      showNotice('err', err instanceof Error ? err.message : '预览文件失败')
    }
  }

  const handleIngestArchiveFile = async (filename: string, source: 'extracted' | 'seed') => {
    setUploading(true)
    setNotice(null)
    try {
      const doc = await api.ingestServerFile({
        filename,
        source,
        parent_chunk_size: parentSize,
        parent_chunk_overlap: parentOverlap,
        child_chunk_size: childSize,
        child_chunk_overlap: childOverlap,
        force_overwrite: forceOverwrite,
        patch_version: patchVersion.trim() || undefined,
      })
      showNotice(
        'ok',
        `《${doc.title}》入库完成：生成 ${doc.parent_count} 个父块（PG）与 ${doc.child_count} 个子块向量（Qdrant）`,
      )
      await refreshDocuments()
      onKnowledgeChange?.()
      setTab('docs')
    } catch (err) {
      showNotice('err', err instanceof Error ? err.message : '入库失败')
    } finally {
      setUploading(false)
    }
  }

  const handleUploadFile = async () => {
    if (!selectedFile || uploading) return
    setUploading(true)
    setNotice(null)
    try {
      const fd = new FormData()
      fd.append('file', selectedFile)
      fd.append('parent_chunk_size', String(parentSize))
      fd.append('parent_chunk_overlap', String(parentOverlap))
      fd.append('child_chunk_size', String(childSize))
      fd.append('child_chunk_overlap', String(childOverlap))
      fd.append('force_overwrite', String(forceOverwrite))
      if (patchVersion.trim()) {
        fd.append('patch_version', patchVersion.trim())
      }

      const doc = await api.uploadDocument(fd)
      showNotice(
        'ok',
        `《${doc.title}》解析清洗并入库成功：${doc.parent_count} 父块 / ${doc.child_count} 子块`,
      )
      setSelectedFile(null)
      if (fileInputRef.current) {
        fileInputRef.current.value = ''
      }
      await refreshDocuments()
      onKnowledgeChange?.()
      setTab('docs')
    } catch (err) {
      showNotice('err', err instanceof Error ? err.message : '上传入库失败')
    } finally {
      setUploading(false)
    }
  }

  const handleInspectDoc = async (docId: string) => {
    try {
      const detail = await api.getDocumentDetail(docId)
      setDetailDoc(detail)
    } catch (err) {
      showNotice('err', err instanceof Error ? err.message : '获取切分详情失败')
    }
  }

  const handleDeleteDoc = async (doc: DocumentSummary) => {
    if (!window.confirm(`确认同步删除《${doc.title}》的 PostgreSQL 父子块与 Qdrant 向量？`)) return
    try {
      await api.deleteDocument(doc.id)
      showNotice('ok', `已级联清理文档《${doc.title}》（PG + Qdrant）`)
      await refreshDocuments()
      onKnowledgeChange?.()
    } catch (err) {
      showNotice('err', err instanceof Error ? err.message : '删除文档失败')
    }
  }

  const handleInspectTrace = async (traceId: string) => {
    try {
      const detail = await api.getTraceDetail(traceId)
      setSelectedTrace(detail)
    } catch (err) {
      showNotice('err', err instanceof Error ? err.message : '获取 Trace 详情失败')
    }
  }

  const tabs: Array<{ key: TabKey; label: string; icon: typeof Globe }> = [
    { key: 'extract', label: '1. URL 提取落盘 & 种子库', icon: Globe },
    { key: 'upload', label: '2. 本地多格式上传入库', icon: FileUp },
    { key: 'docs', label: `3. 文档血缘与父子块 (${documents.length})`, icon: Database },
    { key: 'traces', label: `4. 历史问答 Trace 回放 (${traces.length})`, icon: Activity },
    { key: 'dictionary', label: '5. 三引擎字典与胜率库', icon: BookMarked },
  ]

  return (
    <div className="space-y-5">
      {/* Tabs */}
      <div className="flex flex-wrap gap-2">
        {tabs.map((t) => {
          const Icon = t.icon
          const active = tab === t.key
          return (
            <button
              key={t.key}
              type="button"
              onClick={() => setTab(t.key)}
              className={`inline-flex items-center gap-2 rounded-xl border px-4 py-2.5 text-sm font-medium transition ${
                active
                  ? 'border-cyan-400/50 bg-cyan-500/15 text-cyan-200'
                  : 'border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200'
              }`}
            >
              <Icon className="h-4 w-4" />
              <span>{t.label}</span>
            </button>
          )
        })}
      </div>

      {notice && (
        <div
          className={`rounded-xl border px-4 py-3 text-xs ${
            notice.type === 'ok'
              ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-200'
              : 'border-rose-500/40 bg-rose-500/10 text-rose-200'
          }`}
        >
          {notice.text}
        </div>
      )}

      {/* TAB 1: Stage 1 URL Extraction */}
      {tab === 'extract' && (
        <div className="space-y-6">
          <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
            <h2 className="text-sm font-semibold text-amber-300">
              阶段一：URL 网页攻略提取并落盘至本地归档（不静默入库）
            </h2>
            <p className="mt-1 text-xs text-slate-400">
              使用 Trafilatura 提取网页正文并写入带 Frontmatter 元数据的 Markdown 到{' '}
              <code className="text-cyan-300">data/extracted_urls/</code>，审阅无误后再走阶段二上传入库。
            </p>
            <div className="mt-4 flex flex-col gap-3 sm:flex-row">
              <input
                type="url"
                value={urlInput}
                onChange={(e) => setUrlInput(e.target.value)}
                placeholder="粘贴海克斯大乱斗攻略网页 URL（https://...）"
                className="flex-1 rounded-xl border border-slate-700 bg-slate-950 px-3.5 py-2.5 text-sm text-slate-100 placeholder-slate-500 focus:border-cyan-400 focus:outline-none"
              />
              <button
                type="button"
                disabled={extracting || !urlInput.trim()}
                onClick={handleExtractUrl}
                className="inline-flex items-center justify-center gap-2 rounded-xl bg-cyan-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
              >
                {extracting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Globe className="h-4 w-4" />}
                <span>{extracting ? '正在提取...' : '提取并保存本地'}</span>
              </button>
            </div>
          </div>

          {/* Extracted URLs archive */}
          <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-slate-100">
                已提取落盘文件（data/extracted_urls/）
              </h3>
              <button
                type="button"
                onClick={refreshArchives}
                className="inline-flex items-center gap-1 text-xs text-slate-400 hover:text-cyan-300"
              >
                <RefreshCw className="h-3.5 w-3.5" /> 刷新
              </button>
            </div>
            {extractedFiles.length === 0 ? (
              <p className="mt-3 text-xs text-slate-500">暂无已抓取的 URL 归档文件。</p>
            ) : (
              <div className="mt-3 space-y-2">
                {extractedFiles.map((f) => (
                  <div
                    key={f.filename}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-800 bg-slate-950/60 px-4 py-3 text-xs"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="font-medium text-slate-100">{f.title}</div>
                      <div className="mt-0.5 truncate font-mono text-[11px] text-slate-500">
                        {f.local_path} · {f.char_count} 字
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => handlePreviewArchive(f.filename, 'extracted')}
                        className="inline-flex items-center gap-1 rounded-lg border border-slate-700 px-2.5 py-1.5 text-slate-300 hover:border-cyan-500/50"
                      >
                        <Eye className="h-3.5 w-3.5" /> 预览
                      </button>
                      <a
                        href={`/api/extractor/files/${encodeURIComponent(f.filename)}?source=extracted&download=true`}
                        className="inline-flex items-center gap-1 rounded-lg border border-slate-700 px-2.5 py-1.5 text-slate-300 hover:border-amber-500/50"
                      >
                        <Download className="h-3.5 w-3.5" /> 下载
                      </a>
                      <button
                        type="button"
                        disabled={uploading}
                        onClick={() => handleIngestArchiveFile(f.filename, 'extracted')}
                        className="inline-flex items-center gap-1 rounded-lg bg-emerald-600/90 px-2.5 py-1.5 font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
                      >
                        <FileUp className="h-3.5 w-3.5" /> 确认入库
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Built-in seed docs */}
          <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5">
            <h3 className="text-sm font-semibold text-amber-300">
              内置海克斯大乱斗种子攻略（data/seed_docs/）
            </h3>
            <p className="mt-1 text-xs text-slate-400">
              开箱即用的示例攻略，可点击预览后直接送入阶段二标准入库管线测试全链路。
            </p>
            <div className="mt-3 space-y-2">
              {seedFiles.map((f) => (
                <div
                  key={f.filename}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-800 bg-slate-950/60 px-4 py-3 text-xs"
                >
                  <div>
                    <div className="font-medium text-slate-100">{f.title}</div>
                    <div className="mt-0.5 font-mono text-[11px] text-slate-500">
                      {f.filename} · {f.char_count} 字
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => handlePreviewArchive(f.filename, 'seed')}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-700 px-2.5 py-1.5 text-slate-300 hover:border-cyan-500/50"
                    >
                      <Eye className="h-3.5 w-3.5" /> 预览
                    </button>
                    <button
                      type="button"
                      disabled={uploading}
                      onClick={() => handleIngestArchiveFile(f.filename, 'seed')}
                      className="inline-flex items-center gap-1 rounded-lg bg-amber-500/90 px-2.5 py-1.5 font-semibold text-slate-950 hover:bg-amber-400 disabled:opacity-50"
                    >
                      <FileUp className="h-3.5 w-3.5" /> 送入入库管线
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </div>

          {previewFile && (
            <div className="rounded-2xl border border-cyan-500/30 bg-slate-900 p-5">
              <div className="flex items-center justify-between">
                <div className="text-xs font-semibold text-cyan-300">
                  文件预览：{previewFile.filename}
                </div>
                <button
                  type="button"
                  onClick={() => setPreviewFile(null)}
                  className="text-xs text-slate-400 hover:text-slate-100"
                >
                  关闭预览
                </button>
              </div>
              <pre className="mt-3 max-h-80 overflow-y-auto whitespace-pre-wrap rounded-xl bg-slate-950 p-4 font-mono text-xs leading-relaxed text-slate-200">
                {previewFile.content}
              </pre>
            </div>
          )}
        </div>
      )}

      {/* TAB 2: Stage 2 Local Multi-format Upload */}
      {tab === 'upload' && (
        <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-6">
          <h2 className="text-sm font-semibold text-amber-300">
            阶段二：本地多格式文档上传 → 解析清洗 → 父子块切分 → PG + Qdrant 双库入库
          </h2>
          <p className="mt-1 text-xs text-slate-400">
            支持格式：<code className="text-cyan-300">.md / .txt / .pdf / .docx / .png / .jpg / .jpeg / .webp</code>
            （PDF 扫描页与图片自动走本地 RapidOCR 离线提取）。
          </p>

          <div className="mt-5 grid grid-cols-1 gap-6 lg:grid-cols-2">
            {/* File dropzone */}
            <div className="flex flex-col justify-between rounded-xl border border-dashed border-slate-700 bg-slate-950/60 p-6">
              <div>
                <label className="block text-xs font-medium text-slate-300">选择本地文档</label>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".md,.txt,.pdf,.docx,.png,.jpg,.jpeg,.webp"
                  onChange={(e) => setSelectedFile(e.target.files?.[0] ?? null)}
                  className="mt-3 block w-full cursor-pointer text-xs text-slate-300 file:mr-3 file:rounded-lg file:border-0 file:bg-cyan-600 file:px-3.5 file:py-2 file:text-xs file:font-semibold file:text-white hover:file:bg-cyan-500"
                />
                {selectedFile && (
                  <div className="mt-3 flex items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-900 px-3 py-2 text-xs text-cyan-200">
                    <span className="truncate">
                      已选：{selectedFile.name} ({Math.round(selectedFile.size / 1024)} KB)
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedFile(null)
                        if (fileInputRef.current) {
                          fileInputRef.current.value = ''
                        }
                      }}
                      className="shrink-0 text-[11px] text-slate-400 hover:text-rose-300"
                    >
                      清除
                    </button>
                  </div>
                )}
              </div>

              <label className="mt-5 inline-flex cursor-pointer items-center gap-2 text-xs text-slate-300">
                <input
                  type="checkbox"
                  checked={forceOverwrite}
                  onChange={(e) => setForceOverwrite(e.target.checked)}
                  className="rounded border-slate-700 bg-slate-900 accent-amber-400"
                />
                若文档 SHA-256 已存在，强制覆盖并按新切分参数重新入库
              </label>
            </div>

            {/* Chunking parameters */}
            <div className="space-y-3 rounded-xl border border-slate-800 bg-slate-950/60 p-5 text-xs">
              <div className="font-medium text-slate-200">结构感知父子块切分参数（微调可追溯落库）</div>
              <div className="grid grid-cols-2 gap-3">
                <label className="space-y-1">
                  <span className="text-slate-400">父块大小（字）</span>
                  <input
                    type="number"
                    min={200}
                    max={3000}
                    value={parentSize}
                    onChange={(e) => setParentSize(Number(e.target.value))}
                    className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-slate-100"
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-slate-400">父块重叠（字）</span>
                  <input
                    type="number"
                    min={0}
                    max={500}
                    value={parentOverlap}
                    onChange={(e) => setParentOverlap(Number(e.target.value))}
                    className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-slate-100"
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-slate-400">子块大小（字）</span>
                  <input
                    type="number"
                    min={80}
                    max={800}
                    value={childSize}
                    onChange={(e) => setChildSize(Number(e.target.value))}
                    className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-slate-100"
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-slate-400">子块重叠（字）</span>
                  <input
                    type="number"
                    min={0}
                    max={200}
                    value={childOverlap}
                    onChange={(e) => setChildOverlap(Number(e.target.value))}
                    className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-slate-100"
                  />
                </label>
              </div>
              <label className="block space-y-1">
                <span className="text-slate-400">适用游戏版本号 Patch（可选，如 26.24，用于新版本优先提权）</span>
                <input
                  type="text"
                  value={patchVersion}
                  onChange={(e) => setPatchVersion(e.target.value)}
                  placeholder="留空则自动读取 Frontmatter"
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-slate-100 placeholder-slate-500"
                />
              </label>
              <p className="text-[11px] text-slate-500">
                入库时将自动对照三引擎词典为父子块打上 <code className="text-cyan-300">hero_tags / augment_tags</code>，并注入{' '}
                <code className="text-cyan-300">[文档标题 | 章节路径]</code> 前缀。
              </p>
            </div>
          </div>

          <div className="mt-5 flex justify-end">
            <button
              type="button"
              disabled={!selectedFile || uploading}
              onClick={handleUploadFile}
              className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-amber-500 to-orange-500 px-6 py-2.5 text-sm font-semibold text-slate-950 shadow-lg hover:from-amber-400 hover:to-orange-400 disabled:opacity-50"
            >
              {uploading ? <Loader2 className="h-4 w-4 animate-spin" /> : <FileUp className="h-4 w-4" />}
              <span>{uploading ? '解析切分并向量化入库中...' : '开始解析与双库入库'}</span>
            </button>
          </div>
        </div>
      )}

      {/* TAB 3: Documents Lineage Table */}
      {tab === 'docs' && (
        <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-100">
              已入库文档血缘台账（PostgreSQL + Qdrant）
            </h2>
            <button
              type="button"
              onClick={refreshDocuments}
              className="inline-flex items-center gap-1 text-xs text-slate-400 hover:text-cyan-300"
            >
              <RefreshCw className="h-3.5 w-3.5" /> 刷新
            </button>
          </div>

          {documents.length === 0 ? (
            <div className="mt-6 rounded-xl border border-dashed border-slate-800 p-8 text-center text-xs text-slate-500">
              知识库为空，请前往「Tab 1」一键送入内置种子攻略或「Tab 2」上传本地攻略文档。
            </div>
          ) : (
            <div className="mt-4 overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-800 text-slate-400">
                  <tr>
                    <th className="pb-2.5 pr-4">文档标题 / 文件名</th>
                    <th className="pb-2.5 pr-4">格式</th>
                    <th className="pb-2.5 pr-4">清洗字数</th>
                    <th className="pb-2.5 pr-4">父块 / 子块</th>
                    <th className="pb-2.5 pr-4">状态</th>
                    <th className="pb-2.5 text-right">操作</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {documents.map((doc) => (
                    <tr key={doc.id} className="hover:bg-slate-800/30">
                      <td className="py-3 pr-4">
                        <div className="font-medium text-slate-100">{doc.title}</div>
                        <div className="font-mono text-[11px] text-slate-500">{doc.filename}</div>
                        {(doc.patch_version || (doc.hero_tags?.length ?? 0) > 0 || (doc.augment_tags?.length ?? 0) > 0) && (
                          <div className="mt-1 flex flex-wrap gap-1 text-[10px]">
                            {doc.patch_version && (
                              <span className="rounded bg-indigo-500/20 px-1.5 py-0.5 font-mono text-indigo-200">
                                Patch {doc.patch_version}
                              </span>
                            )}
                            {(doc.hero_tags?.length ?? 0) > 0 && (
                              <span className="rounded bg-cyan-500/15 px-1.5 py-0.5 text-cyan-300">
                                英雄×{doc.hero_tags?.length}
                              </span>
                            )}
                            {(doc.augment_tags?.length ?? 0) > 0 && (
                              <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-amber-300">
                                海克斯×{doc.augment_tags?.length}
                              </span>
                            )}
                          </div>
                        )}
                        {doc.source_url && (
                          <div className="max-w-xs truncate text-[11px] text-cyan-400/80">
                            {doc.source_url}
                          </div>
                        )}
                      </td>
                      <td className="py-3 pr-4 font-mono text-slate-300">{doc.file_ext}</td>
                      <td className="py-3 pr-4 text-slate-300">
                        {doc.raw_char_count} → <strong className="text-cyan-300">{doc.cleaned_char_count}</strong>
                      </td>
                      <td className="py-3 pr-4">
                        <span className="text-amber-300">{doc.parent_count}</span> /{' '}
                        <span className="text-cyan-300">{doc.child_count}</span>
                      </td>
                      <td className="py-3 pr-4">
                        <span
                          className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                            doc.status === 'ready'
                              ? 'bg-emerald-500/15 text-emerald-300'
                              : doc.status === 'failed'
                                ? 'bg-rose-500/15 text-rose-300'
                                : 'bg-amber-500/15 text-amber-300'
                          }`}
                        >
                          {doc.status}
                        </span>
                      </td>
                      <td className="py-3 text-right">
                        <div className="inline-flex items-center gap-2">
                          <button
                            type="button"
                            onClick={() => handleInspectDoc(doc.id)}
                            className="inline-flex items-center gap-1 rounded-lg border border-slate-700 px-2.5 py-1 text-cyan-300 hover:border-cyan-500/50"
                          >
                            <Eye className="h-3.5 w-3.5" /> 父子块预览
                          </button>
                          <button
                            type="button"
                            onClick={() => handleDeleteDoc(doc)}
                            className="inline-flex items-center gap-1 rounded-lg border border-rose-500/30 px-2.5 py-1 text-rose-300 hover:bg-rose-500/15"
                          >
                            <Trash2 className="h-3.5 w-3.5" /> 级联删除
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* TAB 4: Historical Query Traces Replay */}
      {tab === 'traces' && (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
          <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5 lg:col-span-5">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-slate-100">历史问答 Trace 日志</h2>
              <select
                value={routeFilter}
                onChange={(e) => {
                  setRouteFilter(e.target.value)
                  refreshTraces(e.target.value)
                }}
                className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-200"
              >
                <option value="">全部路由</option>
                <option value="answered">正常命中 (answered)</option>
                <option value="retried_and_answered">改写重试命中</option>
                <option value="fallback_no_evidence">未覆盖兜底 (Bad Case)</option>
              </select>
            </div>

            <div className="mt-4 max-h-[540px] space-y-2 overflow-y-auto pr-1">
              {traces.length === 0 ? (
                <div className="text-xs text-slate-500">暂无历史 Trace 记录。</div>
              ) : (
                traces.map((tr) => {
                  const badge = routeBadge(tr.route_decision)
                  const isSel = selectedTrace?.id === tr.id
                  return (
                    <button
                      key={tr.id}
                      type="button"
                      onClick={() => handleInspectTrace(tr.id)}
                      className={`w-full rounded-xl border p-3 text-left text-xs transition ${
                        isSel
                          ? 'border-cyan-400/60 bg-cyan-500/10'
                          : 'border-slate-800 bg-slate-950/60 hover:border-slate-700'
                      }`}
                    >
                      <div className="line-clamp-2 font-medium text-slate-100">{tr.user_query}</div>
                      <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px]">
                        <span className={`rounded-full border px-2 py-0.5 ${badge.cls}`}>
                          {badge.label}
                        </span>
                        <span className="text-slate-400">
                          {tr.total_latency_ms}ms · Top分:{' '}
                          {tr.top_rerank_score !== null ? tr.top_rerank_score.toFixed(3) : '-'}
                        </span>
                      </div>
                    </button>
                  )
                })
              )}
            </div>
          </div>

          <div className="lg:col-span-7">
            {selectedTrace ? (
              <div className="space-y-4">
                <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-4 text-xs">
                  <div className="font-semibold text-amber-300">提问：{selectedTrace.user_query}</div>
                  <div className="mt-2 max-h-56 overflow-y-auto pr-1">
                    <MarkdownContent content={selectedTrace.final_answer} className="text-xs" />
                  </div>
                </div>
                <TracePanel
                  trace={selectedTrace.trace}
                  routeDecision={selectedTrace.route_decision}
                  totalLatencyMs={selectedTrace.total_latency_ms}
                  traceId={selectedTrace.id}
                />
              </div>
            ) : (
              <div className="flex h-full min-h-[280px] items-center justify-center rounded-2xl border border-dashed border-slate-800 text-xs text-slate-500">
                点击左侧任意历史问答记录回放完整检索、父块重排与路由轨迹
              </div>
            )}
          </div>
        </div>
      )}

      {/* TAB 5: Three-Engine Dictionary & Hero-Augment Stats */}
      {tab === 'dictionary' && (
        <DictionaryPanel onNotice={showNotice} onDictionaryChange={onKnowledgeChange} />
      )}

      {detailDoc && <ChunkTreeModal doc={detailDoc} onClose={() => setDetailDoc(null)} />}
    </div>
  )
}
