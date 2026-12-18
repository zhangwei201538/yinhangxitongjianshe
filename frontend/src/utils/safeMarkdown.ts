export type MarkdownInlineToken =
  | { kind: 'text'; text: string }
  | { kind: 'bold'; text: string }
  | { kind: 'italic'; text: string }
  | { kind: 'code'; text: string }
  | { kind: 'link'; text: string; href: string }

export type MarkdownBlock =
  | { kind: 'heading'; level: 1 | 2 | 3 | 4 | 5 | 6; tokens: MarkdownInlineToken[] }
  | { kind: 'paragraph'; tokens: MarkdownInlineToken[] }
  | { kind: 'blockquote'; tokens: MarkdownInlineToken[] }
  | { kind: 'code'; lang: string; content: string }
  | { kind: 'image'; alt: string; src: string }
  | { kind: 'list'; ordered: boolean; items: MarkdownInlineToken[][] }
  | { kind: 'table'; headers: MarkdownInlineToken[][]; rows: MarkdownInlineToken[][][] }
  | { kind: 'hr' }

export interface CodeSyntaxToken {
  kind: 'plain' | 'comment' | 'string' | 'keyword' | 'number' | 'key'
  text: string
}

const CODE_SYNTAX_PATTERN =
  /(#.*$|\/\/.*$|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\b(?:SELECT|FROM|WHERE|AND|OR|INSERT|UPDATE|DELETE|CREATE|ALTER|DROP|JOIN|ON|LIMIT|ORDER|BY|GROUP|def|class|return|import|from|async|await|if|elif|else|for|while|try|except|const|let|var|function|export|true|false|null|None|True|False)\b|\b\d+(?:\.\d+)?\b|[A-Za-z_][A-Za-z0-9_.-]*(?=\s*:))/gm

/** Offline zero-dependency syntax tokenizer for safe Vue span rendering (no v-html). */
export function tokenizeCodeLines(content: string, lang = ''): CodeSyntaxToken[][] {
  const normLang = lang.trim().toLowerCase()
  const lines = (content || '').replace(/\r\n/g, '\n').split('\n')
  return lines.map((line) => {
    const tokens: CodeSyntaxToken[] = []
    let lastIndex = 0
    for (const match of line.matchAll(CODE_SYNTAX_PATTERN)) {
      const idx = match.index ?? 0
      if (idx > lastIndex) {
        tokens.push({ kind: 'plain', text: line.slice(lastIndex, idx) })
      }
      const raw = match[0]
      let kind: CodeSyntaxToken['kind']
      if (raw.startsWith('#') || raw.startsWith('//')) {
        kind = 'comment'
      } else if (raw.startsWith('"') || raw.startsWith("'")) {
        kind = 'string'
      } else if (/^\d/.test(raw)) {
        kind = 'number'
      } else if (
        normLang === 'json' ||
        normLang === 'yaml' ||
        normLang === 'yml' ||
        line
          .slice(idx + raw.length)
          .trimStart()
          .startsWith(':')
      ) {
        kind = line
          .slice(idx + raw.length)
          .trimStart()
          .startsWith(':')
          ? 'key'
          : 'keyword'
      } else {
        kind = 'keyword'
      }
      tokens.push({ kind, text: raw })
      lastIndex = idx + raw.length
    }
    if (lastIndex < line.length) {
      tokens.push({ kind: 'plain', text: line.slice(lastIndex) })
    }
    return tokens
  })
}

/** Allow only safe relative or http(s) URLs; block javascript:, data:, vbscript:, etc. */
export function sanitizeMarkdownHref(rawHref: string): string | null {
  const trimmed = rawHref.trim()
  if (!trimmed) return null
  if (trimmed.startsWith('/') && !trimmed.startsWith('//')) {
    return trimmed
  }
  try {
    const parsed = new URL(trimmed)
    if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
      return parsed.href
    }
  } catch {
    return null
  }
  return null
}

/** Allow only same-origin /api/v1/wiki/ attachment paths for Markdown images. */
export function sanitizeWikiImageSrc(rawSrc: string): string | null {
  const trimmed = rawSrc.trim()
  if (!trimmed) return null
  if (trimmed.startsWith('/api/v1/wiki/') && !trimmed.startsWith('//')) {
    return trimmed
  }
  return null
}

function splitTableCells(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, '').replace(/\|$/, '')
  return trimmed.split('|').map((cell) => cell.trim())
}

function isTableSeparatorLine(line: string): boolean {
  const trimmed = line.trim()
  if (!trimmed.includes('-')) return false
  const cells = splitTableCells(trimmed)
  return cells.length > 0 && cells.every((cell) => /^:?-{3,}:?$/.test(cell))
}

function isTableStart(lines: string[], idx: number): boolean {
  if (idx + 1 >= lines.length) return false
  const headerLine = lines[idx]?.trim() || ''
  const sepLine = lines[idx + 1]?.trim() || ''
  return headerLine.includes('|') && isTableSeparatorLine(sepLine)
}

