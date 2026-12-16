import { useEffect, useState } from 'react'
import {
  BookMarked,
  CloudDownload,
  Edit3,
  Loader2,
  Plus,
  Search,
  Upload,
} from 'lucide-react'
import {
  api,
  type AugmentItem,
  type DictionarySummary,
  type HeroAugmentStatItem,
} from '../api/client'

interface DictionaryPanelProps {
  onNotice: (type: 'ok' | 'err', text: string) => void
  onDictionaryChange?: () => void
}

const RARITY_BADGE: Record<string, { label: string; cls: string }> = {
  prismatic: {
    label: '棱彩',
    cls: 'border-fuchsia-500/40 bg-fuchsia-500/15 text-fuchsia-200',
  },
  gold: {
    label: '黄金',
    cls: 'border-amber-500/40 bg-amber-500/15 text-amber-200',
  },
  silver: {
    label: '白银',
    cls: 'border-slate-500/40 bg-slate-500/15 text-slate-200',
  },
}

const SAMPLE_CSV = `champion,augment,tier,win_rate,pick_rate,synergy_note
拉克丝,珠光护手,S+,58.9,14.5,全直伤技能吃满技能暴击，脆皮局T0首选
瑞兹,由心及物,S+,59.6,18.2,法强转蓝再转血，万血法坦质变核心
希瓦娜,神射法师,C,44.8,2.9,陷阱警告：龙女Q无法触发神射法师`

