import { useCallback, useEffect, useState } from 'react'
import { Cpu, Database, MessageSquare, ShieldCheck, Wrench } from 'lucide-react'
import { api, type HealthStatus } from './api/client'
import { AdvisorPage } from './pages/AdvisorPage'
import { WorkbenchPage } from './pages/WorkbenchPage'

export default function App() {
  const [view, setView] = useState<'advisor' | 'workbench'>('advisor')
  const [health, setHealth] = useState<HealthStatus | null>(null)

  const refreshHealth = useCallback(() => {
    api
      .getHealth()
      .then(setHealth)
      .catch(() => setHealth(null))
  }, [])

  useEffect(() => {
    refreshHealth()
  }, [view, refreshHealth])

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      {/* Top Hextech Header */}
      <header className="sticky top-0 z-30 border-b border-slate-800/90 bg-slate-950/90 backdrop-blur-md">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-4 py-3.5 sm:px-6">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-cyan-400 to-amber-400 font-black text-slate-950 shadow-lg">
              HX
            </div>
            <div>
              <h1 className="text-base font-bold tracking-tight text-slate-100">
                LOLassistent · 海克斯大乱斗 RAG 助手
              </h1>
              <p className="text-[11px] text-slate-400">
                LangGraph 编排 · 子块混合检索 (Qdrant) · 父块召回 (PG) · 本地 BGE 重排可追溯
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {/* System health pills */}
            {health && (
              <div className="hidden items-center gap-2 rounded-xl border border-slate-800 bg-slate-900/80 px-3 py-1.5 text-[11px] text-slate-300 xl:flex">
                <span className="inline-flex items-center gap-1">
                  <Database className={`h-3.5 w-3.5 ${health.database.ok ? 'text-emerald-400' : 'text-rose-400'}`} />
                  {health.database.dialect || 'DB'}
                </span>
                <span className="text-slate-700">|</span>
                <span className="inline-flex items-center gap-1">
                  <ShieldCheck className={`h-3.5 w-3.5 ${health.qdrant.ok ? 'text-cyan-400' : 'text-rose-400'}`} />
                  Qdrant({health.qdrant.points_count ?? 0})
                </span>
                <span className="text-slate-700">|</span>
                <span className="inline-flex items-center gap-1">
                  <Cpu className="h-3.5 w-3.5 text-amber-400" />
                  {health.models.device}
                </span>
              </div>
            )}

            <nav className="flex rounded-xl border border-slate-800 bg-slate-900 p-1 text-xs font-medium">
              <button
                type="button"
                onClick={() => setView('advisor')}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 transition ${
                  view === 'advisor'
                    ? 'bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-500/40'
                    : 'text-slate-400 hover:text-slate-100'
                }`}
              >
                <MessageSquare className="h-3.5 w-3.5" />
                海克斯决策顾问
              </button>
              <button
                type="button"
                onClick={() => setView('workbench')}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 transition ${
                  view === 'workbench'
                    ? 'bg-amber-500/20 text-amber-200 ring-1 ring-amber-500/40'
                    : 'text-slate-400 hover:text-slate-100'
                }`}
              >
                <Wrench className="h-3.5 w-3.5" />
                RAG 工程工作台
              </button>
            </nav>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl px-4 py-6 sm:px-6">
        {view === 'advisor' ? (
          <AdvisorPage />
        ) : (
          <WorkbenchPage onKnowledgeChange={refreshHealth} />
        )}
      </main>
    </div>
  )
}
