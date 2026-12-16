import { useState } from 'react'
import {
  Activity,
  ArrowDown,
  ArrowUp,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  Layers,
  Search,
  Sparkles,
  XCircle,
} from 'lucide-react'
import type { TracePayload } from '../api/client'

interface TracePanelProps {
  trace: TracePayload
  routeDecision: string
  totalLatencyMs: number
  traceId?: string
}

export function routeBadge(routeDecision: string) {
  if (routeDecision === 'fallback_no_evidence') {
    return {
      label: '知识库未覆盖（防幻觉兜底）',
      cls: 'bg-amber-500/15 text-amber-300 border-amber-500/40',
    }
  }
  if (routeDecision === 'structured_grounded') {
    return {
      label: '官方字典+梯度有据回答',
      cls: 'bg-indigo-500/15 text-indigo-300 border-indigo-500/40',
    }
  }
  if (routeDecision === 'retried_and_answered') {
    return {
      label: '自动改写重试后命中回答',
      cls: 'bg-cyan-500/15 text-cyan-300 border-cyan-500/40',
    }
  }
  return {
    label: '知识库有据回答',
    cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40',
  }
}

export function TracePanel({ trace, routeDecision, totalLatencyMs, traceId }: TracePanelProps) {
  const [showEmbedded, setShowEmbedded] = useState(false)
  const [expandedParentIds, setExpandedParentIds] = useState<Record<string, boolean>>({})
  const [sectionOpen, setSectionOpen] = useState({
    timings: true,
    rewrite: true,
    rerank: true,
    children: false,
  })

  const badge = routeBadge(routeDecision)
  const timingsEntries = Object.entries(trace.node_timings_ms || {})
  const maxTiming = Math.max(1, ...timingsEntries.map(([, v]) => v))

  const toggleParent = (id: string) =>
    setExpandedParentIds((prev) => ({ ...prev, [id]: !prev[id] }))

  return (
    <div className="space-y-4 text-sm">
      {/* Header summary */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 font-semibold text-cyan-300">
            <Activity className="h-4 w-4" />
            <span>LangGraph 全链路 Trace</span>
          </div>
          <span className={`rounded-full border px-2.5 py-0.5 text-xs font-medium ${badge.cls}`}>
            {badge.label}
          </span>
        </div>
        <div className="mt-2 flex flex-wrap gap-4 text-xs text-slate-400">
          <span className="flex items-center gap-1">
            <Clock className="h-3.5 w-3.5 text-amber-400" />
            总耗时：<strong className="text-slate-200">{totalLatencyMs} ms</strong>
          </span>
          <span>
            命中子块：<strong className="text-slate-200">{trace.retrieved_children.length}</strong>
          </span>
          <span>
            去重父块：<strong className="text-slate-200">{trace.reranked_parents.length}</strong>
          </span>
          <span>
            重排阈值：<strong className="text-amber-300">{trace.rerank_threshold}</strong>
          </span>
        </div>
        {traceId && (
          <div className="mt-1.5 font-mono text-[11px] text-slate-500">Trace ID: {traceId}</div>
        )}
        {((trace.structured_facts?.champions?.length ?? 0) > 0 ||
          (trace.structured_facts?.augments?.length ?? 0) > 0) && (
          <div className="mt-2.5 flex flex-wrap items-center gap-1.5 border-t border-slate-800/80 pt-2.5 text-[11px]">
            <span className="text-slate-500">三引擎实体命中：</span>
            {trace.structured_facts?.champions?.map((c) => (
              <span
                key={c.id}
                className="rounded border border-cyan-500/30 bg-cyan-500/10 px-1.5 py-0.5 text-cyan-200"
              >
                {c.name_zh}
                {c.aram_tier ? ` (${c.aram_tier})` : ''}
              </span>
            ))}
            {trace.structured_facts?.augments?.map((a) => (
              <span
                key={a.id}
                className="rounded border border-amber-500/30 bg-amber-500/10 px-1.5 py-0.5 text-amber-200"
              >
                {a.name_zh}
              </span>
            ))}
            {(trace.structured_facts?.stats?.length ?? 0) > 0 && (
              <span className="rounded border border-indigo-500/30 bg-indigo-500/10 px-1.5 py-0.5 text-indigo-200">
                命中 {trace.structured_facts?.stats?.length} 条梯度点评
              </span>
            )}
          </div>
        )}
      </div>

      {/* Node timings waterfall */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/70">
        <button
          type="button"
          onClick={() => setSectionOpen((s) => ({ ...s, timings: !s.timings }))}
          className="flex w-full items-center justify-between px-4 py-3 text-left font-medium text-slate-200"
        >
          <span className="flex items-center gap-2">
            <Clock className="h-4 w-4 text-amber-400" />
            节点执行耗时瀑布
          </span>
          {sectionOpen.timings ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
        </button>
        {sectionOpen.timings && (
          <div className="space-y-2 border-t border-slate-800/80 px-4 py-3">
            {timingsEntries.map(([nodeName, ms]) => (
              <div key={nodeName} className="space-y-1">
                <div className="flex justify-between text-xs">
                  <span className="font-mono text-slate-300">{nodeName}</span>
                  <span className="text-slate-400">{ms} ms</span>
                </div>
                <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
                  <div
                    className="h-full rounded-full bg-gradient-to-r from-cyan-500 to-amber-400"
                    style={{ width: `${Math.max(4, Math.round((ms / maxTiming) * 100))}%` }}
                  />
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Query rewrite history */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/70">
        <button
          type="button"
          onClick={() => setSectionOpen((s) => ({ ...s, rewrite: !s.rewrite }))}
          className="flex w-full items-center justify-between px-4 py-3 text-left font-medium text-slate-200"
        >
          <span className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-cyan-400" />
            Query 解析与改写记录 ({trace.rewritten_queries.length})
          </span>
          {sectionOpen.rewrite ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
        </button>
        {sectionOpen.rewrite && (
          <div className="space-y-2.5 border-t border-slate-800/80 px-4 py-3">
            {trace.rewritten_queries.map((q, idx) => (
              <div key={idx} className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-xs">
                <div className="flex items-center justify-between text-slate-400">
                  <span className="font-mono text-cyan-300">
                    Attempt #{q.attempt} · {q.stage}
                  </span>
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[11px]">{q.method}</span>
                </div>
                <div className="mt-1.5 text-slate-200">
                  <span className="text-slate-500">检索词：</span>
                  {q.rewritten}
                </div>
                {q.matched_aliases && q.matched_aliases.length > 0 && (
                  <div className="mt-1.5 flex flex-wrap gap-1.5">
                    {q.matched_aliases.map((al) => (
                      <span
                        key={al}
                        className="rounded border border-amber-500/30 bg-amber-500/10 px-1.5 py-0.5 text-[11px] text-amber-300"
                      >
                        {al}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Reranked parent chunks comparison */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/70">
        <button
          type="button"
          onClick={() => setSectionOpen((s) => ({ ...s, rerank: !s.rerank }))}
          className="flex w-full items-center justify-between px-4 py-3 text-left font-medium text-slate-200"
        >
          <span className="flex items-center gap-2">
            <Layers className="h-4 w-4 text-amber-400" />
            父块 Rerank 重排前后对比 ({trace.reranked_parents.length})
          </span>
          {sectionOpen.rerank ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
        </button>
        {sectionOpen.rerank && (
          <div className="space-y-2.5 border-t border-slate-800/80 px-4 py-3">
            {trace.reranked_parents.length === 0 ? (
              <div className="text-xs text-slate-500">本次检索未召回任何父块。</div>
            ) : (
              trace.reranked_parents.map((p) => {
                const isOpen = !!expandedParentIds[p.parent_id]
                const scorePct = Math.max(0, Math.min(100, Math.round(p.rerank_score * 100)))
                return (
                  <div
                    key={p.parent_id}
                    className={`rounded-lg border p-3 text-xs ${
                      p.passed_threshold
                        ? 'border-emerald-500/30 bg-slate-950/70'
                        : 'border-slate-800 bg-slate-950/40 opacity-75'
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[11px] text-slate-300">
                            重排前 #{p.pre_rerank_rank} → #{p.post_rerank_rank}
                          </span>
                          {p.rank_delta > 0 && (
                            <span className="inline-flex items-center text-[11px] text-emerald-400">
                              <ArrowUp className="h-3 w-3" />+{p.rank_delta}
                            </span>
                          )}
                          {p.rank_delta < 0 && (
                            <span className="inline-flex items-center text-[11px] text-rose-400">
                              <ArrowDown className="h-3 w-3" />
                              {p.rank_delta}
                            </span>
                          )}
                          {p.passed_threshold ? (
                            <span className="inline-flex items-center gap-0.5 text-emerald-400">
                              <CheckCircle2 className="h-3.5 w-3.5" /> 达标入选
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-0.5 text-slate-500">
                              <XCircle className="h-3.5 w-3.5" /> 低于阈值过滤
                            </span>
                          )}
                        </div>
                        <div className="mt-1 font-medium text-slate-100">
                          《{p.doc_title}》 · <span className="text-cyan-300">{p.section_path}</span>
                        </div>
                        {(p.patch_version || (p.hero_tags?.length ?? 0) > 0 || (p.augment_tags?.length ?? 0) > 0) && (
                          <div className="mt-1 flex flex-wrap gap-1 text-[10px]">
                            {p.patch_version && (
                              <span className="rounded bg-indigo-500/20 px-1.5 py-0.5 font-mono text-indigo-200">
                                Patch {p.patch_version}
                              </span>
                            )}
                            {p.bonus_score !== undefined && p.bonus_score !== 0 && (
                              <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 font-mono text-emerald-300">
                                实体/版本加权 {p.bonus_score > 0 ? `+${p.bonus_score.toFixed(2)}` : p.bonus_score.toFixed(2)}
                              </span>
                            )}
                          </div>
                        )}
                      </div>
                      <div className="text-right">
                        <div className="font-mono text-sm font-bold text-amber-300">
                          {p.rerank_score.toFixed(4)}
                        </div>
                        <div className="text-[11px] text-slate-500">
                          命中 {p.hit_children_count} 个子块
                        </div>
                      </div>
                    </div>

                    <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
                      <div
                        className={`h-full rounded-full ${
                          p.passed_threshold ? 'bg-emerald-400' : 'bg-slate-600'
                        }`}
                        style={{ width: `${scorePct}%` }}
                      />
                    </div>

                    <button
                      type="button"
                      onClick={() => toggleParent(p.parent_id)}
                      className="mt-2 text-[11px] text-cyan-400 hover:underline"
                    >
                      {isOpen ? '收起父块全文与来源' : '展开父块全文与命中子块'}
                    </button>

                    {isOpen && (
                      <div className="mt-2 space-y-2 border-t border-slate-800 pt-2">
                        {p.source_url && (
                          <div className="text-[11px] text-slate-400">
                            来源 URL：
                            <span className="break-all font-mono text-cyan-300">{p.source_url}</span>
                          </div>
                        )}
                        <pre className="max-h-56 overflow-y-auto whitespace-pre-wrap rounded bg-slate-900 p-2.5 font-sans text-xs leading-relaxed text-slate-200">
                          {p.content}
                        </pre>
                        {p.hit_children.length > 0 && (
                          <div className="space-y-1">
                            <div className="text-[11px] font-medium text-slate-400">
                              关联带出该父块的子块片段：
                            </div>
                            {p.hit_children.map((hc) => (
                              <div
                                key={hc.child_id}
                                className="rounded border border-slate-800 bg-slate-900/60 px-2 py-1 text-[11px] text-slate-300"
                              >
                                <span className="mr-2 font-mono text-cyan-400">
                                  RRF={hc.rrf_score.toFixed(4)}
                                </span>
                                {hc.raw_content}
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                )
              })
            )}
          </div>
        )}
      </div>

      {/* Qdrant Child hits */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/70">
        <button
          type="button"
          onClick={() => setSectionOpen((s) => ({ ...s, children: !s.children }))}
          className="flex w-full items-center justify-between px-4 py-3 text-left font-medium text-slate-200"
        >
          <span className="flex items-center gap-2">
            <Search className="h-4 w-4 text-cyan-400" />
            Qdrant 混合召回子块明细 ({trace.retrieved_children.length})
          </span>
          {sectionOpen.children ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
        </button>
        {sectionOpen.children && (
          <div className="space-y-2 border-t border-slate-800/80 px-4 py-3">
            <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-slate-400">
              <input
                type="checkbox"
                checked={showEmbedded}
                onChange={(e) => setShowEmbedded(e.target.checked)}
                className="rounded border-slate-700 bg-slate-900 accent-cyan-400"
              />
              显示注入「文档+章节标题」前缀后的向量化原文 (`embedded_content`)
            </label>
            <div className="max-h-72 space-y-2 overflow-y-auto pr-1">
              {trace.retrieved_children.map((c) => (
                <div
                  key={`${c.rank}-${c.child_id}`}
                  className="rounded-lg border border-slate-800 bg-slate-950/60 p-2.5 text-xs"
                >
                  <div className="flex items-center justify-between text-[11px] text-slate-400">
                    <span className="font-mono text-cyan-300">
                      #{c.rank} · RRF {c.rrf_score.toFixed(4)}
                    </span>
                    <span className="truncate max-w-[200px]">{c.section_path}</span>
                  </div>
                  <p className="mt-1 leading-relaxed text-slate-200">
                    {showEmbedded ? c.embedded_content : c.raw_content}
                  </p>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
