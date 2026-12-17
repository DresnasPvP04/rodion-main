import { act, renderHook } from '@testing-library/react'
import { beforeEach, expect, test } from 'vitest'

import { clampWidth } from '../components/Sidebar'
import { useStored } from './useStored'

const isNumber = (value: unknown): value is number => typeof value === 'number'

beforeEach(() => localStorage.clear())

test('a stored preference is read back, and written when it changes', () => {
  localStorage.setItem('k', '320')
  const { result } = renderHook(() => useStored('k', 288, isNumber))
  expect(result.current[0]).toBe(320)
  act(() => result.current[1](400))
  expect(result.current[0]).toBe(400)
  expect(localStorage.getItem('k')).toBe('400')
})

test('what is missing, unreadable or of the wrong kind gives the default', () => {
  expect(renderHook(() => useStored('absent', 288, isNumber)).result.current[0]).toBe(288)
  localStorage.setItem('k', '{not json')
  expect(renderHook(() => useStored('k', 288, isNumber)).result.current[0]).toBe(288)
  localStorage.setItem('k', '"wide"')
  expect(renderHook(() => useStored('k', 288, isNumber)).result.current[0]).toBe(288)
})

test('the list of conversations keeps a minimum and a maximum width', () => {
  expect(clampWidth(40)).toBe(220)
  expect(clampWidth(333.4)).toBe(333)
  expect(clampWidth(5000)).toBe(520)
})
