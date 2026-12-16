import { useEffect, useRef, useState } from 'react'
import {
  Award,
  BookOpen,
  Check,
  FileText,
  Grid,
  Loader2,
  MessageSquare,
  Plus,
  RefreshCw,
  Send,
  Sparkles,
  Zap,
} from 'lucide-react'
import {
  api,
  type AnswerMode,
  type AskOptions,
  type AskResponse,
  type AugmentCardItem,
  type AugmentCardsPayload,
  type CitationItem,
  type LiveGameSnapshot,
} from '../api/client'
import { LiveSyncBar } from '../components/LiveSyncBar'
import { MarkdownContent } from '../components/MarkdownContent'
import { QuickPickPanel, type MatchSessionState } from '../components/QuickPickPanel'
import { TracePanel, routeBadge } from '../components/TracePanel'

const MATCH_SESSION_STORAGE_KEY = 'lolassistent_match_session_v1'

const EMPTY_SESSION: MatchSessionState = {
  hero: '',
  candidates: ['', '', ''],
  ownedAugments: [],
  enemyTags: [],
}

function loadStoredSession(): MatchSessionState {
  try {
    const raw = window.localStorage.getItem(MATCH_SESSION_STORAGE_KEY)
    if (!raw) return EMPTY_SESSION
    const parsed = JSON.parse(raw) as Partial<MatchSessionState>
    const cands = Array.isArray(parsed.candidates) ? parsed.candidates : []
    return {
      hero: typeof parsed.hero === 'string' ? parsed.hero : '',
      candidates: [
        typeof cands[0] === 'string' ? cands[0] : '',
        typeof cands[1] === 'string' ? cands[1] : '',
        typeof cands[2] === 'string' ? cands[2] : '',
      ],
      ownedAugments: Array.isArray(parsed.ownedAugments)
        ? parsed.ownedAugments.filter((x): x is string => typeof x === 'string')
        : [],
      enemyTags: Array.isArray(parsed.enemyTags)
        ? parsed.enemyTags.filter((x): x is string => typeof x === 'string')
        : [],
    }
  } catch {
    return EMPTY_SESSION
  }
}

const SAMPLE_QUESTIONS = [
  '光辉（拉克丝）同时刷出珠光护手、尤里卡、你摸不到应该选哪个？怎么出装？',
  '盖伦拿了一板一眼和逃跑计划还能出纯肉心之钢吗？推荐什么装备？',
  '瑞兹刷到由心及物有什么联动机制？',
  '海克斯大乱斗为什么说不能盲目裸心之钢？',
]

function rarityStyle(rarity: string): { label: string; cls: string } {
  switch (rarity) {
    case 'prismatic':
      return {
        label: '棱彩',
        cls: 'border-fuchsia-400/50 bg-fuchsia-500/15 text-fuchsia-200',
      }
    case 'gold':
      return {
        label: '黄金',
        cls: 'border-amber-400/50 bg-amber-500/15 text-amber-200',
      }
    default:
      return {
        label: '白银',
        cls: 'border-slate-500/50 bg-slate-700/40 text-slate-200',
      }
  }
}

function tierStyle(tier?: string | null): string {
  switch (tier) {
    case 'S+':
      return 'border-amber-400/60 bg-amber-500/20 text-amber-200'
    case 'S':
      return 'border-emerald-400/50 bg-emerald-500/15 text-emerald-200'
    case 'A':
      return 'border-cyan-400/50 bg-cyan-500/15 text-cyan-200'
    case 'B':
      return 'border-slate-500/50 bg-slate-700/40 text-slate-300'
    case 'C':
      return 'border-rose-500/60 bg-rose-500/20 text-rose-200'
    default:
      return 'border-slate-700 bg-slate-800/60 text-slate-400'
  }
}

