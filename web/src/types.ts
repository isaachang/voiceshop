export type LiveKind = 'ok' | 'warn' | 'none' | 'web' | 'unchecked'
export interface Live { kind: LiveKind; text: string; url?: string | null }

export interface Card {
  id: string
  kind: 'catalog' | 'web'
  title: string
  brand: string
  seller?: string
  price: string
  price_note: string
  image: string | null
  url?: string | null
  facts: string[]
  warn: string[]
  reason?: string | null
  top: boolean
  extra: boolean
  live: Live | null
}

export interface GuardHit { start: number; end: number; category: string; label: string }
export interface Guard { action: 'block' | 'strip'; text: string; hits: GuardHit[]; labels: string[]; kept: string | null; ms: number; tools: number; llm: boolean }

export interface Callout { kind: 'warn' | 'info' | 'bad' | 'err'; text: string }

export interface Result {
  turn_id: string
  transcript: string
  answer: string
  spoken: string
  picks: Card[]
  more: Card[]
  source: 'catalog' | 'web' | 'none'
  notice: Callout | null
  callouts: Callout[]
  blocked: boolean
  follow_up: string | null
  cites: Record<string, number | null>
  citations: { type: string; id: string; title: string; url?: string; source?: string }[]
  total_ms: number
  tts_url: string | null
  tts_est_seconds: number
  summary: string
  guard: Guard | null
}

export interface ToolCall { tool: string; args: Record<string, unknown>; purpose: string; n: number; ms?: number | null; cached: boolean; error?: string | null }
export interface Tech { node: string; mode: string; ms: number; summary: string; tools?: ToolCall[]; notes?: string[] }

export interface StepDisplay { label: string; sub?: string; chips?: string[]; kind?: string; bad?: boolean }
export interface Step extends StepDisplay { tech: Tech[]; ms: number }

export interface Thumb { image?: string | null; letter?: string; warn?: boolean }
/** One agent in the Steps panel, named as on the architecture slide. */
export interface AgentTool { name: string; text: string; chips: string[] }
export interface AgentRow {
  node: string; name: string; kind: 'speech' | 'rules' | 'llm' | 'tools' | 'mixed'; ms: number
  status: 'ok' | 'warn' | 'block' | 'skip' | 'after'; result: string; chips: string[]; tools: AgentTool[]
  tech?: Tech
}

export interface NodeEvent {
  agent?: AgentRow | null
  node: string
  display: StepDisplay[]
  doing: string
  tech: Tech
  hint: { use_web?: boolean; transcript?: string; thumbs?: Thumb[]; guard?: Guard }
}

export interface Turn {
  id: string
  said: string
  voice: boolean
  origin: 'chat' | 'imm'
  status: 'running' | 'done' | 'error'
  doing: string
  steps: Step[]
  pending: Tech[]
  agents: AgentRow[]
  result?: Result
  error?: string
  startedAt: number
  elapsed?: number
}

export interface TurnInput { text?: string; audio?: Blob; voice: boolean; origin: 'chat' | 'imm' }
export interface TurnListener {
  onNode?: (ev: NodeEvent) => void
  onTranscript?: (text: string) => void
  onResult?: (r: Result) => void
  onError?: (msg: string) => void
}
