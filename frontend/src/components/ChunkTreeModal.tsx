import { useState } from 'react'
import { ChevronDown, ChevronRight, FileText, Layers, X } from 'lucide-react'
import type { DocumentDetail } from '../api/client'

interface ChunkTreeModalProps {
  doc: DocumentDetail
  onClose: () => void
}

export function ChunkTreeModal({ doc, onClose }: ChunkTreeModalProps) {
  const [tab, setTab] = useState<'tree' | 'cleaned'>('tree')
  const [openParents, setOpenParents] = useState<Record<string, boolean>>(() => {
    const first = doc.parent_chunks[0]?.id
    return first ? { [first]: true } : {}
  })

  const toggle = (id: string) => setOpenParents((prev) => ({ ...prev, [id]: !prev[id] }))

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm">
      <div className="flex max-h-[88vh] w-full max-w-5xl flex-col overflow-hidden rounded-2xl border border-slate-700 bg-slate-950 shadow-2xl">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-800 px-6 py-4">
          <div>
            <h3 className="text-base font-semibold text-slate-100">
              文档血缘与父子切分明细 · {doc.title}
            </h3>
            <p className="mt-1 text-xs text-slate-400">
              文件：{doc.filename}
              {doc.patch_version ? ` · 版本：${doc.patch_version}` : ''} · 清洗：{doc.raw_char_count} →{' '}
              {doc.cleaned_char_count} 字 · 父块 {doc.parent_count} 个 / 子块 {doc.child_count} 个
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* Metadata bar & view tabs */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 bg-slate-900/60 px-6 py-2.5 text-xs">
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => setTab('tree')}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-medium ${
                tab === 'tree'
                  ? 'bg-cyan-500/20 text-cyan-300 ring-1 ring-cyan-500/40'
                  : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              <Layers className="h-3.5 w-3.5" />
              父子块切分树 ({doc.parent_count} 父 / {doc.child_count} 子)
            </button>
            <button
              type="button"
              onClick={() => setTab('cleaned')}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-medium ${
                tab === 'cleaned'
                  ? 'bg-amber-500/20 text-amber-300 ring-1 ring-amber-500/40'
                  : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              <FileText className="h-3.5 w-3.5" />
              清洗后 Markdown 原文
            </button>
          </div>
          <div className="font-mono text-[11px] text-slate-500">
            归档：{doc.raw_file_path}
          </div>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-6">
          {tab === 'cleaned' ? (
            <pre className="whitespace-pre-wrap rounded-xl border border-slate-800 bg-slate-900/70 p-4 font-mono text-xs leading-relaxed text-slate-200">
              {doc.cleaned_content}
            </pre>
          ) : (
            <div className="space-y-3">
              {doc.parent_chunks.map((parent) => {
                const isOpen = !!openParents[parent.id]
                return (
                  <div
                    key={parent.id}
                    className="rounded-xl border border-slate-800 bg-slate-900/60"
                  >
                    <button
                      type="button"
                      onClick={() => toggle(parent.id)}
                      className="flex w-full items-center justify-between px-4 py-3 text-left"
                    >
                      <div className="flex items-center gap-2 text-sm">
                        {isOpen ? (
                          <ChevronDown className="h-4 w-4 text-cyan-400" />
                        ) : (
                          <ChevronRight className="h-4 w-4 text-slate-500" />
                        )}
                        <span className="rounded bg-amber-500/15 px-2 py-0.5 font-mono text-xs text-amber-300">
                          Parent #{parent.chunk_index}
                        </span>
                        <span className="font-medium text-slate-100">{parent.section_path}</span>
                        {parent.hero_tags && parent.hero_tags.length > 0 && (
                          <span className="rounded bg-cyan-500/15 px-1.5 py-0.5 text-[10px] text-cyan-300">
                            英雄:{parent.hero_tags.slice(0, 3).join(',')}
                          </span>
                        )}
                        {parent.augment_tags && parent.augment_tags.length > 0 && (
                          <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-300">
                            海克斯:{parent.augment_tags.length}
                          </span>
                        )}
                      </div>
                      <span className="text-xs text-slate-400">
                        {parent.char_count} 字 · {parent.child_chunks.length} 个子块
                      </span>
                    </button>

                    {isOpen && (
                      <div className="space-y-4 border-t border-slate-800 px-4 py-4">
                        <div>
                          <div className="mb-1.5 text-xs font-medium text-amber-300">
                            PostgreSQL 父块全文（用于 Rerank 与 LLM 生成）
                          </div>
                          <pre className="whitespace-pre-wrap rounded-lg border border-slate-800 bg-slate-950 p-3 font-sans text-xs leading-relaxed text-slate-200">
                            {parent.content}
                          </pre>
                        </div>

                        <div className="space-y-2">
                          <div className="text-xs font-medium text-cyan-300">
                            Qdrant 关联子块列表（自动注入上下文标题前缀）
                          </div>
                          {parent.child_chunks.map((child) => (
                            <div
                              key={child.id}
                              className="rounded-lg border border-slate-800/90 bg-slate-950/70 p-3 text-xs"
                            >
                              <div className="flex items-center justify-between font-mono text-[11px] text-slate-500">
                                <span>
                                  Child #{child.chunk_index} · Point ID: {child.id}
                                </span>
                                <span>{child.char_count} 字</span>
                              </div>
                              <div className="mt-1.5 text-slate-200">
                                <span className="mr-1.5 rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-400">
                                  RAW
                                </span>
                                {child.raw_content}
                              </div>
                              <div className="mt-1.5 text-cyan-200/90">
                                <span className="mr-1.5 rounded bg-cyan-500/20 px-1.5 py-0.5 text-[10px] text-cyan-300">
                                  EMBEDDED
                                </span>
                                {child.embedded_content}
                              </div>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
