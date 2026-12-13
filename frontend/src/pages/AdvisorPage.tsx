import { useState } from 'react'
import { BookOpen, Loader2, Send, Sparkles } from 'lucide-react'
import { api, type AskResponse } from '../api/client'
import { TracePanel, routeBadge } from '../components/TracePanel'

const SAMPLE_QUESTIONS = [
  '光辉（拉克丝）同时刷出珠光护手、尤里卡、你摸不到应该选哪个？怎么出装？',
  '盖伦拿了一板一眼和逃跑计划还能出纯肉心之钢吗？推荐什么装备？',
  '瑞兹刷到由心及物有什么联动机制？',
  '海克斯大乱斗为什么说不能盲目裸心之钢？',
]

export function AdvisorPage() {
  const [query, setQuery] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [result, setResult] = useState<AskResponse | null>(null)

  const handleAsk = async (q?: string) => {
    const target = (q ?? query).trim()
    if (!target || loading) return
    if (q) setQuery(q)
    setLoading(true)
    setError(null)
    try {
      const resp = await api.askAdvisor(target)
      setResult(resp)
    } catch (err) {
      setError(err instanceof Error ? err.message : '问答请求失败')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
      {/* Left: Advisor Q&A */}
      <div className="space-y-5 lg:col-span-7">
        <div className="hextech-glow rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
          <div className="flex items-center gap-2 text-sm font-semibold text-amber-300">
            <Sparkles className="h-4 w-4" />
            <span>海克斯强化选择与出装咨询</span>
          </div>
          <p className="mt-1 text-xs text-slate-400">
            输入你的英雄、当前三选一海克斯或敌方阵容情况，系统将通过 LangGraph 执行混合检索、PG 父块召回与本地 Rerank 重排后生成建议。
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
                    onClick={() => handleAsk(sq)}
                    className="rounded-full border border-slate-700/80 bg-slate-800/70 px-2.5 py-1 text-[11px] text-slate-300 transition hover:border-cyan-500/50 hover:text-cyan-200"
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
                <span>{loading ? '检索重排中...' : '生成海克斯建议'}</span>
              </button>
            </div>
          </form>

          {error && (
            <div className="mt-4 rounded-xl border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-300">
              {error}
            </div>
          )}
        </div>

        {/* Answer card */}
        {result && (
          <div className="space-y-4 rounded-2xl border border-slate-800 bg-slate-900/75 p-6">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
              <div className="text-sm font-semibold text-slate-100">海克斯选择建议</div>
              <div className="flex items-center gap-2">
                <span
                  className={`rounded-full border px-2.5 py-0.5 text-xs font-medium ${
                    routeBadge(result.route_decision).cls
                  }`}
                >
                  {routeBadge(result.route_decision).label}
                </span>
                <span className="text-xs text-slate-400">{result.total_latency_ms} ms</span>
              </div>
            </div>

            <div className="whitespace-pre-wrap text-sm leading-7 text-slate-200">
              {result.final_answer}
            </div>

            {result.citations.length > 0 && (
              <div className="space-y-2 border-t border-slate-800 pt-4">
                <div className="flex items-center gap-1.5 text-xs font-semibold text-amber-300">
                  <BookOpen className="h-3.5 w-3.5" />
                  <span>参考父块证据来源 ({result.citations.length})</span>
                </div>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  {result.citations.map((c) => (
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
            <div className="mt-3 text-sm font-medium text-slate-300">全链路 Trace 实时观测面板</div>
            <p className="mt-1 max-w-xs text-xs leading-relaxed text-slate-500">
              发送任意海克斯大乱斗提问后，这里将实时展示 Query 改写、Qdrant 子块混合召回、PG 父块关联去重及本地 Rerank 前后排名对比。
            </p>
          </div>
        )}
      </div>
    </div>
  )
}
