import { describe, expect, it } from 'vitest'
import { actionName, plainText, ruleName, statusName, tierName } from '../src/core/words'

const KINDS = ['SIGNAL_RETIME', 'GREEN_CORRIDOR', 'DIVERSION', 'VMS_TEMPLATE', 'VMS_FREETEXT', 'SPEED_ADVISORY', 'VSL', 'LANE_CLOSURE', 'LANE_REVERSAL', 'DISPATCH_RECOMMEND']

describe('plain words for codes', () => {
  it('every action kind has a name without underscores', () => {
    for (const k of KINDS) {
      expect(actionName(k), k).not.toBe(k)
      expect(actionName(k), k).not.toContain('_')
    }
  })

  it('tiers, rules and incident states read as sentences', () => {
    expect(tierName('AUTO_NOTIFY')).toBe('runs by itself, you are told')
    expect(tierName('APPROVE')).toBe('needs your approval')
    expect(ruleName('R08')).toBe('school hours')
    expect(statusName('SUSPECTED')).toBe('not yet confirmed')
  })

  it('an unknown code is shown as it is', () => {
    expect(actionName('SOMETHING_NEW')).toBe('SOMETHING_NEW')
    expect(ruleName('R99')).toBe('R99')
  })

  it('codes inside a timeline sentence are replaced, ids are left alone', () => {
    expect(plainText('Guard checked: VMS_TEMPLATE=AUTO, DIVERSION=APPROVE (act-S02-vms)'))
      .toBe('Guard checked: Show a road sign message=runs by itself, Divert traffic=needs your approval (act-S02-vms)')
    expect(plainText('LLM mode AUTOMATIC')).toBe('LLM mode AUTOMATIC')
  })
})