export function DictionaryPanel({ onNotice, onDictionaryChange }: DictionaryPanelProps) {
  const [summary, setSummary] = useState<DictionarySummary | null>(null)
  const [syncing, setSyncing] = useState(false)

  // Augment search & override editor
  const [augQuery, setAugQuery] = useState('')
  const [augRarity, setAugRarity] = useState('')
  const [augments, setAugments] = useState<AugmentItem[]>([])
  const [editingAug, setEditingAug] = useState<{
    id: string
    name_zh: string
    name_en: string
    rarity: 'silver' | 'gold' | 'prismatic'
    description_zh: string
    aliasesText: string
    tagsText: string
    patch_version: string
  } | null>(null)
  const [savingAug, setSavingAug] = useState(false)

  // Stats search & CSV import
  const [statChamp, setStatChamp] = useState('')
  const [statTier, setStatTier] = useState('')
  const [stats, setStats] = useState<HeroAugmentStatItem[]>([])
  const [csvText, setCsvText] = useState('')
  const [csvPatch, setCsvPatch] = useState('')
  const [importing, setImporting] = useState(false)

  const loadSummary = async () => {
    try {
      const res = await api.getDictionarySummary()
      setSummary(res)
    } catch (err) {
      onNotice('err', err instanceof Error ? err.message : '加载三引擎词典统计失败')
    }
  }

  const loadAugments = async (q = augQuery, rarity = augRarity) => {
    try {
      const res = await api.listAugments({ q, rarity: rarity || undefined, limit: 80 })
      setAugments(res.augments)
    } catch (err) {
      onNotice('err', err instanceof Error ? err.message : '查询海克斯字典失败')
    }
  }

  const loadStats = async (champion = statChamp, tier = statTier) => {
    try {
      const res = await api.listHeroAugmentStats({
        champion,
        tier: tier || undefined,
        limit: 80,
      })
      setStats(res.stats)
    } catch (err) {
      onNotice('err', err instanceof Error ? err.message : '查询胜率梯度失败')
    }
  }

  useEffect(() => {
    loadSummary()
    loadAugments('', '')
    loadStats('', '')
  }, [])

  const handleSyncRemote = async () => {
    if (syncing) return
    setSyncing(true)
    try {
      const res = await api.syncDictionary(false)
      onNotice(
        'ok',
        `三引擎同步完成（版本 ${res.patch_version}）：英雄 ${res.counts.champions} / 装备 ${res.counts.items} / 海克斯 ${res.counts.augments} / 梯度 ${res.counts.stats} 条`,
      )
      await Promise.all([loadSummary(), loadAugments(), loadStats()])
      onDictionaryChange?.()
    } catch (err) {
      onNotice('err', err instanceof Error ? err.message : '在线同步失败')
    } finally {
      setSyncing(false)
    }
  }

  const handleSaveAugment = async () => {
    if (!editingAug || !editingAug.name_zh.trim() || savingAug) return
    setSavingAug(true)
    try {
      const saved = await api.upsertAugment({
        id: editingAug.id.trim() || undefined,
        name_zh: editingAug.name_zh.trim(),
        name_en: editingAug.name_en.trim(),
        rarity: editingAug.rarity,
        description_zh: editingAug.description_zh.trim(),
        aliases: editingAug.aliasesText
          .split(/[,，]/)
          .map((s) => s.trim())
          .filter(Boolean),
        tags: editingAug.tagsText
          .split(/[,，]/)
          .map((s) => s.trim())
          .filter(Boolean),
        patch_version: editingAug.patch_version.trim() || undefined,
      })
      onNotice('ok', `已保存海克斯《${saved.name_zh}》（拼音首字母：${saved.pinyin_initials}，已开启手动覆写保护）`)
      setEditingAug(null)
      await Promise.all([loadSummary(), loadAugments()])
      onDictionaryChange?.()
    } catch (err) {
      onNotice('err', err instanceof Error ? err.message : '保存海克斯失败')
    } finally {
      setSavingAug(false)
    }
  }

  const handleImportCsv = async () => {
    if (!csvText.trim() || importing) return
    setImporting(true)
    try {
      const res = await api.importHeroAugmentStats({
        format: 'csv',
        csv_text: csvText,
        patch_version: csvPatch.trim() || undefined,
      })
      onNotice('ok', `梯度批量导入完成：成功 ${res.imported} 条，跳过 ${res.skipped} 条（当前总计 ${res.total_stats} 条）`)
      setCsvText('')
      await Promise.all([loadSummary(), loadStats()])
      onDictionaryChange?.()
    } catch (err) {
      onNotice('err', err instanceof Error ? err.message : '导入胜率梯度失败')
    } finally {
      setImporting(false)
    }
  }

  return (
    <div className="space-y-6">
      {/* Overview + One-Click Sync */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="flex items-center gap-2 text-sm font-semibold text-amber-300">
              <BookMarked className="h-4 w-4" />
              <span>三引擎结构化数据底座（官方字典 + 英雄×海克斯梯度表）</span>
            </h2>
            <p className="mt-1 text-xs text-slate-400">
              对接腾讯国服静态 CDN、ARAM Mayhem 中文索引与 CommunityDragon 客户端包，自动生成拼音首字母供 3 秒点选与自动打标。
            </p>
          </div>
          <button
            type="button"
            disabled={syncing}
            onClick={handleSyncRemote}
            className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-cyan-600 to-indigo-600 px-4 py-2 text-xs font-semibold text-white shadow hover:from-cyan-500 hover:to-indigo-500 disabled:opacity-50"
          >
            {syncing ? <Loader2 className="h-4 w-4 animate-spin" /> : <CloudDownload className="h-4 w-4" />}
            <span>{syncing ? '正在在线同步...' : '一键在线同步最新数据'}</span>
          </button>
        </div>

        {summary && (
          <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
              <div className="text-[11px] text-slate-400">英雄字典 (champions)</div>
              <div className="mt-1 text-xl font-bold text-cyan-300">{summary.champions}</div>
              <div className="mt-0.5 text-[10px] text-slate-500">当前版本：{summary.patch_version || '-'}</div>
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
              <div className="text-[11px] text-slate-400">装备字典 (items)</div>
              <div className="mt-1 text-xl font-bold text-slate-100">{summary.items}</div>
              <div className="mt-0.5 text-[10px] text-slate-500">含大乱斗专属数值</div>
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
              <div className="text-[11px] text-slate-400">海克斯全图鉴 (augments)</div>
              <div className="mt-1 text-xl font-bold text-amber-300">{summary.augments}</div>
              <div className="mt-0.5 text-[10px] text-slate-400">
                银 {summary.augments_by_rarity.silver} · 金 {summary.augments_by_rarity.gold} · 彩{' '}
                {summary.augments_by_rarity.prismatic}
              </div>
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
              <div className="text-[11px] text-slate-400">英雄×海克斯梯度 (stats)</div>
              <div className="mt-1 text-xl font-bold text-emerald-300">{summary.stats}</div>
              <div className="mt-0.5 text-[10px] text-slate-500">
                手动覆写保护：{summary.custom_overrides} 条
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Augment Dictionary Browser + Override Editor */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-slate-100">
            海克斯强化官方词典（支持拼音首字母秒搜，如 <code className="text-cyan-300">zghs</code> /{' '}
            <code className="text-cyan-300">ylk</code>）
          </h3>
          <button
            type="button"
            onClick={() =>
              setEditingAug({
                id: '',
                name_zh: '',
                name_en: '',
                rarity: 'prismatic',
                description_zh: '',
                aliasesText: '',
                tagsText: '',
                patch_version: summary?.patch_version || '',
              })
            }
            className="inline-flex items-center gap-1 rounded-lg border border-cyan-500/40 bg-cyan-500/15 px-3 py-1.5 text-xs font-medium text-cyan-200 hover:bg-cyan-500/25"
          >
            <Plus className="h-3.5 w-3.5" /> 新增/覆写海克斯
          </button>
        </div>

        <div className="mt-3 flex flex-wrap gap-2">
          <div className="relative flex-1 min-w-[220px]">
            <Search className="pointer-events-none absolute left-3 top-2.5 h-3.5 w-3.5 text-slate-500" />
            <input
              type="text"
              value={augQuery}
              onChange={(e) => {
                setAugQuery(e.target.value)
                loadAugments(e.target.value, augRarity)
              }}
              placeholder="输入中文名、英文名或拼音首字母（如 zghs / ylk / nmbd）..."
              className="w-full rounded-xl border border-slate-700 bg-slate-950 py-2 pl-8 pr-3 text-xs text-slate-100 placeholder-slate-500 focus:border-cyan-400 focus:outline-none"
            />
          </div>
          <select
            value={augRarity}
            onChange={(e) => {
              setAugRarity(e.target.value)
              loadAugments(augQuery, e.target.value)
            }}
            className="rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-200"
          >
            <option value="">全部稀有度</option>
            <option value="prismatic">棱彩 (Prismatic)</option>
            <option value="gold">黄金 (Gold)</option>
            <option value="silver">白银 (Silver)</option>
          </select>
        </div>

        {editingAug && (
          <div className="mt-4 space-y-3 rounded-xl border border-cyan-500/40 bg-slate-950/90 p-4 text-xs">
            <div className="font-semibold text-cyan-300">
              {editingAug.id ? `编辑海克斯：${editingAug.name_zh} (${editingAug.id})` : '新增自定义海克斯强化'}
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <input
                type="text"
                value={editingAug.name_zh}
                onChange={(e) => setEditingAug({ ...editingAug, name_zh: e.target.value })}
                placeholder="中文名（必填，如 珠光护手）"
                className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-slate-100"
              />
              <input
                type="text"
                value={editingAug.name_en}
                onChange={(e) => setEditingAug({ ...editingAug, name_en: e.target.value })}
                placeholder="英文名（可选）"
                className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-slate-100"
              />
              <select
                value={editingAug.rarity}
                onChange={(e) =>
                  setEditingAug({
                    ...editingAug,
                    rarity: e.target.value as 'silver' | 'gold' | 'prismatic',
                  })
                }
                className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-slate-100"
              >
                <option value="prismatic">棱彩 (prismatic)</option>
                <option value="gold">黄金 (gold)</option>
                <option value="silver">白银 (silver)</option>
              </select>
            </div>
            <textarea
              rows={2}
              value={editingAug.description_zh}
              onChange={(e) => setEditingAug({ ...editingAug, description_zh: e.target.value })}
              placeholder="官方精确数值与机制效果描述..."
              className="w-full rounded-lg border border-slate-700 bg-slate-900 p-2.5 text-slate-100"
            />
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <input
                type="text"
                value={editingAug.aliasesText}
                onChange={(e) => setEditingAug({ ...editingAug, aliasesText: e.target.value })}
                placeholder="别名（逗号分隔，如 宝石手套）"
                className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-slate-100"
              />
              <input
                type="text"
                value={editingAug.tagsText}
                onChange={(e) => setEditingAug({ ...editingAug, tagsText: e.target.value })}
                placeholder="标签/套装（逗号分隔，如 技能暴击）"
                className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-slate-100"
              />
              <input
                type="text"
                value={editingAug.patch_version}
                onChange={(e) => setEditingAug({ ...editingAug, patch_version: e.target.value })}
                placeholder="适用版本号（如 26.24）"
                className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-slate-100"
              />
            </div>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setEditingAug(null)}
                className="rounded-lg border border-slate-700 px-3 py-1.5 text-slate-300"
              >
                取消
              </button>
              <button
                type="button"
                disabled={savingAug || !editingAug.name_zh.trim()}
                onClick={handleSaveAugment}
                className="rounded-lg bg-cyan-600 px-4 py-1.5 font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
              >
                {savingAug ? '保存中...' : '保存并开启覆写保护'}
              </button>
            </div>
          </div>
        )}

        <div className="mt-4 max-h-80 overflow-y-auto rounded-xl border border-slate-800">
          <table className="w-full text-left text-xs">
            <thead className="sticky top-0 bg-slate-950 text-slate-400">
              <tr>
                <th className="px-3 py-2">海克斯名称 / 拼音首字母</th>
                <th className="px-3 py-2">稀有度</th>
                <th className="px-3 py-2">官方精确数值描述</th>
                <th className="px-3 py-2 text-right">操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {augments.map((a) => {
                const rb = RARITY_BADGE[a.rarity] ?? RARITY_BADGE.silver
                return (
                  <tr key={a.id} className="hover:bg-slate-800/30">
                    <td className="px-3 py-2.5 align-top">
                      <div className="flex items-center gap-1.5 font-medium text-slate-100">
                        <span>{a.name_zh}</span>
                        {a.is_custom_override && (
                          <span className="rounded bg-cyan-500/20 px-1.5 py-0.5 text-[10px] text-cyan-300">
                            手动覆写
                          </span>
                        )}
                      </div>
                      <div className="mt-0.5 font-mono text-[10px] text-slate-500">
                        {a.pinyin_initials} · {a.id}
                      </div>
                    </td>
                    <td className="px-3 py-2.5 align-top">
                      <span className={`rounded-full border px-2 py-0.5 text-[10px] ${rb.cls}`}>
                        {rb.label}
                      </span>
                    </td>
                    <td className="px-3 py-2.5 align-top text-slate-300">
                      <div className="line-clamp-2 max-w-xl leading-relaxed">{a.description_zh || '-'}</div>
                    </td>
                    <td className="px-3 py-2.5 text-right align-top">
                      <button
                        type="button"
                        onClick={() =>
                          setEditingAug({
                            id: a.id,
                            name_zh: a.name_zh,
                            name_en: a.name_en,
                            rarity: (a.rarity as 'silver' | 'gold' | 'prismatic') || 'silver',
                            description_zh: a.description_zh,
                            aliasesText: (a.aliases || []).join(', '),
                            tagsText: (a.tags || []).join(', '),
                            patch_version: a.patch_version || '',
                          })
                        }
                        className="inline-flex items-center gap-1 rounded-lg border border-slate-700 px-2 py-1 text-[11px] text-cyan-300 hover:border-cyan-500/50"
                      >
                        <Edit3 className="h-3 w-3" /> 编辑
                      </button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </div>

      {/* Hero x Augment Stats + CSV Batch Import */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5 lg:col-span-7">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-slate-100">英雄 × 海克斯协同梯度与陷阱点评</h3>
            <div className="flex gap-2">
              <input
                type="text"
                value={statChamp}
                onChange={(e) => {
                  setStatChamp(e.target.value)
                  loadStats(e.target.value, statTier)
                }}
                placeholder="筛选英雄（如 拉克丝 / Lux）"
                className="w-40 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-100"
              />
              <select
                value={statTier}
                onChange={(e) => {
                  setStatTier(e.target.value)
                  loadStats(statChamp, e.target.value)
                }}
                className="rounded-lg border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-200"
              >
                <option value="">全部梯度</option>
                <option value="S+">S+</option>
                <option value="S">S</option>
                <option value="A">A</option>
                <option value="B">B</option>
                <option value="C">C (陷阱)</option>
              </select>
            </div>
          </div>

          <div className="mt-3 max-h-72 space-y-2 overflow-y-auto pr-1">
            {stats.map((s) => (
              <div
                key={s.id}
                className="rounded-xl border border-slate-800 bg-slate-950/60 px-3.5 py-2.5 text-xs"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="font-medium text-slate-100">
                    <span className="text-cyan-300">{s.champion_name}</span> ×{' '}
                    <span className="text-amber-200">{s.augment_name}</span>
                  </div>
                  <div className="flex items-center gap-2 font-mono text-[11px]">
                    <span
                      className={`rounded px-1.5 py-0.5 font-bold ${
                        s.tier === 'C'
                          ? 'bg-rose-500/20 text-rose-300'
                          : s.tier.startsWith('S')
                            ? 'bg-amber-500/20 text-amber-300'
                            : 'bg-slate-800 text-slate-200'
                      }`}
                    >
                      {s.tier}
                    </span>
                    {s.win_rate !== null && s.win_rate !== undefined && (
                      <span className="text-emerald-300">{s.win_rate.toFixed(1)}%</span>
                    )}
                    <span className="text-slate-500">{s.source}</span>
                  </div>
                </div>
                {s.synergy_note && (
                  <p className="mt-1 text-[11px] leading-relaxed text-slate-300">{s.synergy_note}</p>
                )}
              </div>
            ))}
          </div>
        </div>

        <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5 lg:col-span-5">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-amber-300">CSV 批量导入胜率/梯度表</h3>
            <button
              type="button"
              onClick={() => setCsvText(SAMPLE_CSV)}
              className="text-[11px] text-cyan-300 hover:underline"
            >
              填入示例模板
            </button>
          </div>
          <p className="mt-1 text-[11px] text-slate-400">
            列格式：<code className="text-cyan-300">champion,augment,tier,win_rate,pick_rate,synergy_note</code>
            （支持中文或英文英雄/海克斯名）。
          </p>
          <textarea
            rows={7}
            value={csvText}
            onChange={(e) => setCsvText(e.target.value)}
            placeholder="粘贴 CSV 数据，或点击右上角“填入示例模板”测试导入..."
            className="mt-3 w-full rounded-xl border border-slate-700 bg-slate-950 p-3 font-mono text-[11px] text-slate-200 focus:border-cyan-400 focus:outline-none"
          />
          <div className="mt-3 flex items-center gap-2">
            <input
              type="text"
              value={csvPatch}
              onChange={(e) => setCsvPatch(e.target.value)}
              placeholder="版本号（可选，如 26.24）"
              className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-200"
            />
            <button
              type="button"
              disabled={importing || !csvText.trim()}
              onClick={handleImportCsv}
              className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
            >
              {importing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Upload className="h-3.5 w-3.5" />}
              <span>批量导入</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
