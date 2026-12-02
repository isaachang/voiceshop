import type { ReactNode } from 'react'
import type { Card, Result } from './types'

export const fmtS = (s: number) => (s < 0.05 ? '<0.1s' : s.toFixed(1) + 's')

/** Split the answer into small tokens (words, **bold**, `code`, [citations]) so it can stream in word by word. */
export function answerTokens(r: Result, onCite?: (i: number) => void): ReactNode[][] {
  return r.answer.split(/\n{2,}/).map((para, pi) => {
    const out: ReactNode[] = []
    para.split(/(\*\*.+?\*\*|`[^`]+`|\[(?:amz2020-[0-9a-f]+|W\d+)(?:\s*[,;]\s*(?:amz2020-[0-9a-f]+|W\d+))*\])/).forEach((part, i) => {
      if (!part) return
      const k = `${pi}-${i}`
      if (part.startsWith('**')) out.push(<b key={k}>{part.slice(2, -2)}</b>)
      else if (part.startsWith('`')) out.push(<code key={k}>{part.slice(1, -1)}</code>)
      else if (/^\[(amz2020|W\d)/.test(part)) {
        part.slice(1, -1).split(/\s*[,;]\s*/).forEach((id, j) => {
          const idx = r.cites[id]
          const web = id.startsWith('W')
          out.push(
            <span key={`${k}-${j}`} className={'cn' + (web ? ' w' : '')} title={citeTitle(r, id)}
              onClick={() => idx != null && onCite?.(idx)}>
              {web ? id : idx != null ? idx + 1 : '·'}
            </span>,
          )
        })
      } else part.split(/(\s+)/).forEach((w, j) => w && out.push(<span key={`${k}-${j}`}>{w}</span>))
    })
    return out
  })
}

function citeTitle(r: Result, id: string) {
  const c = r.citations.find(x => x.id === id)
  return c ? `${c.title}${c.source ? ' · ' + c.source : ''}` : id
}

const GENERIC = new Set(('the and for with toy toys kids kid baby toddler toddlers wooden wood set sets pack piece pieces year years old ' +
  'months month age ages gift boys girls children child inch inches mini small large new great best one two three four five six ' +
  'seven eight nine ten from that this your you are can also option options another other would like more any about cost costs ' +
  'dollars dollar price priced listed catalog online find could consider what which wireless headphones headphone gaming laptop laptops black white red blue').split(' '))

/** Distinctive words of each card's title, used to light up the card the voice is talking about. */
export function cardKeys(cards: Card[]): string[][] {
  const words = cards.map(c => new Set((c.brand + ' ' + c.title).toLowerCase().replace(/[^a-z0-9 ]/g, ' ').split(/\s+/)
    .filter(w => w.length >= 3 && !GENERIC.has(w))))
  return words.map((ws, i) => [...ws].filter(w => words.every((o, j) => j === i || !o.has(w))))
}

export const normWord = (w: string) => w.toLowerCase().replace(/[^a-z0-9]/g, '')