function AugmentQuickCard({
  card,
  isOwned,
  onMarkOwned,
}: {
  card: AugmentCardItem
  isOwned: boolean
  onMarkOwned: (nameZh: string) => void
}) {
  const rarity = rarityStyle(card.rarity)
  const isTrap = card.tier === 'C'
  return (
    <div
      className={`flex flex-col justify-between rounded-xl border p-3.5 transition ${
        card.recommended
          ? 'border-amber-400/60 bg-amber-500/5 ring-1 ring-amber-400/30'
          : isTrap
            ? 'border-rose-500/40 bg-rose-500/5'
            : 'border-slate-800 bg-slate-950/70'
      }`}
    >
      <div>
        <div className="flex flex-wrap items-center justify-between gap-1.5">
          <div className="flex items-center gap-1.5">
            <span className="text-sm font-semibold text-slate-100">{card.name_zh}</span>
            {card.recommended && (
              <span className="inline-flex items-center gap-0.5 rounded-full bg-amber-400/20 px-1.5 py-0.5 text-[10px] font-semibold text-amber-200">
                <Award className="h-3 w-3" />
                首选
              </span>
            )}
            {isTrap && (
              <span className="rounded-full bg-rose-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-rose-200">
                避坑
              </span>
            )}
          </div>
          <span className={`rounded border px-1.5 py-0.5 text-[10px] font-medium ${rarity.cls}`}>
            {rarity.label}
          </span>
        </div>

        <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[11px]">
          {card.tier ? (
            <span className={`rounded border px-1.5 py-0.5 font-mono font-semibold ${tierStyle(card.tier)}`}>
              {card.tier} 级
            </span>
          ) : (
            <span className="rounded border border-slate-800 bg-slate-900 px-1.5 py-0.5 text-slate-500">
              暂无梯队
            </span>
          )}
          {typeof card.win_rate === 'number' && (
            <span className="font-mono text-cyan-300">{card.win_rate.toFixed(1)}% 胜率</span>
          )}
          {card.tier_scope && (
            <span className="text-[10px] text-slate-400">
              {card.tier_scope === 'hero' ? '英雄专属' : '通用梯队'}
            </span>
          )}
        </div>

        {card.synergy_note && (
          <p className="mt-2 rounded-lg bg-slate-900/90 px-2.5 py-1.5 text-[11px] leading-relaxed text-amber-200/90">
            {card.synergy_note}
          </p>
        )}

        {card.description_zh && (
          <p className="mt-2 line-clamp-3 text-[11px] leading-relaxed text-slate-300">
            {card.description_zh}
          </p>
        )}
      </div>

      <button
        type="button"
        disabled={isOwned}
        onClick={() => onMarkOwned(card.name_zh)}
        className={`mt-3 inline-flex w-full items-center justify-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium transition ${
          isOwned
            ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-200'
            : 'border-slate-700/80 bg-slate-900/80 text-slate-300 hover:border-amber-400/60 hover:text-amber-200'
        }`}
      >
        {isOwned ? <Check className="h-3 w-3" /> : <Plus className="h-3 w-3" />}
        <span>{isOwned ? '已记录为本局已选' : '选了这张 · 记入本局'}</span>
      </button>
    </div>
  )
}

