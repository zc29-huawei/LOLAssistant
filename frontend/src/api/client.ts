export interface HealthStatus {
  status: string
  database: { ok: boolean; dialect?: string; error?: string | null }
  qdrant: {
    ok: boolean
    mode?: string
    collection?: string
    points_count?: number
    error?: string
  }
  models: {
    embedding_model: string
    reranker_model: string
    device: string
    llm_model: string
    llm_configured: boolean
  }
}

export interface ExtractedFile {
  filename: string
  local_path: string
  title: string
  source_url?: string | null
  extracted_at: string
  size_bytes?: number
  char_count: number
  preview?: string
}

export interface DocumentSummary {
  id: string
  filename: string
  title: string
  file_ext: string
  file_hash: string
  source_url?: string | null
  raw_file_path: string
  cleaned_md_path: string
  raw_char_count: number
  cleaned_char_count: number
  chunk_config: Record<string, unknown>
  parent_count: number
  child_count: number
  status: 'indexing' | 'ready' | 'failed' | string
  error_message?: string | null
  created_at?: string | null
}

export interface ChildChunkItem {
  id: string
  chunk_index: number
  raw_content: string
  embedded_content: string
  char_count: number
}

export interface ParentChunkItem {
  id: string
  chunk_index: number
  section_path: string
  content: string
  char_count: number
  child_chunks: ChildChunkItem[]
}

export interface DocumentDetail extends DocumentSummary {
  cleaned_content: string
  parent_chunks: ParentChunkItem[]
}

export interface RewrittenQueryItem {
  attempt: number
  stage: string
  method: string
  original: string
  rewritten: string
  matched_aliases?: string[]
}

export interface RetrievedChildTrace {
  rank: number
  child_id: string
  parent_id: string
  doc_id: string
  doc_title: string
  section_path: string
  rrf_score: number
  raw_content: string
  embedded_content: string
}

export interface RerankedParentTrace {
  parent_id: string
  doc_id: string
  doc_title: string
  filename: string
  source_url?: string | null
  section_path: string
  content: string
  char_count: number
  pre_rerank_rank: number
  post_rerank_rank: number
  rank_delta: number
  hit_children_count: number
  best_child_rrf_score: number
  rerank_score: number
  passed_threshold: boolean
  hit_children: Array<{ child_id: string; rrf_score: number; raw_content: string }>
}

export interface CitationItem {
  index: number
  parent_id: string
  doc_id: string
  doc_title: string
  filename: string
  source_url?: string | null
  section_path: string
  rerank_score: number
  snippet: string
}

export interface TracePayload {
  rewritten_queries: RewrittenQueryItem[]
  retrieved_children: RetrievedChildTrace[]
  recalled_parents: RerankedParentTrace[]
  reranked_parents: RerankedParentTrace[]
  node_timings_ms: Record<string, number>
  rerank_threshold: number
}

export type AnswerMode = 'fast' | 'detailed'

export interface AskResponse {
  trace_id: string
  user_query: string
  answer_mode?: AnswerMode
  route_decision: 'answered' | 'retried_and_answered' | 'fallback_no_evidence' | string
  final_answer: string
  citations: CitationItem[]
  total_latency_ms: number
  trace: TracePayload
}

export interface TraceListItem {
  id: string
  user_query: string
  route_decision: string
  total_latency_ms: number
  retrieved_children_count: number
  reranked_parents_count: number
  top_rerank_score: number | null
  created_at: string | null
}

export interface TraceDetailResponse {
  id: string
  user_query: string
  route_decision: string
  final_answer: string
  total_latency_ms: number
  created_at: string | null
  trace: TracePayload
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init)
  if (!res.ok) {
    let msg = `请求失败 (${res.status})`
    try {
      const data = await res.json()
      if (data?.detail) msg = String(data.detail)
    } catch {
      // ignore json parse error
    }
    throw new Error(msg)
  }
  return res.json() as Promise<T>
}

