import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Camera,
  Check,
  Loader2,
  Plus,
  RotateCcw,
  Search,
  Shield,
  Sparkles,
  Swords,
  X,
  Zap,
} from 'lucide-react'
import { api, type AugmentItem, type ChampionItem } from '../api/client'

export interface MatchSessionState {
  hero: string
  candidates: [string, string, string]
  ownedAugments: string[]
  enemyTags: string[]
}

export const ENEMY_PROFILE_TAGS = [
  '敌方多坦克/心之钢',
  '敌方多回复/吸血',
  '敌方高爆发刺客',
  '敌方长手Poke',
  '敌方多硬控',
] as const

const RARITY_FILTERS = [
  { key: 'all', label: '全部', dot: 'bg-cyan-400' },
  { key: 'prismatic', label: '棱彩', dot: 'bg-fuchsia-400' },
  { key: 'gold', label: '黄金', dot: 'bg-amber-400' },
  { key: 'silver', label: '白银', dot: 'bg-slate-300' },
] as const

// Module-level dictionary cache so switching tabs never refetches
let cachedChampions: ChampionItem[] | null = null
let cachedAugments: AugmentItem[] | null = null

function rarityBorder(rarity?: string): string {
  switch (rarity) {
    case 'prismatic':
      return 'border-fuchsia-400/60 bg-fuchsia-500/10 text-fuchsia-100'
    case 'gold':
      return 'border-amber-400/60 bg-amber-500/10 text-amber-100'
    case 'silver':
      return 'border-slate-400/50 bg-slate-700/35 text-slate-100'
    default:
      return 'border-slate-700/80 bg-slate-950/70 text-slate-300'
  }
}

function rarityDot(rarity?: string): string {
  switch (rarity) {
    case 'prismatic':
      return 'bg-fuchsia-400'
    case 'gold':
      return 'bg-amber-400'
    default:
      return 'bg-slate-300'
  }
}

function matchChampion(c: ChampionItem, q: string): number {
  const s = q.trim().toLowerCase()
  if (!s) return 10
  const name = c.name_zh.toLowerCase()
  const title = c.title_zh.toLowerCase()
  const id = c.id.toLowerCase()
  const init = (c.pinyin_initials || '').toLowerCase()
  const full = (c.pinyin_full || '').toLowerCase()
  const aliases = (c.aliases || []).map((a) => a.toLowerCase())
  if (name === s || init === s || id === s || aliases.includes(s)) return 0
  if (init.startsWith(s) || name.startsWith(s) || full.startsWith(s) || id.startsWith(s)) return 1
  if (
    name.includes(s) ||
    title.includes(s) ||
    init.includes(s) ||
    full.includes(s) ||
    aliases.some((a) => a.includes(s))
  ) {
    return 2
  }
  return 99
}

function matchAugment(a: AugmentItem, q: string): number {
  const s = q.trim().toLowerCase()
  if (!s) return 10
  const name = a.name_zh.toLowerCase()
  const init = (a.pinyin_initials || '').toLowerCase()
  const full = (a.pinyin_full || '').toLowerCase()
  const aliases = (a.aliases || []).map((x) => x.toLowerCase())
  if (name === s || init === s || aliases.includes(s)) return 0
  if (init.startsWith(s) || name.startsWith(s) || full.startsWith(s)) return 1
  if (
    name.includes(s) ||
    init.includes(s) ||
    full.includes(s) ||
    a.name_en.toLowerCase().includes(s) ||
    aliases.some((x) => x.includes(s))
  ) {
    return 2
  }
  return 99
}

interface QuickPickPanelProps {
  session: MatchSessionState
  onChangeSession: (next: MatchSessionState) => void
  onResetMatch: () => void
  onSubmitStructured: () => void
  loading: boolean
}

