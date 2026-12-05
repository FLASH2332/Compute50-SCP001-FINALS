// Loose types mirroring spec 4.3 / 4.4 / 4.5. Everything optional on purpose: the backend is the authority.
export type Provenance = 'REAL' | 'SIM' | 'SYNTHETIC'

export interface Msg {
  msg_id?: string
  type: string
  source?: string
  ts_sim?: number
  ts_wall?: number
  correlation_id?: string | null
  provenance?: Provenance
  [k: string]: any
}

export interface Check { rule_id: string; passed: boolean; margin?: number | null; detail?: string }
export interface Action { kind: string; action_id: string; ttl_s?: number; incident_id?: string | null; params?: Record<string, any> }

export interface CardAction {
  action_id: string; kind: string; params?: Record<string, any>; tier?: string; checks?: Check[]; safe?: boolean
}
export interface Card {
  decision_id: string
  correlation_id?: string | null
  incident_id?: string | null
  plan_id?: string
  option_id?: string
  actions?: CardAction[]
  what?: string
  where?: string
  why?: string
  // eval.result vs do-nothing; shape not pinned by the spec, rendered generically
  impact?: Record<string, any> | null
  rules_passed?: number
  confidence?: number
  urgency?: number
  created_ts_wall?: number
  deadline_ts_wall?: number
  on_timeout?: string
  status?: 'pending' | 'approved' | 'rejected' | 'timed_out' | 'superseded' | 'withdrawn'
  handled_by?: string | null
  attempts?: { operator_id: string; response?: string }[]
}

export interface TimelineItem {
  ts_sim?: number; ts_wall?: number; source?: string; type?: string; correlation_id?: string | null; text: string
}
export interface ActiveAction { action_id: string; kind: string; decision_id?: string; incident_id?: string | null; since_ts_sim?: number }

export interface Snapshot {
  server_ts_wall?: number
  ts_sim?: number
  mode?: 'auto' | 'manual'
  health?: Record<string, Msg>
  net_loaded?: boolean
  latest?: Record<string, Msg>
  per_segment?: Record<string, Record<string, Msg>>
  incidents?: Record<string, Msg>
  approvals?: Card[]
  active_actions?: ActiveAction[]
  timeline?: TimelineItem[]
}

export interface TraceOption {
  option_id: string; label?: string; origin?: 'rules' | 'playbook' | 'llm'; actions?: Action[]
  eval?: Record<string, any> | null
  score?: { total?: number; breakdown?: Record<string, number> } | null
  blocked_by?: string[]
}
export interface Trace {
  correlation_id: string
  incident?: Msg | null
  trigger?: Msg | null
  evidence?: { source_type?: string; ref?: string; strength?: number; stale?: boolean }[]
  reports?: Msg[]
  forecast?: Msg | null
  plan?: Msg | null
  options?: TraceOption[]
  conflicts_resolved?: { target: string; winner: string; losers: string[]; reason: string }[]
  choice?: Msg | null
  guarded?: { decision_id?: string; confidence?: number; timeout_s?: number; actions?: { action: Action; tier?: string; checks?: Check[] }[] } | null
  responses?: Msg[]
  commands?: Msg[]
  results?: Msg[]
  outcome?: Msg | null
  overrides?: Msg[]
  timeline?: TimelineItem[]
}

export interface Standing { id: string; decision_id: string; scope: { kinds?: string[]; incident_kinds?: string[]; area?: string | null }; expires_ts_wall: number; operator_id?: string }

export type Frame =
  | { kind: 'snapshot'; reset?: boolean; server_ts_wall: number; data: Snapshot }
  | { kind: 'msg'; server_ts_wall: number; topic: string; data: Msg }
  | { kind: 'approvals'; server_ts_wall: number; data: Card[] }

export interface Net {
  segments: Record<string, { id?: string; name?: string; shape?: [number, number][]; free_speed_mps?: number; lanes?: number }>
  junctions: Record<string, { id?: string; name?: string; lon: number; lat: number }>
  cameras?: any
}

// Cameras, clips and live speeds (served by api/video.py and api/live.py)
export interface Camera {
  id: string; osm_id?: number | string | null; lon: number; lat: number
  direction_deg?: number | null; zone?: string; source: 'osm' | 'placed'; sees: string[]
}
export interface Clip {
  clip_id: string; kind: 'crash' | 'normal' | 'pothole'; credit: string; source: string; licence: string
  media_url: string | null
  summary: { crash_confidence?: number; stopped_vehicles?: number; counts_by_class?: Record<string, number> }
}
export interface PlayResult { status: string; camera_id: string; clip_id: string; event: any | null; segment_id: string | null; note?: string }
export interface LiveRoad { segment_id: string; name: string; real_kmh: number | null; sim_kmh: number | null; real_tag: 'REAL'; sim_tag: 'SIM' }
export interface LiveSpeeds { available: boolean; reason: string | null; credit: string; polled_at: string | null; caveats: string[]; roads: LiveRoad[] }
