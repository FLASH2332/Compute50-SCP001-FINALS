import { describe, expect, it } from 'vitest'
import { LOS } from '../src/core/net'
import { MAP } from '../src/theme'

const raw = (g: Record<string, unknown>) => g as Record<string, string>
const sources = raw(import.meta.glob('../src/**/*.{ts,tsx}', { query: '?raw', import: 'default', eager: true }))
const css = Object.values(raw(import.meta.glob('../src/styles.css', { query: '?raw', import: 'default', eager: true })))[0]

const token = (name: string): [number, number, number] => {
  const hex = css.match(new RegExp(`--${name}:\\s*#([0-9a-fA-F]{6})`))?.[1]
  if (!hex) throw new Error(`no token --${name}`)
  return [0, 2, 4].map(i => parseInt(hex.slice(i, i + 2), 16)) as [number, number, number]
}

const luminance = (c: number[]) => {
  const [r, g, b] = c.map(v => v / 255).map(v => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}
const contrast = (a: number[], b: number[]) => {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05)
}

describe('one visual system', () => {
  it('colour literals live only in theme.ts, core/net.ts and styles.css', () => {
    const offenders = Object.entries(sources)
      .filter(([path]) => !path.endsWith('/theme.ts') && !path.endsWith('/core/net.ts'))
      .filter(([, text]) => /#[0-9a-fA-F]{3}\b|#[0-9a-fA-F]{6}\b|rgba?\(\s*\d|\[\s*\d{1,3},\s*\d{1,3},\s*\d{1,3}\s*[,\]]/.test(text))
      .map(([path]) => path)
    expect(Object.keys(sources).length).toBeGreaterThan(10)
    expect(offenders).toEqual([])
  })

  it('stylesheet takes every colour from a token', () => {
    expect(css).toContain(':root')
    const rules = css.replace(/:root\s*\{[^}]*\}/, '')
    expect(rules.match(/#[0-9a-fA-F]{3,8}\b|rgba?\(/g)).toBeNull()
  })

  it('text colours are readable on a projector (4.5:1)', () => {
    for (const fg of ['ink', 'ink-2', 'action', 'danger', 'ok', 'attention-ink'])
      for (const bg of ['paper', 'ground'])
        expect(contrast(token(fg), token(bg)), `--${fg} on --${bg}`).toBeGreaterThanOrEqual(4.5)
    expect(contrast(token('ink'), token('attention')), 'ink on amber').toBeGreaterThanOrEqual(4.5)
    expect(contrast(token('paper'), token('action')), 'white on blue').toBeGreaterThanOrEqual(4.5)
  })

  it('map colours match the page tokens', () => {
    expect(MAP.pending).toEqual(token('attention-ink'))
    expect(MAP.done).toEqual(token('ok'))
    expect(MAP.danger).toEqual(token('danger'))
  })

  it('white marker labels and road colours stand out', () => {
    for (const c of [MAP.pending, MAP.done, MAP.danger]) expect(contrast(MAP.onMarker, c)).toBeGreaterThanOrEqual(4.5)
    for (const [k, v] of Object.entries(LOS)) expect(contrast(v.color, MAP.ground), `LOS ${k}`).toBeGreaterThanOrEqual(2)
  })
})
