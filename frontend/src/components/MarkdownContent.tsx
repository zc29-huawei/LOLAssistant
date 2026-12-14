import { Component, Fragment, type ReactNode } from 'react'

interface MarkdownContentProps {
  content: string
  className?: string
}

const INLINE_TOKEN_SOURCE =
  '(`[^`\\n]+`|\\*\\*(.+?)\\*\\*|\\*([^\\*\\n]+?)\\*|\\[([^\\]\\n]+)\\]\\((https?:\\/\\/[^\\s)]+)\\)|\\[(\\d+)\\])'

function renderInline(text: string, keyPrefix: string, depth = 0): ReactNode[] {
  if (!text) return []
  if (depth > 4) return [text]

  const tokenRe = new RegExp(INLINE_TOKEN_SOURCE, 'g')
  const nodes: ReactNode[] = []
  let lastIdx = 0
  let match: RegExpExecArray | null
  let tokenIdx = 0

  while ((match = tokenRe.exec(text)) !== null) {
    if (match.index > lastIdx) {
      nodes.push(text.slice(lastIdx, match.index))
    }

    const full = match[0]
    const key = `${keyPrefix}-${tokenIdx++}`

    if (full.startsWith('`') && full.endsWith('`')) {
      nodes.push(
        <code
          key={key}
          className="rounded bg-slate-800/90 px-1.5 py-0.5 font-mono text-[0.85em] text-cyan-200"
        >
          {full.slice(1, -1)}
        </code>,
      )
    } else if (match[2] !== undefined) {
      nodes.push(
        <strong key={key} className="font-semibold text-amber-200">
          {renderInline(match[2], `${key}-b`, depth + 1)}
        </strong>,
      )
    } else if (match[3] !== undefined) {
      nodes.push(
        <em key={key} className="italic text-slate-100">
          {renderInline(match[3], `${key}-i`, depth + 1)}
        </em>,
      )
    } else if (match[4] && match[5]) {
      nodes.push(
        <a
          key={key}
          href={match[5]}
          target="_blank"
          rel="noopener noreferrer"
          className="text-cyan-300 underline decoration-cyan-500/50 underline-offset-2 hover:text-cyan-200"
        >
          {match[4]}
        </a>,
      )
    } else if (match[6]) {
      nodes.push(
        <span
          key={key}
          className="mx-0.5 inline-flex items-center rounded bg-cyan-500/20 px-1.5 py-0.2 font-mono text-[11px] font-semibold text-cyan-300 ring-1 ring-cyan-500/40"
        >
          [{match[6]}]
        </span>,
      )
    } else {
      nodes.push(full)
    }

    lastIdx = match.index + full.length
    if (tokenRe.lastIndex === match.index) {
      tokenRe.lastIndex++
    }
  }

  if (lastIdx < text.length) {
    nodes.push(text.slice(lastIdx))
  }
  return nodes
}

function isTableDivider(line: string): boolean {
  const trimmed = line.trim()
  if (!trimmed.includes('|')) return false
  const inner = trimmed.replace(/^\|/, '').replace(/\|$/, '')
  const cells = inner.split('|').map((c) => c.trim())
  return cells.length >= 1 && cells.every((c) => /^:?-{1,}:?$/.test(c))
}

function splitTableRow(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, '').replace(/\|$/, '')
  return trimmed.split('|').map((cell) => cell.trim())
}