export function AdvisorPage() {
  const [inputTab, setInputTab] = useState<'quick' | 'free'>('quick')
  const [session, setSession] = useState<MatchSessionState>(() => loadStoredSession())
  const [query, setQuery] = useState('')
  const [answerMode, setAnswerMode] = useState<AnswerMode>('fast')
  const [loading, setLoading] = useState(false)
  const [stageLabel, setStageLabel] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [streamAnswer, setStreamAnswer] = useState('')
  const [streamCitations, setStreamCitations] = useState<CitationItem[]>([])
  const [streamRoute, setStreamRoute] = useState('')
  const [augmentCards, setAugmentCards] = useState<AugmentCardsPayload | null>(null)
  const [result, setResult] = useState<AskResponse | null>(null)
  const abortRef = useRef<AbortController | null>(null)
  const lastRequestRef = useRef<{ query: string; options?: AskOptions } | null>(null)

  useEffect(() => {
    try {
      window.localStorage.setItem(MATCH_SESSION_STORAGE_KEY, JSON.stringify(session))
    } catch {
      // ignore storage quota errors
    }
  }, [session])

  const handleAsk = async (q?: string, opts?: AskOptions) => {
    const target = (q ?? query).trim()
    const hasStructured = Boolean(opts?.hero || (opts?.candidates && opts.candidates.length > 0))
    if ((!target && !hasStructured) || loading) return
    if (q) setQuery(q)

    lastRequestRef.current = { query: target, options: opts }
    abortRef.current?.abort()
    const controller = new AbortController()
    abortRef.current = controller

    setLoading(true)
    setError(null)
    setResult(null)
    setStreamAnswer('')
    setStreamCitations([])
    setStreamRoute('')
    setAugmentCards(null)
    setStageLabel(opts?.forceRefresh ? '强制重算，跳过本地缓存...' : '连接流式通道...')

    try {
      await api.askAdvisorStream(target, answerMode, {
        signal: controller.signal,
        options: opts,
        onStage: (data) => setStageLabel(data.label),
        onAugmentCards: (data) => {
          if (data.cards && data.cards.length > 0) {
            setAugmentCards(data)
          }
        },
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
          if (resp.augment_cards && resp.augment_cards.cards.length > 0) {
            setAugmentCards(resp.augment_cards)
          }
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

  const handleStructuredAsk = () => {
    const cands = session.candidates.filter(Boolean)
    const enemyProfile = session.enemyTags.join('、')
    void handleAsk('', {
      hero: session.hero || undefined,
      candidates: cands,
      ownedAugments: session.ownedAugments,
      enemyProfile,
    })
  }

  const handleMarkOwned = (nameZh: string) => {
    if (session.ownedAugments.includes(nameZh)) return
    setSession((prev) => ({
      ...prev,
      ownedAugments: [...prev.ownedAugments, nameZh],
      candidates: ['', '', ''],
    }))
  }

  const handleResetMatch = () => {
    setSession(EMPTY_SESSION)
    setAugmentCards(null)
    setResult(null)
    setStreamAnswer('')
    setStreamCitations([])
    setStreamRoute('')
    setError(null)
  }

  const handleApplyLiveGame = (snapshot: LiveGameSnapshot) => {
    if (!snapshot.in_game) return
    setSession((prev) => ({
      ...prev,
      hero: snapshot.active_hero?.champion_name || prev.hero,
      enemyTags:
        snapshot.enemy_tags && snapshot.enemy_tags.length > 0
          ? snapshot.enemy_tags
          : prev.enemyTags,
    }))
  }

  const displayedAnswer = result ? result.final_answer : streamAnswer
  const displayedCitations = result ? result.citations : streamCitations
  const displayedRoute = result ? result.route_decision : streamRoute
  const showAnswerCard = Boolean(result || streamAnswer || (loading && streamCitations.length > 0))

  return (
    <div className="space-y-4">
      <LiveSyncBar
        session={session}
        onApplyLiveGame={handleApplyLiveGame}
        augmentCards={augmentCards}
        displayedAnswer={displayedAnswer}
        loading={loading}
        stageLabel={stageLabel}
      />

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
      {/* Left: Advisor Q&A */}
      <div className="space-y-5 lg:col-span-7">
        <div className="hextech-glow rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2 text-sm font-semibold text-amber-300">
              <Sparkles className="h-4 w-4" />
              <span>海克斯强化选择与出装咨询</span>
            </div>

            {/* Input Mode Tabs + Fast / Detailed Dual-Mode Switch */}
            <div className="flex flex-wrap items-center gap-2">
              <div className="inline-flex rounded-xl border border-slate-700/80 bg-slate-950/80 p-0.5 text-xs">
                <button
                  type="button"
                  onClick={() => setInputTab('quick')}
                  className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 font-medium transition ${
                    inputTab === 'quick'
                      ? 'bg-fuchsia-500/20 text-fuchsia-200 ring-1 ring-fuchsia-500/40'
                      : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  <Grid className="h-3.5 w-3.5" />
                  <span>极速选牌器</span>
                </button>
                <button
                  type="button"
                  onClick={() => setInputTab('free')}
                  className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 font-medium transition ${
                    inputTab === 'free'
                      ? 'bg-slate-700/70 text-white ring-1 ring-slate-500/40'
                      : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  <MessageSquare className="h-3.5 w-3.5" />
                  <span>自由提问</span>
                </button>
              </div>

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
          </div>
          <p className="mt-1.5 text-xs text-slate-400">
            {inputTab === 'quick'
              ? '3 秒零打字选牌：拼音首字母/颜色点选，或截屏后直接 Ctrl+V 自动 OCR 填槽；本局已选自动记忆。'
              : answerMode === 'fast'
                ? '当前为「极速实战模式」：流式输出 + 精简结论（350~550 字），秒出三选一答案与出装思路。'
                : '当前为「详细解析模式」：流式输出完整四段论机制解析、多阵容对照表与出装避坑指南。'}
          </p>

          <div className="mt-4">
            {inputTab === 'quick' ? (
              <QuickPickPanel
                session={session}
                onChangeSession={setSession}
                onResetMatch={handleResetMatch}
                onSubmitStructured={handleStructuredAsk}
                loading={loading}
              />
            ) : (
              <form
                onSubmit={(e) => {
                  e.preventDefault()
                  void handleAsk()
                }}
                className="space-y-3"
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
                        onClick={() => void handleAsk(sq)}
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
            )}
          </div>

          {error && (
            <div className="mt-4 rounded-xl border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-300">
              {error}
            </div>
          )}
        </div>

        {/* 50ms Instant Augment Comparison Cards */}
        {augmentCards && augmentCards.cards.length > 0 && (
          <div className="space-y-3 rounded-2xl border border-cyan-500/30 bg-slate-900/80 p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2 text-xs font-semibold text-cyan-200">
                <Zap className="h-4 w-4 text-amber-300" />
                <span>瞬出符文官方数值与梯度对比</span>
                {augmentCards.hero && (
                  <span className="rounded-full border border-cyan-500/40 bg-cyan-500/10 px-2 py-0.5 text-[11px] font-medium text-cyan-200">
                    {augmentCards.hero.name_zh}
                    {augmentCards.hero.aram_tier ? ` · ${augmentCards.hero.aram_tier}` : ''}
                    {typeof augmentCards.hero.aram_win_rate === 'number'
                      ? ` (${augmentCards.hero.aram_win_rate.toFixed(1)}%)`
                      : ''}
                  </span>
                )}
              </div>
              {typeof augmentCards.elapsed_ms === 'number' && (
                <span className="rounded-full bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-emerald-300">
                  {augmentCards.elapsed_ms} ms 瞬出
                </span>
              )}
            </div>
            <div
              className={`grid grid-cols-1 gap-2.5 ${
                augmentCards.cards.length >= 3
                  ? 'sm:grid-cols-3'
                  : augmentCards.cards.length === 2
                    ? 'sm:grid-cols-2'
                    : ''
              }`}
            >
              {augmentCards.cards.map((card) => (
                <AugmentQuickCard
                  key={card.augment_id}
                  card={card}
                  isOwned={session.ownedAugments.includes(card.name_zh)}
                  onMarkOwned={handleMarkOwned}
                />
              ))}
            </div>
          </div>
        )}

        {/* Answer card (live streaming + completed) */}
        {showAnswerCard && (
          <div className="space-y-4 rounded-2xl border border-slate-800 bg-slate-900/75 p-6">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
              <div className="flex flex-wrap items-center gap-2 text-sm font-semibold text-slate-100">
                <span>海克斯选择建议</span>
                <span className="rounded bg-slate-800 px-2 py-0.5 text-[11px] font-normal text-slate-300">
                  {answerMode === 'fast' ? '极速实战' : '详细解析'}
                </span>
                {result?.cache_hit && (
                  <span
                    title={
                      typeof result.cache_original_latency_ms === 'number'
                        ? `命中本地缓存，原始耗时 ${result.cache_original_latency_ms} ms`
                        : '命中本地缓存'
                    }
                    className="inline-flex items-center gap-1 rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-[11px] font-medium text-emerald-200"
                  >
                    <Zap className="h-3 w-3 text-emerald-300" />
                    缓存秒回 ({result.cache_level === 'memory' ? '内存' : 'PG'})
                  </span>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2">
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
                  <>
                    <span className="text-xs text-slate-400">{result.total_latency_ms} ms</span>
                    <button
                      type="button"
                      disabled={loading}
                      onClick={() => {
                        const last = lastRequestRef.current
                        if (last) {
                          void handleAsk(last.query, { ...last.options, forceRefresh: true })
                        } else {
                          void handleAsk(result.user_query, { forceRefresh: true })
                        }
                      }}
                      title="跳过本地缓存，重新调用检索与大模型生成"
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800/80 px-2 py-1 text-[11px] font-medium text-slate-200 transition hover:border-cyan-500/50 hover:text-cyan-200 disabled:opacity-50"
                    >
                      <RefreshCw className="h-3 w-3" />
                      强制重算
                    </button>
                  </>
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
            ) : loading ? (
              <div className="flex items-center gap-2 text-xs text-slate-400">
                <Loader2 className="h-3.5 w-3.5 animate-spin text-cyan-400" />
                <span>{stageLabel || '大模型首字生成中...'}</span>
              </div>
            ) : (
              <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-200">
                本次云端大模型返回正文为空，请点击右上角「强制重算」重试，或在 .env 中检查快模型配置。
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
    </div>
  )
}
