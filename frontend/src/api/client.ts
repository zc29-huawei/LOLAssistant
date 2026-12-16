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
  dictionary?: {
    champions: number
    augments: number
    stats: number
  }
  models: {
    embedding_model: string
    reranker_model: string
    device: string
    llm_model: string
    llm_fast_model?: string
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
  patch_version?: string | null
  hero_tags?: string[]
  augment_tags?: string[]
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
  patch_version?: string | null
  hero_tags?: string[]
  augment_tags?: string[]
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
  patch_version?: string | null
  hero_tags?: string[]
  augment_tags?: string[]
  section_path: string
  content: string
  char_count: number
  pre_rerank_rank: number
  post_rerank_rank: number
  rank_delta: number
  hit_children_count: number
  best_child_rrf_score: number
  raw_rerank_score?: number
  bonus_score?: number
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

export interface StructuredFactsPayload {
  champions?: Array<{
    id: string
    name_zh: string
    title_zh?: string
    roles?: string[]
    aram_tier?: string | null
    aram_win_rate?: number | null
  }>
  augments?: Array<{
    id: string
    name_zh: string
    name_en?: string
    rarity: string
    description_zh: string
    tags?: string[]
  }>
  stats?: Array<{
    champion_id: string
    champion_name: string
    augment_id: string
    augment_name: string
    tier: string
    win_rate?: number | null
    synergy_note?: string
  }>
}

export interface TracePayload {
  rewritten_queries: RewrittenQueryItem[]
  retrieved_children: RetrievedChildTrace[]
  recalled_parents: RerankedParentTrace[]
  reranked_parents: RerankedParentTrace[]
  node_timings_ms: Record<string, number>
  rerank_threshold: number
  detected_heroes?: string[]
  detected_augments?: string[]
  structured_facts?: StructuredFactsPayload
}

export interface DictionarySummary {
  champions: number
  items: number
  augments: number
  augments_by_rarity: { silver: number; gold: number; prismatic: number }
  custom_overrides: number
  stats: number
  patch_version: string | null
  snapshot_exists: boolean
}

export interface ChampionItem {
  id: string
  hero_numeric_id?: string | null
  name_zh: string
  title_zh: string
  name_en: string
  roles: string[]
  aliases: string[]
  pinyin_full: string
  pinyin_initials: string
  aram_tier?: string | null
  aram_win_rate?: number | null
  icon_url?: string | null
  patch_version?: string | null
}

export interface OcrAugmentCandidate {
  id: string
  name_zh: string
  rarity: 'silver' | 'gold' | 'prismatic' | string
  description_zh: string
  confidence: number
  matched_text: string
}

export interface OcrAugmentsResponse {
  raw_text: string
  candidates: OcrAugmentCandidate[]
  detected_hero?: {
    id: string
    name_zh: string
    title_zh?: string | null
    aram_tier?: string | null
    aram_win_rate?: number | null
  } | null
  elapsed_ms: number
}

export interface LivePlayerInfo {
  champion_id: string
  champion_name: string
  title_zh: string
  roles: string[]
  aram_tier?: string | null
  aram_win_rate?: number | null
  level: number
  kills: number
  deaths: number
  assists: number
  items: Array<{ item_id: number; name: string; count: number }>
  is_me: boolean
}

export interface LiveGameSnapshot {
  in_game: boolean
  message?: string
  game_mode?: string
  game_time_sec?: number
  active_hero?: LivePlayerInfo | null
  allies?: LivePlayerInfo[]
  enemies?: LivePlayerInfo[]
  enemy_tags?: string[]
  enemy_profile?: string
}

export interface LanInfoResponse {
  port: number
  lan_ips: string[]
  urls: string[]
  bind_hint: string
}

export interface AugmentItem {
  id: string
  api_name?: string | null
  name_zh: string
  name_en: string
  rarity: 'silver' | 'gold' | 'prismatic' | string
  description_zh: string
  tags: string[]
  aliases: string[]
  pinyin_full: string
  pinyin_initials: string
  icon_url?: string | null
  patch_version?: string | null
  is_custom_override: boolean
}

export interface HeroAugmentStatItem {
  id: string
  champion_id: string
  champion_name: string
  augment_id: string
  augment_name: string
  augment_rarity?: string | null
  tier: string
  win_rate?: number | null
  pick_rate?: number | null
  synergy_note: string
  source: string
  patch_version?: string | null
}

export type AnswerMode = 'fast' | 'detailed'

export interface AugmentCardItem {
  augment_id: string
  name_zh: string
  rarity: 'silver' | 'gold' | 'prismatic' | string
  description_zh: string
  tags: string[]
  tier?: string | null
  win_rate?: number | null
  synergy_note?: string
  tier_scope?: 'hero' | 'general' | null
  recommended?: boolean
}

export interface AugmentCardsPayload {
  hero?: {
    id: string
    name_zh: string
    title_zh?: string | null
    aram_tier?: string | null
    aram_win_rate?: number | null
  } | null
  cards: AugmentCardItem[]
  detected_heroes?: string[]
  detected_augments?: string[]
  elapsed_ms?: number
}

export interface AskOptions {
  forceRefresh?: boolean
  hero?: string
  candidates?: string[]
  ownedAugments?: string[]
  enemyProfile?: string
}

export interface AnswerCacheStats {
  enabled: boolean
  memory_entries: number
  persisted_entries: number
  total_hits: number
}

export interface AskResponse {
  trace_id: string
  user_query: string
  answer_mode?: AnswerMode
  route_decision: 'answered' | 'retried_and_answered' | 'fallback_no_evidence' | string
  final_answer: string
  citations: CitationItem[]
  total_latency_ms: number
  cache_hit?: boolean
  cache_level?: 'memory' | 'postgres' | string
  cache_original_latency_ms?: number
  augment_cards?: AugmentCardsPayload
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
    patch_version?: string | null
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

  askAdvisor: (query: string, answerMode: AnswerMode = 'fast', options?: AskOptions) =>
    requestJson<AskResponse>('/api/chat/ask', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        query,
        answer_mode: answerMode,
        hero: options?.hero,
        candidates: options?.candidates ?? [],
        owned_augments: options?.ownedAugments ?? [],
        enemy_profile: options?.enemyProfile ?? '',
        force_refresh: options?.forceRefresh ?? false,
      }),
    }),

  askAdvisorStream: async (
    query: string,
    answerMode: AnswerMode,
    handlers: {
      signal?: AbortSignal
      options?: AskOptions
      onStage?: (data: { node: string; label: string }) => void
      onAugmentCards?: (data: AugmentCardsPayload) => void
      onCitations?: (data: { route_decision: string; citations: CitationItem[] }) => void
      onDelta?: (text: string) => void
      onDone?: (resp: AskResponse) => void
    },
  ): Promise<void> => {
    const opts = handlers.options
    const res = await fetch('/api/chat/ask-stream', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        query,
        answer_mode: answerMode,
        hero: opts?.hero,
        candidates: opts?.candidates ?? [],
        owned_augments: opts?.ownedAugments ?? [],
        enemy_profile: opts?.enemyProfile ?? '',
        force_refresh: opts?.forceRefresh ?? false,
      }),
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
      } else if (eventName === 'augment_cards') {
        handlers.onAugmentCards?.(payload as AugmentCardsPayload)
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

  getCacheStats: () => requestJson<AnswerCacheStats>('/api/chat/cache/stats'),
  clearAnswerCache: () =>
    requestJson<{ cleared: number }>('/api/chat/cache', {
      method: 'DELETE',
    }),

  getLiveStatus: () => requestJson<LiveGameSnapshot>('/api/live/status'),
  getLanInfo: () => requestJson<LanInfoResponse>('/api/live/lan-info'),

  ocrAugments: (file: File | Blob, filename = 'clipboard.png') => {
    const form = new FormData()
    form.append('file', file, file instanceof File ? file.name : filename)
    return requestJson<OcrAugmentsResponse>('/api/chat/ocr-augments', {
      method: 'POST',
      body: form,
    })
  },

  listTraces: (routeDecision?: string) => {
    const qs = routeDecision ? `?route_decision=${encodeURIComponent(routeDecision)}` : ''
    return requestJson<{ traces: TraceListItem[] }>(`/api/traces${qs}`)
  },

  getTraceDetail: (traceId: string) =>
    requestJson<TraceDetailResponse>(`/api/traces/${encodeURIComponent(traceId)}`),

  getDictionarySummary: () => requestJson<DictionarySummary>('/api/dictionary/summary'),

  syncDictionary: (overwriteCustom = false) =>
    requestJson<{
      patch_version: string
      counts: { champions: number; items: number; augments: number; stats: number }
      sources: Record<string, string>
    }>('/api/dictionary/sync', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ overwrite_custom: overwriteCustom }),
    }),

  listChampions: (params?: { q?: string; limit?: number }) => {
    const sp = new URLSearchParams()
    if (params?.q) sp.set('q', params.q)
    if (params?.limit) sp.set('limit', String(params.limit))
    const qs = sp.toString() ? `?${sp.toString()}` : ''
    return requestJson<{ total: number; champions: ChampionItem[] }>(`/api/dictionary/champions${qs}`)
  },

  listAugments: (params?: { q?: string; rarity?: string; limit?: number }) => {
    const sp = new URLSearchParams()
    if (params?.q) sp.set('q', params.q)
    if (params?.rarity) sp.set('rarity', params.rarity)
    if (params?.limit) sp.set('limit', String(params.limit))
    const qs = sp.toString() ? `?${sp.toString()}` : ''
    return requestJson<{ total: number; augments: AugmentItem[] }>(`/api/dictionary/augments${qs}`)
  },

  upsertAugment: (payload: {
    id?: string
    name_zh: string
    name_en?: string
    rarity: 'silver' | 'gold' | 'prismatic'
    description_zh: string
    tags?: string[]
    aliases?: string[]
    patch_version?: string
  }) =>
    requestJson<AugmentItem>('/api/dictionary/augments', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  listHeroAugmentStats: (params?: { champion?: string; augment?: string; tier?: string; limit?: number }) => {
    const sp = new URLSearchParams()
    if (params?.champion) sp.set('champion', params.champion)
    if (params?.augment) sp.set('augment', params.augment)
    if (params?.tier) sp.set('tier', params.tier)
    if (params?.limit) sp.set('limit', String(params.limit))
    const qs = sp.toString() ? `?${sp.toString()}` : ''
    return requestJson<{ total: number; stats: HeroAugmentStatItem[] }>(`/api/dictionary/stats${qs}`)
  },

  importHeroAugmentStats: (payload: {
    format: 'csv' | 'json'
    csv_text?: string
    records?: Array<Record<string, unknown>>
    patch_version?: string
  }) =>
    requestJson<{ imported: number; skipped: number; total_stats: number }>('/api/dictionary/stats/import', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
}
