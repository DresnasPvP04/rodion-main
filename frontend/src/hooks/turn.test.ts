import { expect, test } from 'vitest'

import type { Message } from '../types/api'
import { applyEvent, startTurn, storedBefore } from './turn'

const message = (id: string, role: Message['role'], status: Message['status'] = 'complete') =>
  ({ id, role, status, content: id }) as Message

test('a refresh during a turn does not show its question and placeholder twice', () => {
  const earlier = [message('q1', 'user'), message('a1', 'assistant')]
  // What the server returns while the answer to q2 is being written.
  const stored = [...earlier, message('q2', 'user'), message('a2', 'assistant', 'stopped')]
  const waiting = startTurn('c', 'q2', [])
  const started = applyEvent(waiting, { event: 'message_start', data: { message_id: 'a2' } })

  expect(storedBefore(stored, started)).toEqual(earlier)
  expect(storedBefore(earlier, started)).toEqual(earlier)
  expect(storedBefore(stored, null)).toEqual(stored)
})