export const api = {
  getHealth: () => requestJson<HealthStatus>('/api/health'),

  extractUrl: (url: string) =>
    requestJson<ExtractedFile>('/api/extractor/extract-url', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url }),
    }),

  listExtractedFiles: () => requestJson<{ files: ExtractedFile[] }>('/api/extractor/files'),
  listSeedFiles: () => requestJson<{ files: ExtractedFile[] }>('/api/extractor/seed-files'),

  readArchiveFile: (filename: string, source: 'extracted' | 'seed') =>
    requestJson<{ filename: string; local_path: string; content: string; char_count: number }>(
      `/api/extractor/files/${encodeURIComponent(filename)}?source=${source}`,
    ),

  uploadDocument: (formData: FormData) =>
    requestJson<DocumentSummary>('/api/documents/upload', {
      method: 'POST',
      body: formData,
    }),

  ingestServerFile: (payload: {
    filename: string
    source: 'extracted' | 'seed'
    parent_chunk_size: number
    parent_chunk_overlap: number
    child_chunk_size: number
    child_chunk_overlap: number
    force_overwrite: boolean
  }) =>
    requestJson<DocumentSummary>('/api/documents/ingest-server-file', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  listDocuments: () => requestJson<{ documents: DocumentSummary[] }>('/api/documents'),
  getDocumentDetail: (docId: string) =>
    requestJson<DocumentDetail>(`/api/documents/${encodeURIComponent(docId)}`),
  deleteDocument: (docId: string) =>
    requestJson<{ deleted: boolean; doc_id: string }>(
      `/api/documents/${encodeURIComponent(docId)}`,
      { method: 'DELETE' },
    ),

  askAdvisor: (query: string, answerMode: AnswerMode = 'fast') =>
    requestJson<AskResponse>('/api/chat/ask', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query, answer_mode: answerMode }),
    }),

  askAdvisorStream: async (
    query: string,
    answerMode: AnswerMode,
    handlers: {
      signal?: AbortSignal
      onStage?: (data: { node: string; label: string }) => void
      onCitations?: (data: { route_decision: string; citations: CitationItem[] }) => void
      onDelta?: (text: string) => void
      onDone?: (resp: AskResponse) => void
    },
  ): Promise<void> => {
    const res = await fetch('/api/chat/ask-stream', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query, answer_mode: answerMode }),
      signal: handlers.signal,
    })
    if (!res.ok) {
      let msg = `请求失败 (${res.status})`
      try {
        const data = await res.json()
        if (data?.detail) msg = String(data.detail)
      } catch {
        // ignore
      }
      throw new Error(msg)
    }
    if (!res.body) {
      throw new Error('浏览器不支持流式响应读取。')
    }

    const reader = res.body.getReader()
    const decoder = new TextDecoder('utf-8')
    let buffer = ''
    let receivedDone = false

    const dispatchEvent = (rawBlock: string) => {
      const lines = rawBlock.split(/\r?\n/)
      let eventName = 'message'
      const dataLines: string[] = []
      for (const line of lines) {
        if (line.startsWith('event:')) {
          eventName = line.slice(6).trim()
        } else if (line.startsWith('data:')) {
          dataLines.push(line.slice(5).trimStart())
        }
      }
      if (dataLines.length === 0) return
      const payload = JSON.parse(dataLines.join('\n'))
      if (eventName === 'stage') {
        handlers.onStage?.(payload)
      } else if (eventName === 'citations') {
        handlers.onCitations?.(payload)
      } else if (eventName === 'delta') {
        handlers.onDelta?.(String(payload.text ?? ''))
      } else if (eventName === 'done') {
        receivedDone = true
        handlers.onDone?.(payload as AskResponse)
      } else if (eventName === 'error') {
        throw new Error(String(payload.detail ?? '流式问答执行失败'))
      }
    }

    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const blocks = buffer.split(/\r?\n\r?\n/)
      buffer = blocks.pop() ?? ''
      for (const block of blocks) {
        if (block.trim()) {
          dispatchEvent(block)
        }
      }
    }
    if (buffer.trim()) {
      dispatchEvent(buffer)
    }
    if (!receivedDone) {
      throw new Error('流式连接意外中断，未收到完整结束信号。')
    }
  },

  listTraces: (routeDecision?: string) => {
    const qs = routeDecision ? `?route_decision=${encodeURIComponent(routeDecision)}` : ''
    return requestJson<{ traces: TraceListItem[] }>(`/api/traces${qs}`)
  },

  getTraceDetail: (traceId: string) =>
    requestJson<TraceDetailResponse>(`/api/traces/${encodeURIComponent(traceId)}`),
}