const HEADING_RE = /^(#{1,6})\s+(.+?)\s*$/
const HR_RE = /^\s*([-*_])\1{2,}\s*$/
const UL_RE = /^(\s*)[-*+]\s+(.+)$/
const OL_RE = /^(\s*)(\d+)[.、)]\s+(.+)$/
const FENCE_RE = /^\s*(`{3,}|~{3,})(.*)$/

interface ErrorBoundaryProps {
  fallbackText: string
  className?: string
  children: ReactNode
}

interface ErrorBoundaryState {
  hasError: boolean
}

class MarkdownErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { hasError: false }

  static getDerivedStateFromError(): ErrorBoundaryState {
    return { hasError: true }
  }

  componentDidUpdate(prevProps: ErrorBoundaryProps) {
    if (this.state.hasError && prevProps.fallbackText !== this.props.fallbackText) {
      this.setState({ hasError: false })
    }
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className={`whitespace-pre-wrap text-sm leading-7 text-slate-200 ${this.props.className ?? ''}`}>
          {this.props.fallbackText}
        </div>
      )
    }
    return this.props.children
  }
}

function MarkdownContentInner({ content, className = '' }: MarkdownContentProps) {
  const safeContent = String(content ?? '')
  const lines = safeContent.replace(/\r\n/g, '\n').replace(/\r/g, '\n').split('\n')
  const blocks: ReactNode[] = []
  let i = 0
  let blockKey = 0

  while (i < lines.length) {
    const line = lines[i]
    const trimmed = line.trim()

    if (!trimmed) {
      i++
      continue
    }

    // Fenced code block
    const fenceMatch = FENCE_RE.exec(line)
    if (fenceMatch) {
      const fenceChar = fenceMatch[1][0]
      const fenceLen = fenceMatch[1].length
      const lang = fenceMatch[2].trim()
      const codeLines: string[] = []
      i++
      while (i < lines.length) {
        const closeMatch = FENCE_RE.exec(lines[i])
        if (closeMatch && closeMatch[1][0] === fenceChar && closeMatch[1].length >= fenceLen) {
          i++
          break
        }
        codeLines.push(lines[i])
        i++
      }
      blocks.push(
        <pre
          key={`b-${blockKey++}`}
          className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-950/90 p-3.5 font-mono text-xs leading-relaxed text-slate-200"
        >
          {lang && <div className="mb-1.5 text-[10px] uppercase tracking-wider text-slate-500">{lang}</div>}
          <code>{codeLines.join('\n')}</code>
        </pre>,
      )
      continue
    }

    // Horizontal rule
    if (HR_RE.test(line)) {
      blocks.push(<hr key={`b-${blockKey++}`} className="border-slate-800" />)
      i++
      continue
    }

    // Heading
    const headingMatch = HEADING_RE.exec(trimmed)
    if (headingMatch) {
      const level = headingMatch[1].length
      const text = headingMatch[2]
      const k = `b-${blockKey++}`
      if (level === 1) {
        blocks.push(
          <h1 key={k} className="text-base font-bold text-amber-300">
            {renderInline(text, k)}
          </h1>,
        )
      } else if (level === 2) {
        blocks.push(
          <h2 key={k} className="pt-1 text-sm font-bold text-amber-300">
            {renderInline(text, k)}
          </h2>,
        )
      } else if (level === 3) {
        blocks.push(
          <h3 key={k} className="pt-1 text-sm font-semibold text-cyan-300">
            {renderInline(text, k)}
          </h3>,
        )
      } else {
        blocks.push(
          <h4 key={k} className="text-xs font-semibold text-slate-100">
            {renderInline(text, k)}
          </h4>,
        )
      }
      i++
      continue
    }

    // Blockquote
    if (trimmed.startsWith('>')) {
      const quoteLines: string[] = []
      while (i < lines.length && lines[i].trim().startsWith('>')) {
        quoteLines.push(lines[i].trim().replace(/^>\s?/, ''))
        i++
      }
      const k = `b-${blockKey++}`
      blocks.push(
        <blockquote
          key={k}
          className="rounded-r-xl border-l-2 border-amber-400/70 bg-amber-500/5 px-3.5 py-2 text-xs leading-relaxed text-slate-200"
        >
          {quoteLines.map((ql, idx) => (
            <p key={idx} className={idx > 0 ? 'mt-1' : ''}>
              {renderInline(ql, `${k}-q${idx}`)}
            </p>
          ))}
        </blockquote>,
      )
      continue
    }

    // GFM Pipe Table
    if (line.includes('|') && i + 1 < lines.length && isTableDivider(lines[i + 1])) {
      const headers = splitTableRow(line)
      i += 2
      const rows: string[][] = []
      while (i < lines.length && lines[i].trim() && lines[i].includes('|')) {
        rows.push(splitTableRow(lines[i]))
        i++
      }
      const k = `b-${blockKey++}`
      blocks.push(
        <div key={k} className="overflow-x-auto rounded-xl border border-slate-800">
          <table className="w-full border-collapse text-left text-xs">
            <thead className="bg-slate-950/90 text-amber-200">
              <tr>
                {headers.map((h, hIdx) => (
                  <th key={hIdx} className="border-b border-slate-800 px-3 py-2 font-semibold">
                    {renderInline(h, `${k}-h${hIdx}`)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/80 bg-slate-950/40 text-slate-200">
              {rows.map((row, rIdx) => (
                <tr key={rIdx}>
                  {headers.map((_, cIdx) => (
                    <td key={cIdx} className="px-3 py-2 align-top">
                      {renderInline(row[cIdx] ?? '', `${k}-r${rIdx}-c${cIdx}`)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      )
      continue
    }

    // Unordered / Ordered list (supports nested indentation)
    const ulFirst = UL_RE.exec(line)
    const olFirst = OL_RE.exec(line)
    if (ulFirst || olFirst) {
      const isOrdered = Boolean(olFirst && !ulFirst)
      const items: Array<{ indent: number; marker: string; text: string }> = []
      while (i < lines.length) {
        const cur = lines[i]
        const uMatch = UL_RE.exec(cur)
        const oMatch = OL_RE.exec(cur)
        if (uMatch) {
          items.push({ indent: uMatch[1].length, marker: '•', text: uMatch[2] })
          i++
        } else if (oMatch) {
          items.push({ indent: oMatch[1].length, marker: `${oMatch[2]}.`, text: oMatch[3] })
          i++
        } else if (items.length > 0 && cur.trim() && /^\s{2,}/.test(cur) && !HEADING_RE.test(cur.trim())) {
          items[items.length - 1].text += `\n${cur.trim()}`
          i++
        } else {
          break
        }
      }
      const k = `b-${blockKey++}`
      const ListTag = isOrdered ? 'ol' : 'ul'
      blocks.push(
        <ListTag key={k} className="space-y-1.5">
          {items.map((item, idx) => {
            const subIndent = item.indent >= 2 ? 'pl-5' : 'pl-1'
            const segs = item.text.split('\n')
            return (
              <li key={idx} className={`flex items-start gap-2 leading-relaxed ${subIndent}`}>
                <span className="mt-0.5 shrink-0 font-mono text-xs text-cyan-400">{item.marker}</span>
                <span className="min-w-0 flex-1">
                  {segs.map((seg, sIdx) => (
                    <Fragment key={sIdx}>
                      {sIdx > 0 && <br />}
                      {renderInline(seg, `${k}-li${idx}-${sIdx}`)}
                    </Fragment>
                  ))}
                </span>
              </li>
            )
          })}
        </ListTag>,
      )
      continue
    }

    // Paragraph (consume consecutive plain lines)
    const paraLines: string[] = [trimmed]
    i++
    while (i < lines.length) {
      const next = lines[i]
      const nextTrimmed = next.trim()
      if (
        !nextTrimmed ||
        HEADING_RE.test(nextTrimmed) ||
        HR_RE.test(next) ||
        FENCE_RE.test(next) ||
        nextTrimmed.startsWith('>') ||
        UL_RE.test(next) ||
        OL_RE.test(next) ||
        (next.includes('|') && i + 1 < lines.length && isTableDivider(lines[i + 1]))
      ) {
        break
      }
      paraLines.push(nextTrimmed)
      i++
    }
    const k = `b-${blockKey++}`
    blocks.push(
      <p key={k} className="leading-7 text-slate-200">
        {paraLines.map((pl, pIdx) => (
          <Fragment key={pIdx}>
            {pIdx > 0 && <br />}
            {renderInline(pl, `${k}-p${pIdx}`)}
          </Fragment>
        ))}
      </p>,
    )
  }

  return <div className={`space-y-3 text-sm text-slate-200 ${className}`}>{blocks}</div>
}

export function MarkdownContent({ content, className = '' }: MarkdownContentProps) {
  const safeContent = String(content ?? '')
  return (
    <MarkdownErrorBoundary fallbackText={safeContent} className={className}>
      <MarkdownContentInner content={safeContent} className={className} />
    </MarkdownErrorBoundary>
  )
}
