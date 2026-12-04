export const STALE_AFTER_SIM_S = 15

/** offset = server clock minus local clock, in seconds. */
export const serverOffset = (serverTsWall: number, localNowMs: number) => serverTsWall - localNowMs / 1000
export const serverNow = (offset: number, localNowMs: number) => localNowMs / 1000 + offset

/** Seconds left on an approval card, computed on the server clock (never the local one). */
export const countdown = (deadlineTsWall: number | undefined, offset: number, localNowMs: number) =>
  deadlineTsWall == null ? null : Math.max(0, deadlineTsWall - serverNow(offset, localNowMs))

export const isStale = (lastUpdateSim: number | undefined, nowSim: number | undefined) =>
  lastUpdateSim == null || nowSim == null ? false : nowSim - lastUpdateSim > STALE_AFTER_SIM_S

export const fmtClock = (sec?: number) => {
  if (sec == null) return '--:--:--'
  const s = Math.floor(sec % 86400)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${p(Math.floor(s / 3600))}:${p(Math.floor((s % 3600) / 60))}:${p(s % 60)}`
}
export const fmtCountdown = (s: number | null) => {
  if (s == null) return 'no deadline'
  const t = Math.ceil(s)
  return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, '0')}`
}
