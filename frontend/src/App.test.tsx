import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, test, vi } from 'vitest'

import { App } from './App'
import { session } from './api/client'
import type { Message } from './types/api'

const conversation = { id: 'c1', title: 'Question', created_at: '', updated_at: '' }
const answer: Partial<Message> = {
  status: 'complete',
  citations: [],
  attachments: [],
  tools: [],
  feedback: null,
}
let messages: Partial<Message>[]
let onSend: () => Response

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })
const sse = (...events: [string, unknown][]) =>
  new Response(events.map(([e, d]) => `event: ${e}\ndata: ${JSON.stringify(d)}\n\n`).join(''))

beforeEach(() => {
  window.history.replaceState(null, '', '/')
  messages = []
  vi.stubGlobal('fetch', (url: string, init: RequestInit = {}) => {
    const path = url.replace('http://api.test', '')
    const method = init.method ?? 'GET'
    if (path === '/auth/me') {
      const valid = new Headers(init.headers).get('Authorization') === 'Bearer good'
      return Promise.resolve(
        valid
          ? json({ id: 'u', email: 'a@example.com', role: 'user' })
          : json({ error: { code: 'unauthorized', message: 'Connexion requise.' } }, 401),
      )
    }
    if (path === '/ready') return Promise.resolve(json({}))
    if (path === '/conversations' && method === 'POST')
      return Promise.resolve(json(conversation, 201))
    if (path === '/conversations')
      return Promise.resolve(json(messages.length ? [conversation] : []))
    if (path === '/conversations/c1/messages') return Promise.resolve(onSend())
    if (path === '/conversations/c1') return Promise.resolve(json({ ...conversation, messages }))
    throw new Error(`unexpected ${method} ${path}`)
  })
})

async function ask(text: string) {
  session.set('good')
  render(<App />)
  await userEvent.type(await screen.findByLabelText('Votre message'), `${text}{Enter}`)
}

test('the stored answer replaces the streamed one, without remarks made before a tool call', async () => {
  onSend = () => {
    messages = [
      { ...answer, id: 'm1', role: 'user', content: 'Combien ?' },
      { ...answer, id: 'm2', role: 'assistant', content: 'Réponse finale.' },
    ]
    return sse(
      ['message_start', { message_id: 'm2' }],
      ['delta', { text: 'Je calcule.' }],
      ['tool_start', { tool: 'calculate_vat', label: 'Calcul de la TVA…' }],
      ['tool_end', { tool: 'calculate_vat', status: 'ok' }],
      ['delta', { text: 'Réponse finale.' }],
      [
        'message_end',
        { message_id: 'm2', content: 'Réponse finale.', citations: [], attachments: [] },
      ],
    )
  }
  await ask('Combien ?')
  expect(await screen.findByRole('button', { name: 'Réponse utile' })).toBeInTheDocument()
  expect(screen.getAllByText('Réponse finale.')).toHaveLength(1)
  expect(screen.queryByText('Je calcule.')).not.toBeInTheDocument()
  expect(window.location.pathname).toBe('/c/c1')
})

test('when the daily limit refuses a message, the text is given back', async () => {
  const message = 'Vous avez atteint la limite de 100 messages par jour.'
  onSend = () => json({ error: { code: 'daily_limit_reached', message } }, 429)
  await ask('Ma question')
  expect(await screen.findByText(message)).toBeInTheDocument()
  expect(await screen.findByDisplayValue('Ma question')).toBeInTheDocument()
})

test('a connection lost mid-answer is reported', async () => {
  onSend = () => sse(['message_start', { message_id: 'm2' }], ['delta', { text: 'Début' }])
  await ask('Question')
  expect(await screen.findByText(/connexion a été coupée/)).toBeInTheDocument()
})

test('a failed answer keeps its reason and can be asked again', async () => {
  const reason = 'Le quota quotidien de test est épuisé.'
  const question: Partial<Message> = { ...answer, id: 'm1', role: 'user', content: 'Question' }
  onSend = () => {
    messages = [question, { ...answer, id: 'm2', role: 'assistant', content: '', status: 'error' }]
    return sse(
      ['message_start', { message_id: 'm2' }],
      ['error', { code: 'llm_quota_exhausted', message: reason, message_id: 'm2' }],
    )
  }
  await ask('Question')
  const retry = await screen.findByRole('button', { name: 'Reposer la question' })
  expect(screen.getAllByText(reason)).toHaveLength(1)
  expect(screen.getAllByText('Question', { selector: 'p' })).toHaveLength(1)

  onSend = () => {
    messages = [
      ...messages,
      question,
      { ...answer, id: 'm4', role: 'assistant', content: 'Voilà.' },
    ]
    return sse(
      ['message_start', { message_id: 'm4' }],
      ['message_end', { message_id: 'm4', content: 'Voilà.', citations: [], attachments: [] }],
    )
  }
  await userEvent.click(retry)
  expect(await screen.findByRole('button', { name: 'Réponse utile' })).toBeInTheDocument()
  expect(screen.getAllByText('Voilà.')).toHaveLength(1)
  // The earlier failure stays in the history, but only the last answer can be asked again.
  expect(screen.getByText(reason)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Reposer la question' })).not.toBeInTheDocument()
})

test('an expired session returns to the sign-in page', async () => {
  session.set('old')
  render(<App />)
  expect(await screen.findByText(/session a expiré/)).toBeInTheDocument()
  expect(session.token).toBeNull()
})
