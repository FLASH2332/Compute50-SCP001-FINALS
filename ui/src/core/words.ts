/** Plain words for the codes in the messages. The code stays on screen in small text so rules can be audited. */
const ACTIONS: Record<string, string> = {
  SIGNAL_RETIME: 'Change signal timing',
  GREEN_CORRIDOR: 'Clear a green route',
  DIVERSION: 'Divert traffic',
  VMS_TEMPLATE: 'Show a road sign message',
  VMS_FREETEXT: 'Show a custom sign message',
  SPEED_ADVISORY: 'Advise a slower speed',
  VSL: 'Change the speed limit',
  LANE_CLOSURE: 'Close a lane',
  LANE_REVERSAL: 'Reverse a lane',
  DISPATCH_RECOMMEND: 'Suggest sending help',
}
const TIERS: Record<string, string> = {
  AUTO: 'runs by itself',
  AUTO_NOTIFY: 'runs by itself, you are told',
  APPROVE: 'needs your approval',
  HUMAN_ONLY: 'only a person can do it',
  BLOCKED: 'blocked by a safety rule',
}
const RULES: Record<string, string> = {
  R01: 'minimum green time', R02: 'longest green and cycle', R03: 'yellow and all-red time', R04: 'pedestrian crossing time',
  R05: 'conflicting greens', R06: 'size of the green change', R07: 'narrow road', R08: 'school hours',
  R09: 'closed or flooded road', R10: 'diversion limit', R11: 'one-way streets and bans', R12: 'how long cross traffic waits',
  R13: 'approved sign wording', R14: 'targets that exist', R15: 'changes too often', R16: 'unknown action or missing data',
}
const STATUSES: Record<string, string> = { SUSPECTED: 'not yet confirmed', CONFIRMED: 'confirmed', CLEARED: 'cleared', REJECTED: 'false alarm' }

const MEASURES: Record<string, [string, string?]> = {
  delay_s: ['Total delay', 'seconds'], queue_veh: ['Vehicles queued'], conflicts: ['Near-misses'],
  ev_eta_s: ['Ambulance arrives in', 'seconds'], disruption: ['Disruption (0 to 1)'], equity: ['Fairness (0 to 1)'],
}
/** One measure of an option's effect as a sentence part, e.g. "Total delay: 95 seconds". */
export const measureLine = (key: string, value: unknown) => {
  const [label, unit] = MEASURES[key] ?? [key.replace(/_/g, ' ')]
  return `${label}: ${value}${unit ? ` ${unit}` : ''}`
}

const name = (table: Record<string, string>, code = '') => table[code] ?? code
export const actionName = (code?: string) => name(ACTIONS, code)
export const tierName = (code?: string) => name(TIERS, code)
export const ruleName = (code?: string) => name(RULES, code)
export const statusName = (code?: string) => name(STATUSES, code)

const longestFirst = (t: Record<string, string>) => Object.keys(t).sort((a, b) => b.length - a.length).join('|')
const ACTION_RE = new RegExp(`\\b(${longestFirst(ACTIONS)})\\b`, 'g')
const TIER_RE = new RegExp(`=(${longestFirst(TIERS)})\\b`, 'g')

/** Replace action codes, and tiers written as CODE=TIER, inside a sentence. */
export const plainText = (text = '') => text.replace(ACTION_RE, c => ACTIONS[c]).replace(TIER_RE, (_, t) => `=${TIERS[t]}`)