export function QuickPickPanel({
  session,
  onChangeSession,
  onResetMatch,
  onSubmitStructured,
  loading,
}: QuickPickPanelProps) {
  const [champions, setChampions] = useState<ChampionItem[]>(cachedChampions ?? [])
  const [augments, setAugments] = useState<AugmentItem[]>(cachedAugments ?? [])
  const [dictLoading, setDictLoading] = useState(!cachedChampions || !cachedAugments)

  const [heroQuery, setHeroQuery] = useState('')
  const [heroDropdownOpen, setHeroDropdownOpen] = useState(false)

  // activeTarget: 0 | 1 | 2 for candidate slots, or 'owned' for adding owned augment
  const [activeTarget, setActiveTarget] = useState<0 | 1 | 2 | 'owned'>(0)
  const [rarityFilter, setRarityFilter] = useState<'all' | 'prismatic' | 'gold' | 'silver'>('all')
  const [augQuery, setAugQuery] = useState('')

  const [ocrLoading, setOcrLoading] = useState(false)
  const [ocrMessage, setOcrMessage] = useState<{ type: 'ok' | 'err'; text: string } | null>(null)
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const augInputRef = useRef<HTMLInputElement | null>(null)

  useEffect(() => {
    if (cachedChampions && cachedAugments) return
    let cancelled = false
    setDictLoading(true)
    Promise.all([api.listChampions({ limit: 300 }), api.listAugments({ limit: 500 })])
      .then(([cRes, aRes]) => {
        if (cancelled) return
        cachedChampions = cRes.champions
        cachedAugments = aRes.augments
        setChampions(cRes.champions)
        setAugments(aRes.augments)
      })
      .catch(() => {
        // Keep empty gracefully; user can still use free-text mode
      })
      .finally(() => {
        if (!cancelled) setDictLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  const augmentByName = useMemo(() => {
    const map = new Map<string, AugmentItem>()
    for (const a of augments) {
      map.set(a.name_zh, a)
    }
    return map
  }, [augments])

  const selectedChampion = useMemo(() => {
    if (!session.hero) return null
    return champions.find((c) => c.name_zh === session.hero || c.id === session.hero) ?? null
  }, [champions, session.hero])

  const filteredChampions = useMemo(() => {
    const q = heroQuery.trim()
    const scored = champions
      .map((c) => ({ c, score: matchChampion(c, q) }))
      .filter((x) => x.score < 99)
      .sort((a, b) => a.score - b.score || (b.c.aram_win_rate ?? 0) - (a.c.aram_win_rate ?? 0))
    return scored.slice(0, 8).map((x) => x.c)
  }, [champions, heroQuery])

  const filteredAugments = useMemo(() => {
    const q = augQuery.trim()
    const pool =
      rarityFilter === 'all' ? augments : augments.filter((a) => a.rarity === rarityFilter)
    const scored = pool
      .map((a) => ({ a, score: matchAugment(a, q) }))
      .filter((x) => x.score < 99)
      .sort((x, y) => x.score - y.score || x.a.name_zh.localeCompare(y.a.name_zh, 'zh-CN'))
    return scored.slice(0, q ? 30 : 80).map((x) => x.a)
  }, [augments, augQuery, rarityFilter])

  const pickAugment = useCallback(
    (nameZh: string) => {
      if (activeTarget === 'owned') {
        if (!session.ownedAugments.includes(nameZh) && session.ownedAugments.length < 4) {
          onChangeSession({
            ...session,
            ownedAugments: [...session.ownedAugments, nameZh],
          })
        }
        setAugQuery('')
        return
      }
      const next: [string, string, string] = [...session.candidates] as [string, string, string]
      // Avoid duplicates across the 3 candidate slots
      const dupIdx = next.findIndex((x, i) => x === nameZh && i !== activeTarget)
      if (dupIdx >= 0) next[dupIdx] = ''
      next[activeTarget] = nameZh
      onChangeSession({ ...session, candidates: next })
      setAugQuery('')
      // Auto-advance to the next empty slot
      const nextEmpty = next.findIndex((x) => !x)
      if (nextEmpty >= 0) {
        setActiveTarget(nextEmpty as 0 | 1 | 2)
      }
    },
    [activeTarget, onChangeSession, session],
  )

  const handleOcrFile = useCallback(
    async (file: File | Blob) => {
      if (ocrLoading) return
      setOcrLoading(true)
      setOcrMessage(null)
      try {
        const res = await api.ocrAugments(file)
        if (res.candidates.length === 0) {
          setOcrMessage({
            type: 'err',
            text: `未在截图中匹配到海克斯名称（耗时 ${res.elapsed_ms} ms），请尽量截取清晰的 3 张强化卡片区域。`,
          })
          return
        }
        const nextCands: [string, string, string] = [
          res.candidates[0]?.name_zh ?? '',
          res.candidates[1]?.name_zh ?? '',
          res.candidates[2]?.name_zh ?? '',
        ]
        const nextHero = !session.hero && res.detected_hero ? res.detected_hero.name_zh : session.hero
        onChangeSession({
          ...session,
          hero: nextHero,
          candidates: nextCands,
        })
        setOcrMessage({
          type: 'ok',
          text: `OCR 识牌成功 (${res.elapsed_ms} ms)：${res.candidates
            .map((c) => `${c.name_zh}${c.confidence < 1 ? `(${Math.round(c.confidence * 100)}%)` : ''}`)
            .join(' / ')}`,
        })
      } catch (err) {
        setOcrMessage({
          type: 'err',
          text: err instanceof Error ? err.message : '截图识牌失败',
        })
      } finally {
        setOcrLoading(false)
      }
    },
    [ocrLoading, onChangeSession, session],
  )

  // Global Ctrl+V clipboard image listener (100% browser-standard, zero anti-cheat risk)
  useEffect(() => {
    const onPaste = (e: ClipboardEvent) => {
      const items = e.clipboardData?.items
      if (!items) return
      for (const item of Array.from(items)) {
        if (item.type.startsWith('image/')) {
          const blob = item.getAsFile()
          if (blob) {
            e.preventDefault()
            void handleOcrFile(blob)
          }
          break
        }
      }
    }
    window.addEventListener('paste', onPaste)
    return () => window.removeEventListener('paste', onPaste)
  }, [handleOcrFile])

  const toggleEnemyTag = (tag: string) => {
    const exists = session.enemyTags.includes(tag)
    onChangeSession({
      ...session,
      enemyTags: exists
        ? session.enemyTags.filter((t) => t !== tag)
        : [...session.enemyTags, tag],
    })
  }

  const filledCandidates = session.candidates.filter(Boolean)
  const canSubmit = !loading && Boolean(session.hero || filledCandidates.length > 0)

  return (
    <div className="space-y-4">
      {/* Row 1: Hero Picker + Ctrl+V OCR + Reset Match */}
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-[200px] flex-1">
          {session.hero ? (
            <div className="flex items-center justify-between rounded-xl border border-cyan-500/50 bg-cyan-500/10 px-3 py-2 text-xs">
              <div className="flex items-center gap-2">
                <Swords className="h-3.5 w-3.5 text-cyan-300" />
                <span className="font-semibold text-cyan-100">{session.hero}</span>
                {selectedChampion?.aram_tier && (
                  <span className="rounded bg-cyan-500/20 px-1.5 py-0.5 font-mono text-[10px] text-cyan-200">
                    {selectedChampion.aram_tier}
                  </span>
                )}
                {typeof selectedChampion?.aram_win_rate === 'number' && (
                  <span className="font-mono text-[11px] text-slate-300">
                    {selectedChampion.aram_win_rate.toFixed(1)}%
                  </span>
                )}
              </div>
              <button
                type="button"
                onClick={() => {
                  onChangeSession({ ...session, hero: '' })
                  setHeroQuery('')
                }}
                className="rounded p-0.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
                title="更换英雄"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          ) : (
            <div className="relative">
              <Search className="pointer-events-none absolute left-3 top-2.5 h-3.5 w-3.5 text-slate-500" />
              <input
                type="text"
                value={heroQuery}
                onFocus={() => setHeroDropdownOpen(true)}
                onBlur={() => setTimeout(() => setHeroDropdownOpen(false), 150)}
                onChange={(e) => {
                  setHeroQuery(e.target.value)
                  setHeroDropdownOpen(true)
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && filteredChampions.length > 0) {
                    e.preventDefault()
                    onChangeSession({ ...session, hero: filteredChampions[0].name_zh })
                    setHeroQuery('')
                    setHeroDropdownOpen(false)
                    augInputRef.current?.focus()
                  }
                }}
                placeholder="选英雄：拼音首字母(lks/gl)或中文名..."
                className="w-full rounded-xl border border-slate-700 bg-slate-950/90 py-2 pl-8 pr-3 text-xs text-slate-100 placeholder-slate-500 focus:border-cyan-400 focus:outline-none"
              />
              {heroDropdownOpen && filteredChampions.length > 0 && (
                <div className="absolute left-0 right-0 top-10 z-20 max-h-56 overflow-y-auto rounded-xl border border-slate-700 bg-slate-900 p-1 shadow-2xl">
                  {filteredChampions.map((c) => (
                    <button
                      key={c.id}
                      type="button"
                      onMouseDown={(e) => {
                        e.preventDefault()
                        onChangeSession({ ...session, hero: c.name_zh })
                        setHeroQuery('')
                        setHeroDropdownOpen(false)
                        augInputRef.current?.focus()
                      }}
                      className="flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-left text-xs text-slate-200 hover:bg-cyan-500/15"
                    >
                      <span>
                        <span className="font-medium text-slate-100">{c.name_zh}</span>
                        <span className="ml-1.5 text-[11px] text-slate-400">{c.title_zh}</span>
                      </span>
                      <span className="font-mono text-[10px] text-cyan-300">
                        {c.aram_tier ?? ''}
                        {typeof c.aram_win_rate === 'number' ? ` ${c.aram_win_rate.toFixed(1)}%` : ''}
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>

        {/* Ctrl+V / File OCR button */}
        <input
          ref={fileInputRef}
          type="file"
          accept="image/png,image/jpeg,image/webp"
          className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0]
            if (f) void handleOcrFile(f)
            e.target.value = ''
          }}
        />
        <button
          type="button"
          disabled={ocrLoading}
          onClick={() => fileInputRef.current?.click()}
          title="用 Win+Shift+S 截取 3 张海克斯后，在本页直接按 Ctrl+V 即可自动识别填槽"
          className="inline-flex items-center gap-1.5 rounded-xl border border-fuchsia-500/40 bg-fuchsia-500/10 px-3 py-2 text-xs font-medium text-fuchsia-200 transition hover:bg-fuchsia-500/20 disabled:opacity-50"
        >
          {ocrLoading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Camera className="h-3.5 w-3.5" />}
          <span>{ocrLoading ? '识牌中...' : '截图识牌 (Ctrl+V)'}</span>
        </button>

        <button
          type="button"
          onClick={onResetMatch}
          title="清空本局英雄、已选海克斯与阵容标签，开始新的一局"
          className="inline-flex items-center gap-1 rounded-xl border border-slate-700 bg-slate-800/70 px-2.5 py-2 text-xs text-slate-300 transition hover:border-slate-500 hover:text-white"
        >
          <RotateCcw className="h-3.5 w-3.5" />
          <span>新开一局</span>
        </button>
      </div>

      {ocrMessage && (
        <div
          className={`flex items-center justify-between rounded-xl border px-3 py-2 text-xs ${
            ocrMessage.type === 'ok'
              ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-200'
              : 'border-rose-500/40 bg-rose-500/10 text-rose-200'
          }`}
        >
          <span>{ocrMessage.text}</span>
          <button
            type="button"
            onClick={() => setOcrMessage(null)}
            className="ml-2 rounded p-0.5 opacity-70 hover:opacity-100"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* Row 2: 3 Candidate Augment Slots */}
      <div>
        <div className="mb-1.5 flex items-center justify-between text-[11px] text-slate-400">
          <span>当前三选一候选卡槽（点选槽位后下方拼音/色块速选，或直接 Ctrl+V 粘贴截图）</span>
          {filledCandidates.length > 0 && (
            <button
              type="button"
              onClick={() => {
                onChangeSession({ ...session, candidates: ['', '', ''] })
                setActiveTarget(0)
              }}
              className="text-slate-400 hover:text-cyan-300"
            >
              清空卡槽
            </button>
          )}
        </div>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
          {([0, 1, 2] as const).map((idx) => {
            const name = session.candidates[idx]
            const aug = name ? augmentByName.get(name) : undefined
            const isActive = activeTarget === idx
            return (
              <div
                key={idx}
                onClick={() => {
                  setActiveTarget(idx)
                  augInputRef.current?.focus()
                }}
                className={`cursor-pointer rounded-xl border p-2.5 transition ${
                  name ? rarityBorder(aug?.rarity) : 'border-dashed border-slate-700 bg-slate-950/60 text-slate-500'
                } ${isActive ? 'ring-2 ring-cyan-400/70' : 'hover:border-slate-500'}`}
              >
                <div className="flex items-center justify-between gap-1">
                  <span className="text-[10px] font-medium opacity-75">候选 {idx + 1}</span>
                  {name && (
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation()
                        const next: [string, string, string] = [...session.candidates] as [
                          string,
                          string,
                          string,
                        ]
                        next[idx] = ''
                        onChangeSession({ ...session, candidates: next })
                        setActiveTarget(idx)
                      }}
                      className="rounded p-0.5 opacity-70 hover:bg-slate-800 hover:opacity-100"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  )}
                </div>
                <div className="mt-1 truncate text-xs font-semibold">
                  {name || (isActive ? '等待选择...' : '点击填入海克斯')}
                </div>
              </div>
            )
          })}
        </div>
      </div>

      {/* Row 3: Instant Pinyin & Rarity Augment Grid */}
      <div className="space-y-2 rounded-xl border border-slate-800 bg-slate-950/60 p-3">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-[180px] flex-1">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-500" />
            <input
              ref={augInputRef}
              type="text"
              value={augQuery}
              onChange={(e) => setAugQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && filteredAugments.length > 0) {
                  e.preventDefault()
                  pickAugment(filteredAugments[0].name_zh)
                }
              }}
              placeholder={
                activeTarget === 'owned'
                  ? '添加到「本局已选」：输入拼音首字母(如 zghs)回车...'
                  : `填入「候选 ${activeTarget + 1}」：输入拼音首字母(如 zghs / ylk)回车...`
              }
              className="w-full rounded-lg border border-slate-700 bg-slate-900 py-1.5 pl-8 pr-3 text-xs text-slate-100 placeholder-slate-500 focus:border-cyan-400 focus:outline-none"
            />
          </div>
          <div className="inline-flex rounded-lg border border-slate-800 bg-slate-900 p-0.5 text-[11px]">
            {RARITY_FILTERS.map((rf) => (
              <button
                key={rf.key}
                type="button"
                onClick={() => setRarityFilter(rf.key)}
                className={`inline-flex items-center gap-1 rounded-md px-2 py-1 transition ${
                  rarityFilter === rf.key
                    ? 'bg-slate-800 font-semibold text-white'
                    : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                <span className={`h-1.5 w-1.5 rounded-full ${rf.dot}`} />
                {rf.label}
              </button>
            ))}
          </div>
        </div>

        {dictLoading ? (
          <div className="flex items-center gap-2 py-3 text-xs text-slate-400">
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
            <span>正在加载三引擎海克斯词典...</span>
          </div>
        ) : (
          <div className="flex max-h-32 flex-wrap gap-1.5 overflow-y-auto pt-0.5">
            {filteredAugments.map((a) => {
              const inCands = session.candidates.includes(a.name_zh)
              const inOwned = session.ownedAugments.includes(a.name_zh)
              return (
                <button
                  key={a.id}
                  type="button"
                  onClick={() => pickAugment(a.name_zh)}
                  title={`${a.name_zh} (${a.pinyin_initials}) — ${a.description_zh}`}
                  className={`inline-flex items-center gap-1.5 rounded-lg border px-2 py-1 text-[11px] transition ${
                    inCands || inOwned
                      ? 'border-cyan-400/60 bg-cyan-500/20 text-cyan-100'
                      : 'border-slate-800 bg-slate-900/90 text-slate-200 hover:border-cyan-500/50 hover:text-white'
                  }`}
                >
                  <span className={`h-1.5 w-1.5 rounded-full ${rarityDot(a.rarity)}`} />
                  <span>{a.name_zh}</span>
                  {(inCands || inOwned) && <Check className="h-3 w-3 text-cyan-300" />}
                </button>
              )
            })}
            {filteredAugments.length === 0 && (
              <span className="py-2 text-xs text-slate-500">没有匹配的海克斯，请尝试更换拼音或稀有度筛选。</span>
            )}
          </div>
        )}
      </div>

      {/* Row 4: Match Session Bar (Owned Augments + Enemy Profile Tags) */}
      <div className="space-y-2.5 rounded-xl border border-slate-800/90 bg-slate-950/50 p-3 text-xs">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="inline-flex items-center gap-1 text-[11px] font-medium text-amber-300">
            <Sparkles className="h-3 w-3" />
            本局已选 ({session.ownedAugments.length})：
          </span>
          {session.ownedAugments.map((name) => (
            <span
              key={name}
              className="inline-flex items-center gap-1 rounded-full border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-[11px] text-amber-100"
            >
              {name}
              <button
                type="button"
                onClick={() =>
                  onChangeSession({
                    ...session,
                    ownedAugments: session.ownedAugments.filter((x) => x !== name),
                  })
                }
                className="opacity-75 hover:opacity-100"
              >
                <X className="h-3 w-3" />
              </button>
            </span>
          ))}
          <button
            type="button"
            onClick={() => {
              setActiveTarget('owned')
              augInputRef.current?.focus()
            }}
            className={`inline-flex items-center gap-0.5 rounded-full border px-2 py-0.5 text-[11px] transition ${
              activeTarget === 'owned'
                ? 'border-amber-400 bg-amber-500/20 text-amber-100'
                : 'border-slate-700 bg-slate-900 text-slate-400 hover:text-slate-200'
            }`}
          >
            <Plus className="h-3 w-3" />
            添加已选
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <span className="inline-flex items-center gap-1 text-[11px] font-medium text-slate-400">
            <Shield className="h-3 w-3" />
            敌方特征：
          </span>
          {ENEMY_PROFILE_TAGS.map((tag) => {
            const active = session.enemyTags.includes(tag)
            return (
              <button
                key={tag}
                type="button"
                onClick={() => toggleEnemyTag(tag)}
                className={`rounded-full border px-2 py-0.5 text-[11px] transition ${
                  active
                    ? 'border-rose-400/60 bg-rose-500/20 text-rose-100'
                    : 'border-slate-800 bg-slate-900/80 text-slate-400 hover:border-slate-600 hover:text-slate-200'
                }`}
              >
                {tag}
              </button>
            )
          })}
        </div>
      </div>

      {/* Row 5: Submit Structured Quick-Pick */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-[11px] text-slate-400">
          提示：结构化选牌直走 <span className="text-cyan-300">50ms 瞬出卡 + 零改写快路径 + 组合缓存</span>
        </span>
        <button
          type="button"
          disabled={!canSubmit}
          onClick={onSubmitStructured}
          className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-cyan-500 to-blue-600 px-5 py-2.5 text-sm font-semibold text-white shadow-lg transition hover:from-cyan-400 hover:to-blue-500 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Zap className="h-4 w-4" />}
          <span>{loading ? '流式决策中...' : '立即三选一对比'}</span>
        </button>
      </div>
    </div>
  )
}
