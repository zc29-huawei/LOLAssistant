import { useCallback, useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import {
  Check,
  Copy,
  Loader2,
  PictureInPicture2,
  Radio,
  RefreshCw,
  ShieldCheck,
  Smartphone,
  Swords,
  X,
} from 'lucide-react'
import {
  api,
  type AugmentCardsPayload,
  type LanInfoResponse,
  type LiveGameSnapshot,
} from '../api/client'
import { MarkdownContent } from './MarkdownContent'
import type { MatchSessionState } from './QuickPickPanel'

interface DocumentPiPWindow extends Window {
  document: Document
}

interface DocumentPictureInPictureAPI {
  requestWindow: (opts?: { width?: number; height?: number }) => Promise<DocumentPiPWindow>
}

declare global {
  interface Window {
    documentPictureInPicture?: DocumentPictureInPictureAPI
  }
}

function formatGameTime(sec?: number): string {
  const total = Math.max(0, Math.floor(sec ?? 0))
  const m = Math.floor(total / 60)
  const s = total % 60
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
}

interface LiveSyncBarProps {
  session: MatchSessionState
  onApplyLiveGame: (snapshot: LiveGameSnapshot) => void
  augmentCards: AugmentCardsPayload | null
  displayedAnswer: string
  loading: boolean
  stageLabel: string
}

export function LiveSyncBar({
  session,
  onApplyLiveGame,
  augmentCards,
  displayedAnswer,
  loading,
  stageLabel,
}: LiveSyncBarProps) {
  const [syncing, setSyncing] = useState(false)
  const [autoSync, setAutoSync] = useState(false)
  const [snapshot, setSnapshot] = useState<LiveGameSnapshot | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  // Document Picture-in-Picture window state
  const [pipWindow, setPipWindow] = useState<DocumentPiPWindow | null>(null)
  const [pipContainer, setPipContainer] = useState<HTMLElement | null>(null)

  // LAN Second Screen modal state
  const [lanOpen, setLanOpen] = useState(false)
  const [lanInfo, setLanInfo] = useState<LanInfoResponse | null>(null)
  const [lanLoading, setLanLoading] = useState(false)
  const [copiedUrl, setCopiedUrl] = useState<string | null>(null)

  const syncOnce = useCallback(async () => {
    setSyncing(true)
    setNotice(null)
    try {
      const data = await api.getLiveStatus()
      setSnapshot(data)
      if (data.in_game) {
        onApplyLiveGame(data)
      }
    } catch (err) {
      setNotice(err instanceof Error ? err.message : '局内同步请求失败')
    } finally {
      setSyncing(false)
    }
  }, [onApplyLiveGame])

  // Optional 10s auto-sync — strictly user opt-in
  useEffect(() => {
    if (!autoSync) return
    void syncOnce()
    const id = window.setInterval(() => {
      void syncOnce()
    }, 10000)
    return () => window.clearInterval(id)
  }, [autoSync, syncOnce])

  // Clean up PiP window on unmount
  useEffect(() => {
    return () => {
      if (pipWindow && !pipWindow.closed) {
        pipWindow.close()
      }
    }
  }, [pipWindow])

  const togglePiP = async () => {
    setNotice(null)
    if (pipWindow && !pipWindow.closed) {
      pipWindow.close()
      setPipWindow(null)
      setPipContainer(null)
      return
    }
    if (!window.documentPictureInPicture?.requestWindow) {
      setNotice('当前浏览器不支持原生画中画小窗，请使用最新版 Chrome 或 Edge。')
      return
    }
    try {
      const win = await window.documentPictureInPicture.requestWindow({
        width: 420,
        height: 620,
      })
      // Clone stylesheets so Tailwind classes render identically in PiP
      for (const sheet of Array.from(document.styleSheets)) {
        try {
          if (sheet.href) {
            const link = win.document.createElement('link')
            link.rel = 'stylesheet'
            link.href = sheet.href
            win.document.head.appendChild(link)
          } else if (sheet.cssRules) {
            const style = win.document.createElement('style')
            style.textContent = Array.from(sheet.cssRules)
              .map((r) => r.cssText)
              .join('\n')
            win.document.head.appendChild(style)
          }
        } catch {
          // ignore cross-origin stylesheet restrictions
        }
      }
      win.document.title = '海克斯大乱斗 · 战术小窗'
      win.document.body.className = 'bg-slate-950 text-slate-100 antialiased'
      const mount = win.document.createElement('div')
      win.document.body.appendChild(mount)
      win.addEventListener('pagehide', () => {
        setPipWindow(null)
        setPipContainer(null)
      })
      setPipWindow(win)
      setPipContainer(mount)
    } catch (err) {
      setNotice(err instanceof Error ? err.message : '无法打开画中画小窗')
    }
  }

  const openLanModal = async () => {
    setLanOpen(true)
    if (lanInfo) return
    setLanLoading(true)
    try {
      const info = await api.getLanInfo()
      setLanInfo(info)
    } catch (err) {
      setNotice(err instanceof Error ? err.message : '获取局域网地址失败')
    } finally {
      setLanLoading(false)
    }
  }

  const copyText = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text)
      setCopiedUrl(text)
      window.setTimeout(() => setCopiedUrl(null), 1800)
    } catch {
      setNotice('复制失败，请手动选中地址复制。')
    }
  }

  return (
    <>
      <div className="rounded-2xl border border-slate-800 bg-slate-900/75 px-4 py-3">
        <div className="flex flex-wrap items-center justify-between gap-2.5">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-cyan-200">
              <Radio className={`h-3.5 w-3.5 ${snapshot?.in_game ? 'text-emerald-400' : 'text-slate-500'}`} />
              <span>局内实时联动</span>
            </span>

            <button
              type="button"
              disabled={syncing}
              onClick={() => void syncOnce()}
              title="只读访问拳头官方 127.0.0.1:2999 接口，自动同步我方英雄与敌方 5 人阵容特征"
              className="inline-flex items-center gap-1.5 rounded-lg border border-cyan-500/40 bg-cyan-500/10 px-2.5 py-1 text-xs font-medium text-cyan-200 transition hover:bg-cyan-500/20 disabled:opacity-50"
            >
              {syncing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
              <span>同步局内 (2999)</span>
            </button>

            <label className="inline-flex cursor-pointer items-center gap-1.5 text-[11px] text-slate-400 select-none">
              <input
                type="checkbox"
                checked={autoSync}
                onChange={(e) => setAutoSync(e.target.checked)}
                className="h-3.5 w-3.5 rounded border-slate-700 bg-slate-950 text-cyan-500 focus:ring-0"
              />
              <span>每 10s 自动同步</span>
            </label>

            {snapshot && !snapshot.in_game && (
              <span className="rounded-full bg-slate-800 px-2 py-0.5 text-[11px] text-slate-400">
                未在对局中（进泉水后可用）
              </span>
            )}
            {snapshot?.in_game && (
              <span className="rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-[11px] font-medium text-emerald-200">
                对局中 · {formatGameTime(snapshot.game_time_sec)} · {snapshot.active_hero?.champion_name}
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => void togglePiP()}
              title="使用浏览器原生 Document Picture-in-Picture 打开置顶迷你战术窗（非游戏内覆盖层，零风控）"
              className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-medium transition ${
                pipWindow
                  ? 'border-amber-400/60 bg-amber-500/20 text-amber-200'
                  : 'border-slate-700 bg-slate-800/80 text-slate-200 hover:border-cyan-500/50 hover:text-cyan-200'
              }`}
            >
              <PictureInPicture2 className="h-3.5 w-3.5" />
              <span>{pipWindow ? '关闭画中画小窗' : '画中画置顶窗'}</span>
            </button>

            <button
              type="button"
              onClick={() => void openLanModal()}
              title="用同一 Wi-Fi 下的手机或平板打开本助手作为零风控战术副屏"
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800/80 px-2.5 py-1 text-xs font-medium text-slate-200 transition hover:border-cyan-500/50 hover:text-cyan-200"
            >
              <Smartphone className="h-3.5 w-3.5" />
              <span>手机/平板副屏</span>
            </button>
          </div>
        </div>

        {/* Live 10-player enemy strip when in game */}
        {snapshot?.in_game && snapshot.enemies && snapshot.enemies.length > 0 && (
          <div className="mt-2.5 flex flex-wrap items-center gap-1.5 border-t border-slate-800/80 pt-2.5 text-[11px]">
            <span className="inline-flex items-center gap-1 font-medium text-rose-300">
              <Swords className="h-3 w-3" />
              敌方阵容：
            </span>
            {snapshot.enemies.map((e, i) => (
              <span
                key={`${e.champion_id}-${i}`}
                title={
                  e.items.length > 0
                    ? `${e.champion_name} (Lv.${e.level}) 已购装备：${e.items.map((it) => it.name).join(' / ')}`
                    : `${e.champion_name} (Lv.${e.level}) 暂无装备`
                }
                className="rounded-md border border-slate-700/80 bg-slate-950/80 px-2 py-0.5 text-slate-200"
              >
                {e.champion_name}
                {e.items.length > 0 && (
                  <span className="ml-1 text-[10px] text-slate-400">({e.items.length}件)</span>
                )}
              </span>
            ))}
          </div>
        )}

        {notice && (
          <div className="mt-2 flex items-center justify-between rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1.5 text-[11px] text-amber-200">
            <span>{notice}</span>
            <button type="button" onClick={() => setNotice(null)} className="opacity-70 hover:opacity-100">
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )}
      </div>

      {/* Document Picture-in-Picture Portal HUD */}
      {pipContainer &&
        createPortal(
          <div className="min-h-screen space-y-3 bg-slate-950 p-3.5 text-slate-100">
            <div className="flex items-center justify-between border-b border-slate-800 pb-2">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-amber-300">
                <ShieldCheck className="h-4 w-4 text-cyan-400" />
                <span>海克斯大乱斗 · 战术小窗</span>
              </div>
              {session.hero && (
                <span className="rounded-full border border-cyan-500/40 bg-cyan-500/10 px-2 py-0.5 text-[11px] text-cyan-200">
                  {session.hero}
                </span>
              )}
            </div>

            {session.ownedAugments.length > 0 && (
              <div className="flex flex-wrap items-center gap-1 text-[11px]">
                <span className="text-slate-400">已选：</span>
                {session.ownedAugments.map((o) => (
                  <span key={o} className="rounded bg-amber-500/15 px-1.5 py-0.5 text-amber-200">
                    {o}
                  </span>
                ))}
              </div>
            )}

            {augmentCards && augmentCards.cards.length > 0 && (
              <div className="space-y-2">
                {augmentCards.cards.map((c) => (
                  <div
                    key={c.augment_id}
                    className={`rounded-xl border p-2.5 text-xs ${
                      c.recommended
                        ? 'border-amber-400/60 bg-amber-500/10'
                        : c.tier === 'C'
                          ? 'border-rose-500/40 bg-rose-500/10'
                          : 'border-slate-800 bg-slate-900/90'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold text-white">
                        {c.name_zh}
                        {c.recommended ? ' ★首选' : c.tier === 'C' ? ' ⚠避坑' : ''}
                      </span>
                      <span className="font-mono text-[11px] text-cyan-300">
                        {c.tier ? `${c.tier}级` : ''}
                        {typeof c.win_rate === 'number' ? ` ${c.win_rate.toFixed(1)}%` : ''}
                      </span>
                    </div>
                    {c.synergy_note && (
                      <div className="mt-1 text-[11px] text-amber-200/90">{c.synergy_note}</div>
                    )}
                  </div>
                ))}
              </div>
            )}

            <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-3 text-xs">
              {displayedAnswer ? (
                <MarkdownContent content={displayedAnswer} />
              ) : loading ? (
                <div className="flex items-center gap-2 text-cyan-300">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  <span>{stageLabel || '正在生成海克斯建议...'}</span>
                </div>
              ) : (
                <p className="text-slate-400">在主页面选择海克斯或按 Ctrl+V 粘贴截图后，此处将实时同步首屏梯度卡与极速结论。</p>
              )}
            </div>
          </div>,
          pipContainer,
        )}

      {/* LAN Mobile/Tablet Second Screen Modal */}
      {lanOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm"
          onClick={() => setLanOpen(false)}
        >
          <div
            className="w-full max-w-md space-y-4 rounded-2xl border border-slate-700 bg-slate-900 p-5 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-slate-800 pb-3">
              <div className="flex items-center gap-2 text-sm font-semibold text-cyan-200">
                <Smartphone className="h-4 w-4" />
                <span>手机 / 平板局域网战术副屏</span>
              </div>
              <button
                type="button"
                onClick={() => setLanOpen(false)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-800 hover:text-white"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <p className="text-xs leading-relaxed text-slate-300">
              将手机或 iPad 连接到与本机相同的局域网 Wi-Fi，在手机浏览器中打开下方地址即可作为零风控独立副屏实时查牌：
            </p>

            {lanLoading ? (
              <div className="flex items-center gap-2 py-4 text-xs text-slate-400">
                <Loader2 className="h-4 w-4 animate-spin" />
                <span>正在获取本机局域网地址...</span>
              </div>
            ) : lanInfo && lanInfo.urls.length > 0 ? (
              <div className="space-y-2">
                {lanInfo.urls.map((url) => (
                  <div
                    key={url}
                    className="flex items-center justify-between rounded-xl border border-cyan-500/40 bg-slate-950 px-3 py-2.5"
                  >
                    <span className="font-mono text-xs text-cyan-200">{url}</span>
                    <button
                      type="button"
                      onClick={() => void copyText(url)}
                      className="inline-flex items-center gap-1 rounded-lg bg-slate-800 px-2.5 py-1 text-[11px] text-slate-200 hover:bg-slate-700"
                    >
                      {copiedUrl === url ? (
                        <>
                          <Check className="h-3 w-3 text-emerald-400" />
                          已复制
                        </>
                      ) : (
                        <>
                          <Copy className="h-3 w-3" />
                          复制
                        </>
                      )}
                    </button>
                  </div>
                ))}
              </div>
            ) : (
              <div className="rounded-xl border border-slate-800 bg-slate-950 p-3 text-xs text-slate-400">
                未检测到非回环局域网 IP，请检查本机 Wi-Fi / 以太网连接。
              </div>
            )}

            <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3 text-[11px] leading-relaxed text-slate-400">
              <div className="font-semibold text-slate-300">启动提示（允许局域网访问）：</div>
              <code className="mt-1 block rounded bg-slate-900 px-2 py-1 font-mono text-amber-200">
                {lanInfo?.bind_hint ?? 'uvicorn app.main:app --host 0.0.0.0 --port 8000'}
              </code>
              <p className="mt-1.5">
                如手机端无法连通，请确认 Windows 防火墙允许该端口的专用网络入站访问。
              </p>
            </div>
          </div>
        </div>
      )}
    </>
  )
}
