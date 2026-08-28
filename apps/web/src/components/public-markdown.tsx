import type { ReactNode } from 'react'

interface PublicMarkdownProps {
  markdown: string
}

/** Render the small, public Markdown subset emitted by the formal API without HTML injection. */
export function PublicMarkdown({ markdown }: PublicMarkdownProps) {
  const blocks = parseBlocks(markdown)
  return (
    <div className="assistant-markdown">
      {blocks.map((block, index) => renderBlock(block, index))}
    </div>
  )
}

type MarkdownBlock =
  | { kind: 'heading'; level: 2 | 3; text: string }
  | { kind: 'paragraph'; text: string }
  | { kind: 'quote'; text: string }
  | { kind: 'list'; items: string[] }

function parseBlocks(markdown: string): MarkdownBlock[] {
  const blocks: MarkdownBlock[] = []
  let list: string[] = []
  const flushList = () => {
    if (list.length > 0) blocks.push({ kind: 'list', items: list })
    list = []
  }
  for (const rawLine of markdown.replaceAll('\r\n', '\n').split('\n')) {
    const line = rawLine.trim()
    if (!line) {
      flushList()
      continue
    }
    const heading = /^(##|###)\s+(.+)$/.exec(line)
    if (heading) {
      flushList()
      blocks.push({ kind: 'heading', level: heading[1]!.length as 2 | 3, text: heading[2]! })
    } else if (line.startsWith('- ')) {
      list.push(line.slice(2))
    } else if (line.startsWith('> ')) {
      flushList()
      blocks.push({ kind: 'quote', text: line.slice(2) })
    } else {
      flushList()
      blocks.push({ kind: 'paragraph', text: line })
    }
  }
  flushList()
  return blocks
}

function renderBlock(block: MarkdownBlock, index: number): ReactNode {
  const key = `${block.kind}-${index}`
  if (block.kind === 'heading') {
    return block.level === 2
      ? <h2 key={key}>{inline(block.text)}</h2>
      : <h3 key={key}>{inline(block.text)}</h3>
  }
  if (block.kind === 'list') {
    return <ul key={key}>{block.items.map((item, itemIndex) => (
      <li key={`${itemIndex}-${item}`}>{inline(item)}</li>
    ))}</ul>
  }
  if (block.kind === 'quote') return <blockquote key={key}>{inline(block.text)}</blockquote>
  return <p key={key}>{inline(block.text)}</p>
}

function inline(text: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).filter(Boolean).map((part, index) => {
    const key = `${index}-${part}`
    if (part.startsWith('**') && part.endsWith('**')) {
      return <strong key={key}>{part.slice(2, -2)}</strong>
    }
    if (part.startsWith('`') && part.endsWith('`')) {
      return <code key={key}>{part.slice(1, -1)}</code>
    }
    return part
  })
}