const INLINE_PATTERN = /(`[^`\n]+`|\*\*[^*\n]+\*\*|\*[^*\n]+\*|\[[^\]\n]+\]\([^)\n]+\))/g

/** Parse inline Markdown spans into pure data tokens (no HTML injection possible). */
export function parseInlineMarkdown(line: string): MarkdownInlineToken[] {
  const tokens: MarkdownInlineToken[] = []
  let lastIndex = 0

  for (const match of line.matchAll(INLINE_PATTERN)) {
    const idx = match.index ?? 0
    if (idx > lastIndex) {
      tokens.push({ kind: 'text', text: line.slice(lastIndex, idx) })
    }
    const raw = match[0]
    if (raw.startsWith('`') && raw.endsWith('`')) {
      tokens.push({ kind: 'code', text: raw.slice(1, -1) })
    } else if (raw.startsWith('**') && raw.endsWith('**')) {
      tokens.push({ kind: 'bold', text: raw.slice(2, -2) })
    } else if (raw.startsWith('*') && raw.endsWith('*')) {
      tokens.push({ kind: 'italic', text: raw.slice(1, -1) })
    } else if (raw.startsWith('[')) {
      const linkMatch = /^\[([^\]\n]+)\]\(([^)\n]+)\)$/.exec(raw)
      if (linkMatch) {
        const safeHref = sanitizeMarkdownHref(linkMatch[2])
        if (safeHref) {
          tokens.push({ kind: 'link', text: linkMatch[1], href: safeHref })
        } else {
          tokens.push({ kind: 'text', text: linkMatch[1] })
        }
      } else {
        tokens.push({ kind: 'text', text: raw })
      }
    }
    lastIndex = idx + raw.length
  }

  if (lastIndex < line.length) {
    tokens.push({ kind: 'text', text: line.slice(lastIndex) })
  }
  return tokens
}

/**
 * Offline, zero-dependency Markdown block parser.
 * Produces structured AST nodes for Vue template rendering (zero v-html, zero XSS risk).
 */
export function parseSafeMarkdown(markdown: string): MarkdownBlock[] {
  const lines = (markdown || '').replace(/\r\n/g, '\n').split('\n')
  const blocks: MarkdownBlock[] = []

  let i = 0
  while (i < lines.length) {
    const line = lines[i]
    const trimmed = line.trim()

    if (!trimmed) {
      i += 1
      continue
    }

    // Fenced code block
    if (trimmed.startsWith('```')) {
      const lang = trimmed.slice(3).trim()
      const codeLines: string[] = []
      i += 1
      while (i < lines.length && !lines[i].trim().startsWith('```')) {
        codeLines.push(lines[i])
        i += 1
      }
      if (i < lines.length) i += 1
      blocks.push({ kind: 'code', lang, content: codeLines.join('\n') })
      continue
    }

    // Horizontal rule
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      blocks.push({ kind: 'hr' })
      i += 1
      continue
    }

    // Standalone image: ![alt](url)
    const imgMatch = /^!\[([^\]\n]*)\]\(([^)\n]+)\)$/.exec(trimmed)
    if (imgMatch) {
      const safeSrc = sanitizeWikiImageSrc(imgMatch[2])
      if (safeSrc) {
        blocks.push({ kind: 'image', alt: imgMatch[1].trim(), src: safeSrc })
      } else {
        blocks.push({ kind: 'paragraph', tokens: [{ kind: 'text', text: imgMatch[1] || trimmed }] })
      }
      i += 1
      continue
    }

    // GFM pipe table
    if (isTableStart(lines, i)) {
      const headers = splitTableCells(lines[i]).map((cell) => parseInlineMarkdown(cell))
      i += 2
      const rows: MarkdownInlineToken[][][] = []
      while (i < lines.length && lines[i].trim().includes('|')) {
        rows.push(splitTableCells(lines[i]).map((cell) => parseInlineMarkdown(cell)))
        i += 1
      }
      blocks.push({ kind: 'table', headers, rows })
      continue
    }

    // Heading (# .. ######)
    const headingMatch = /^(#{1,6})\s+(.+)$/.exec(trimmed)
    if (headingMatch) {
      const level = headingMatch[1].length as 1 | 2 | 3 | 4 | 5 | 6
      blocks.push({ kind: 'heading', level, tokens: parseInlineMarkdown(headingMatch[2]) })
      i += 1
      continue
    }

    // Blockquote
    if (trimmed.startsWith('>')) {
      const quoteLines: string[] = []
      while (i < lines.length && lines[i].trim().startsWith('>')) {
        quoteLines.push(lines[i].trim().replace(/^>\s?/, ''))
        i += 1
      }
      blocks.push({ kind: 'blockquote', tokens: parseInlineMarkdown(quoteLines.join(' ')) })
      continue
    }

    // Unordered list
    if (/^[-*+]\s+/.test(trimmed)) {
      const items: MarkdownInlineToken[][] = []
      while (i < lines.length && /^[-*+]\s+/.test(lines[i].trim())) {
        items.push(parseInlineMarkdown(lines[i].trim().replace(/^[-*+]\s+/, '')))
        i += 1
      }
      blocks.push({ kind: 'list', ordered: false, items })
      continue
    }

    // Ordered list
    if (/^\d+\.\s+/.test(trimmed)) {
      const items: MarkdownInlineToken[][] = []
      while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
        items.push(parseInlineMarkdown(lines[i].trim().replace(/^\d+\.\s+/, '')))
        i += 1
      }
      blocks.push({ kind: 'list', ordered: true, items })
      continue
    }

    // Paragraph (join consecutive plain text lines)
    const paraLines: string[] = [trimmed]
    i += 1
    while (i < lines.length) {
      const next = lines[i].trim()
      if (
        !next ||
        next.startsWith('```') ||
        next.startsWith('>') ||
        /^(#{1,6})\s+/.test(next) ||
        /^[-*+]\s+/.test(next) ||
        /^\d+\.\s+/.test(next) ||
        /^(-{3,}|\*{3,}|_{3,})$/.test(next) ||
        isTableStart(lines, i)
      ) {
        break
      }
      paraLines.push(next)
      i += 1
    }
    blocks.push({ kind: 'paragraph', tokens: parseInlineMarkdown(paraLines.join(' ')) })
  }

  return blocks
}
