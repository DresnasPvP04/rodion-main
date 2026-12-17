import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef, useState } from 'react'

import { api, ApiError, errorMessage } from '../api/client'
import { t } from '../i18n/fr'
import type { UploadAttachment } from '../types/api'
import { applyEvent, startTurn, type Turn } from './turn'

export interface SendError {
  message: string
  /** Given back to the composer, so that nothing typed is lost. */
  question: string
  attachments: UploadAttachment[]
}

/** Sends messages and follows the streamed answer. One turn at a time. */
export function useChat() {
  const queryClient = useQueryClient()
  const [turn, setTurn] = useState<Turn | null>(null)
  const [refused, setRefused] = useState<SendError | null>(null)
  // Why an answer failed, by message. The server only stores that it failed, so this lasts until
  // the page is reloaded.
  const [failures, setFailures] = useState<Record<string, string>>({})
  const controller = useRef<AbortController | null>(null)

  useEffect(() => () => controller.current?.abort(), [])

  const send = useCallback(
    async (conversationId: string, question: string, attachments: UploadAttachment[]) => {
      const abort = new AbortController()
      controller.current = abort
      setRefused(null)
      let current = startTurn(conversationId, question, attachments)
      setTurn(current)
      try {
        const ids = attachments.map((a) => a.file_id)
        for await (const event of api.send(conversationId, question, ids, abort.signal)) {
          current = applyEvent(current, event)
          setTurn(current)
        }
        if (!current.ended) throw new ApiError(0, 'interrupted', t.errors.interrupted)
        const failed = current.error
        if (failed) setFailures((known) => ({ ...known, [failed.messageId]: failed.message }))
      } catch (error) {
        if (error instanceof ApiError && error.status >= 400) {
          // Refused before anything was stored: limit reached, turn in progress, file missing.
          setRefused({ message: errorMessage(error), question, attachments })
        } else if (abort.signal.aborted) {
          // The server stores the partial answer just after it notices the disconnection.
          await new Promise((resolve) => setTimeout(resolve, 400))
        } else {
          setRefused({ message: t.errors.interrupted, question: '', attachments: [] })
        }
      }
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['conversation', conversationId] }),
        queryClient.invalidateQueries({ queryKey: ['conversations'] }),
      ])
      controller.current = null
      setTurn(null)
    },
    [queryClient],
  )

  const stop = useCallback(() => controller.current?.abort(), [])
  const dismiss = useCallback(() => setRefused(null), [])
  return { turn, refused, failures, send, stop, dismiss }
}
