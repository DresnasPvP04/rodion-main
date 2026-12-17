import type { Attachment, Message, Source, TurnEvent, UploadAttachment } from '../types/api'

/** The turn being streamed. Once it ends, the stored conversation replaces it. */
export interface Turn {
  conversationId: string
  /** The answer's id, once the server has accepted the question. */
  messageId: string | null
  question: string
  attachments: UploadAttachment[]
  text: string
  /** What the assistant is doing, while a tool runs. */
  activity: string | null
  sources: Source[]
  produced: Attachment[]
  /** Final event received. */
  ended: boolean
  error: { code: string; message: string; messageId: string } | null
}

/**
 * The stored messages that come before a turn. The server stores the question and a placeholder
 * for the answer as soon as a turn starts, so a refresh during the turn (the window is shown
 * again) already returns them. Beside the turn, the question would appear twice, above an empty
 * answer marked as interrupted.
 */
export function storedBefore(messages: Message[], turn: Turn | null): Message[] {
  if (!turn) return messages
  const answer = messages.findIndex((message) => message.id === turn.messageId)
  if (answer === -1) return messages
  return messages.slice(0, messages[answer - 1]?.role === 'user' ? answer - 1 : answer)
}

export function startTurn(
  conversationId: string,
  question: string,
  attachments: UploadAttachment[],
): Turn {
  return {
    conversationId,
    messageId: null,
    question,
    attachments,
    text: '',
    activity: null,
    sources: [],
    produced: [],
    ended: false,
    error: null,
  }
}

export function applyEvent(turn: Turn, { event, data }: TurnEvent): Turn {
  switch (event) {
    case 'message_start':
      return { ...turn, messageId: data.message_id }
    case 'delta':
      return { ...turn, text: turn.text + data.text, activity: null }
    case 'tool_start':
      // Text before a tool call was a remark, not the answer: the server drops it too.
      return { ...turn, text: '', activity: data.label }
    case 'tool_end':
      return { ...turn, activity: null }
    case 'sources':
      return { ...turn, sources: data.sources }
    case 'message_end':
      // Authoritative text: markers that resolve to nothing have been removed.
      return {
        ...turn,
        text: data.content,
        sources: data.citations,
        produced: data.attachments,
        activity: null,
        ended: true,
      }
    case 'error':
      return {
        ...turn,
        activity: null,
        ended: true,
        error: { code: data.code, message: data.message, messageId: data.message_id },
      }
    default:
      return turn
  }
}
