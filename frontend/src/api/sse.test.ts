import { expect, test } from 'vitest'

import { readEvents } from './sse'

function stream(...chunks: (string | Uint8Array)[]) {
  const encoder = new TextEncoder()
  return new ReadableStream<Uint8Array>({
    start(controller) {
      for (const c of chunks) controller.enqueue(typeof c === 'string' ? encoder.encode(c) : c)
      controller.close()
    },
  })
}

async function collect(body: ReadableStream<Uint8Array>) {
  const events = []
  for await (const event of readEvents(body)) events.push(event)
  return events
}

test('events split anywhere are reassembled, comments are ignored', async () => {
  const events = await collect(
    stream(
      'event: de',
      'lta\ndata: {"a"',
      ':1}\n',
      '\n: keep-alive\n\nevent: end\r\ndata: x\r\n\r\n',
    ),
  )
  expect(events).toEqual([
    { event: 'delta', data: '{"a":1}' },
    { event: 'end', data: 'x' },
  ])
})

test('a character split between two chunks survives', async () => {
  const bytes = new TextEncoder().encode('data: été ضريبة\n\n')
  const cut = 7 // in the middle of "é"
  const events = await collect(stream(bytes.slice(0, cut), bytes.slice(cut)))
  expect(events).toEqual([{ event: 'message', data: 'été ضريبة' }])
})

test('an unfinished event is not delivered', async () => {
  expect(await collect(stream('event: delta\ndata: {"a":'))).toEqual([])
})
