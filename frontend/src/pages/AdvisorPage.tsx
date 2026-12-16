import { useRef, useState } from 'react'
import { BookOpen, FileText, Loader2, Send, Sparkles, Zap } from 'lucide-react'
import { api, type AnswerMode, type AskResponse, type CitationItem } from '../api/client'
import { MarkdownContent } from '../components/MarkdownContent'
import { TracePanel, routeBadge } from '../components/TracePanel'

const SAMPLE_QUESTIONS = [
  '光辉（拉克丝）同时刷出珠光护手、尤里卡、你摸不到应该选哪个？怎么出装？',
  '盖伦拿了一板一眼和逃跑计划还能出纯肉心之钢吗？推荐什么装备？',
  '瑞兹刷到由心及物有什么联动机制？',
  '海克斯大乱斗为什么说不能盲目裸心之钢？',
]

export function AdvisorPage() {
  const [query, setQuery] = useState('')
  const [answerMode, setAnswerMode] = useState<AnswerMode>('fast')
  const [loading, setLoading] = useState(false)
  const [stageLabel, setStageLabel] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [streamAnswer, setStreamAnswer] = useState('')
  const [streamCitations, setStreamCitations] = useState<CitationItem[]>([])
  const [streamRoute, setStreamRoute] = useState('')
  const [result, setResult] = useState<AskResponse | null>(null)
  const abortRef = useRef<AbortController | null>(null)

  const handleAsk = async (q?: string) => {
    const target = (q ?? query).trim()
    if (!target || loading) return
    if (q) setQuery(q)

    abortRef.current?.abort()
    const controller = new AbortController()
    abortRef.current = controller

    setLoading(true)
    setError(null)
    setResult(null)
    setStreamAnswer('')
    setStreamCitations([])
    setStreamRoute('')
    setStageLabel('连接流式通道...')

    try {
      await api.askAdvisorStream(target, answerMode, {
        signal: controller.signal,
        onStage: (data) => setStageLabel(data.label),
        onCitations: (data) => {
          setStreamRoute(data.route_decision)
          setStreamCitations(data.citations)
        },
        onDelta: (text) => {
          setStreamAnswer((prev) => prev + text)
        },
        onDone: (resp) => {
          setResult(resp)
          setStreamAnswer(resp.final_answer)
          setStreamCitations(resp.citations)
          setStreamRoute(resp.route_decision)
          setStageLabel('')
        },
      })
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') return
      setError(err instanceof Error ? err.message : '问答请求失败')
    } finally {
      setLoading(false)
    }
  }

  const displayedAnswer = result ? result.final_answer : streamAnswer
  const displayedCitations = result ? result.citations : streamCitations
  const displayedRoute = result ? result.route_decision : streamRoute
  const showAnswerCard = Boolean(result || streamAnswer || (loading && streamCitations.length > 0))

  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
      {/* Left: Advisor Q&A */}
      <div className="space-y-5 lg:col-span-7">
        <div className="hextech-glow rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2 text-sm font-semibold text-amber-300">
              <Sparkles className="h-4 w-4" />
              <span>海克斯强化选择与出装咨询</span>
            </div>

            {/* Fast / Detailed Dual-Mode Switch */}
            <div className="inline-flex rounded-xl border border-slate-700/80 bg-slate-950/80 p-0.5 text-xs">
              <button
                type="button"
                disabled={loading}
                onClick={() => setAnswerMode('fast')}
                title="结论先行，350~550 字精炼输出，适合大乱斗选牌倒计时"
                className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 font-medium transition ${
                  answerMode === 'fast'
                    ? 'bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-500/40'
                    : 'text-slate-400 hover:text-slate-200'
                } disabled:opacity-60`}
              >
                <Zap className="h-3.5 w-3.5 text-amber-300" />
                <span>极速实战</span>
              </button>
              <button
                type="button"
                disabled={loading}
                onClick={() => setAnswerMode('detailed')}
                title="完整四段论解析（机制联动、出装路线与避坑细节）"
                className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 font-medium transition ${
                  answerMode === 'detailed'
                    ? 'bg-amber-500/20 text-amber-200 ring-1 ring-amber-500/40'
                    : 'text-slate-400 hover:text-slate-200'
                } disabled:opacity-60`}
              >
                <FileText className="h-3.5 w-3.5" />
                <span>详细解析</span>
              </button>
            </div>
          </div>
          <p className="mt-1.5 text-xs text-slate-400">
            {answerMode === 'fast'
              ? '当前为「极速实战模式」：流式输出 + 精简结论（350~550 字），秒出三选一答案与出装思路。'
              : '当前为「详细解析模式」：流式输出完整四段论机制解析、多阵容对照表与出装避坑指南。'}
          </p>

          <form
            onSubmit={(e) => {
              e.preventDefault()
              handleAsk()
            }}
            className="mt-4 space-y-3"
          >
            <textarea
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              rows={3}
              placeholder="例如：拉克丝刷出珠光护手、尤里卡、你摸不到，对面有两个心之钢坦克，选哪个最好？"
              className="w-full rounded-xl border border-slate-700 bg-slate-950/90 p-3.5 text-sm text-slate-100 placeholder-slate-500 focus:border-cyan-400 focus:outline-none"
            />
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap gap-1.5">
                {SAMPLE_QUESTIONS.map((sq, idx) => (
                  <button
                    key={idx}
                    type="button"
                    disabled={loading}
                    onClick={() => handleAsk(sq)}
                    className="rounded-full border border-slate-700/80 bg-slate-800/70 px-2.5 py-1 text-[11px] text-slate-300 transition hover:border-cyan-500/50 hover:text-cyan-200 disabled:opacity-50"
                  >
                    示例 {idx + 1}
                  </button>
                ))}
              </div>
              <button
                type="submit"
                disabled={loading || !query.trim()}
                className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-cyan-500 to-blue-600 px-5 py-2.5 text-sm font-semibold text-white shadow-lg transition hover:from-cyan-400 hover:to-blue-500 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}
                <span>{loading ? stageLabel || '流式生成中...' : '生成海克斯建议'}</span>
              </button>
            </div>
          </form>

          {error && (
            <div className="mt-4 rounded-xl border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-300">
              {error}
            </div>
          )}
        </div>

        {/* Answer card (live streaming + completed) */}
        {showAnswerCard && (
          <div className="space-y-4 rounded-2xl border border-slate-800 bg-slate-900/75 p-6">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
              <div className="flex items-center gap-2 text-sm font-semibold text-slate-100">
                <span>海克斯选择建议</span>
                <span className="rounded bg-slate-800 px-2 py-0.5 text-[11px] font-normal text-slate-300">
                  {answerMode === 'fast' ? '极速实战' : '详细解析'}
                </span>
              </div>
              <div className="flex items-center gap-2">
                {displayedRoute && (
                  <span
                    className={`rounded-full border px-2.5 py-0.5 text-xs font-medium ${
                      routeBadge(displayedRoute).cls
                    }`}
                  >
                    {routeBadge(displayedRoute).label}
                  </span>
                )}
                {result ? (
                  <span className="text-xs text-slate-400">{result.total_latency_ms} ms</span>
                ) : (
                  <span className="inline-flex items-center gap-1 text-xs text-cyan-300">
                    <Loader2 className="h-3 w-3 animate-spin" />
                    流式输出中
                  </span>
                )}
              </div>
            </div>

            {displayedAnswer ? (
              <MarkdownContent content={displayedAnswer} />
            ) : (
              <div className="flex items-center gap-2 text-xs text-slate-400">
                <Loader2 className="h-3.5 w-3.5 animate-spin text-cyan-400" />
                <span>{stageLabel || '大模型首字生成中...'}</span>
              </div>
            )}

            {displayedCitations.length > 0 && (
              <div className="space-y-2 border-t border-slate-800 pt-4">
                <div className="flex items-center gap-1.5 text-xs font-semibold text-amber-300">
                  <BookOpen className="h-3.5 w-3.5" />
                  <span>参考父块证据来源 ({displayedCitations.length})</span>
                </div>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  {displayedCitations.map((c) => (
                    <div
                      key={c.index}
                      className="rounded-xl border border-slate-800 bg-slate-950/70 p-3 text-xs"
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-semibold text-cyan-300">
                          [{c.index}] 《{c.doc_title}》
                        </span>
                        <span className="font-mono text-amber-300">{c.rerank_score.toFixed(3)}</span>
                      </div>
                      <div className="mt-0.5 text-[11px] text-slate-400">{c.section_path}</div>
                      <p className="mt-1.5 line-clamp-3 text-[11px] leading-relaxed text-slate-300">
                        {c.snippet}
                      </p>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </div>

      {/* Right: Live LangGraph Trace */}
      <div className="lg:col-span-5">
        {result ? (
          <TracePanel
            trace={result.trace}
            routeDecision={result.route_decision}
            totalLatencyMs={result.total_latency_ms}
            traceId={result.trace_id}
          />
        ) : (
          <div className="flex h-full min-h-[320px] flex-col items-center justify-center rounded-2xl border border-dashed border-slate-800 bg-slate-900/30 p-8 text-center">
            <Sparkles className="h-8 w-8 text-slate-600" />
            <div className="mt-3 text-sm font-medium text-slate-300">
              {loading ? stageLabel || '正在执行检索与重排...' : '全链路 Trace 实时观测面板'}
            </div>
            <p className="mt-1 max-w-xs text-xs leading-relaxed text-slate-500">
              发送任意海克斯大乱斗提问后，这里将实时展示 Query 改写、Qdrant 子块混合召回、PG 父块关联去重及本地 Rerank 前后排名对比。
            </p>
          </div>
        )}
      </div>
    </div>
  )
}
