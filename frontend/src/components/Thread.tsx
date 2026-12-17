import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'

import type { Turn } from '../hooks/turn'
import { t } from '../i18n/fr'
import type { Attachment, Message, Source, UploadAttachment } from '../types/api'
import { Answer } from './Answer'
import { Attachments, FileTag } from './Attachments'
import { Feedback } from './Feedback'
import { Icon } from './Icon'

interface Props {
  messages: Message[]
  turn: Turn | null
  /** Why an answer failed, by message, for the failures seen since the page was loaded. */
  failures: Record<string, string>
  onOpenSource: (source: Source) => void
  /** Asks a question again after its answer failed. */
  onRetry: (text: string, files: UploadAttachment[]) => void
}

/** Closer than this to the end, the view follows the answer as it grows. */
const FOLLOW_WITHIN = 120
/** Further than this from the end, a button offers to go back to it. */
const AWAY_BEYOND = 400

export function Thread({ messages, turn, failures, onOpenSource, onRetry }: Props) {
  const content = useRef<HTMLDivElement>(null)
  const follow = useRef(true)
  const [away, setAway] = useState(false)

  const toEnd = useCallback(() => {
    const area = scrollerOf(content.current)
    // Only this area moves. `scrollIntoView` would also scroll every ancestor that can.
    if (area) area.scrollTop = area.scrollHeight
  }, [])

  useEffect(() => {
    const area = scrollerOf(content.current)
    if (!area || !content.current) return
    const onScroll = () => {
      const distance = area.scrollHeight - area.scrollTop - area.clientHeight
      follow.current = distance < FOLLOW_WITHIN
      setAway(distance > AWAY_BEYOND)
    }
    area.addEventListener('scroll', onScroll, { passive: true })
    // The height also changes without a new message: fonts load, cards and tables settle.
    const observer =
      typeof ResizeObserver === 'undefined'
        ? null
        : new ResizeObserver(() => follow.current && toEnd())
    observer?.observe(content.current)
    return () => {
      area.removeEventListener('scroll', onScroll)
      observer?.disconnect()
    }
  }, [toEnd])

  const asking = turn?.question
  useLayoutEffect(() => {
    if (asking) follow.current = true
  }, [asking])
  // Before paint, so that a conversation opens at its end without a jump.
  useLayoutEffect(() => {
    if (follow.current) toEnd()
  }, [messages, turn, toEnd])

  const busy = turn !== null && !turn.ended
  const last = messages.at(-1)
  return (
    <div ref={content}>
      <div className="mx-auto w-full max-w-3xl space-y-8 px-4 py-8 sm:px-6">
        {messages.map((message, i) => {
          const asked = messages[i - 1]
          return message.role === 'user' ? (
            <Question key={message.id} text={message.content} attachments={message.attachments} />
          ) : (
            <Reply key={message.id}>
              <StoredAnswer
                message={message}
                reason={failures[message.id]}
                onOpenSource={onOpenSource}
                onRetry={
                  message === last && !turn && asked?.role === 'user'
                    ? () => onRetry(asked.content, uploads(asked.attachments))
                    : undefined
                }
              />
            </Reply>
          )
        })}
        {turn && (
          <>
            <Question text={turn.question} attachments={turn.attachments} />
            <Reply>
              {turn.text && (
                <Answer text={turn.text} sources={turn.sources} onOpenSource={onOpenSource} />
              )}
              {busy && (turn.activity !== null || !turn.text) && (
                <p className="mt-1 flex items-center gap-2.5 text-sm text-soft">
                  <span className="pulse size-2 rounded-full bg-brand" />
                  {turn.activity ?? t.chat.thinking}
                </p>
              )}
              {turn.error && <Failure live message={turn.error.message} />}
              <Attachments items={turn.produced} />
            </Reply>
          </>
        )}
        <p role="status" className="sr-only">
          {busy ? (turn.activity ?? t.chat.thinking) : ''}
        </p>
      </div>
      {/* No height of its own: the button floats over the end of the visible area. */}
      <div className="pointer-events-none sticky bottom-4 z-10 flex h-0 justify-center">
        {away && (
          <button
            type="button"
            className="pointer-events-auto flex size-9 -translate-y-full items-center justify-center rounded-full border border-rule bg-page text-soft shadow-md hover:bg-shelf hover:text-ink"
            aria-label={t.chat.toEnd}
            title={t.chat.toEnd}
            onClick={() => {
              follow.current = true
              toEnd()
            }}
          >
            <Icon name="arrowDown" />
          </button>
        )}
      </div>
    </div>
  )
}

/** The area that scrolls the conversation; the page marks it. */
const scrollerOf = (element: HTMLElement | null) =>
  element?.closest<HTMLElement>('[data-scroller]') ?? null

const uploads = (attachments: Attachment[]) =>
  attachments.filter((a): a is UploadAttachment => a.kind === 'upload')

function Question({ text, attachments }: { text: string; attachments: Attachment[] }) {
  return (
    <section aria-label={t.chat.you} className="flex flex-col items-end gap-2">
      <p
        dir="auto"
        className="max-w-[85%] rounded-lg bg-shelf px-4 py-2.5 leading-7 [overflow-wrap:anywhere] whitespace-pre-wrap"
      >
        {text}
      </p>
      {uploads(attachments).map((a) => (
        <FileTag key={a.file_id} name={a.filename} />
      ))}
    </section>
  )
}

function Reply({ children }: { children: ReactNode }) {
  return (
    <section aria-label={t.chat.assistant} className="min-w-0">
      {children}
    </section>
  )
}

interface StoredAnswerProps {
  message: Message
  /** Why it failed, when known. */
  reason: string | undefined
  onOpenSource: Props['onOpenSource']
  onRetry: (() => void) | undefined
}

function StoredAnswer({ message, reason, onOpenSource, onRetry }: StoredAnswerProps) {
  return (
    <>
      {message.content && (
        <Answer text={message.content} sources={message.citations} onOpenSource={onOpenSource} />
      )}
      {message.status === 'stopped' && (
        <p className="mt-2 text-sm text-soft italic">{t.chat.stopped}</p>
      )}
      {message.status === 'error' && (
        <Failure message={reason ?? t.chat.failed}>
          {onRetry && (
            <button
              type="button"
              className="btn-quiet border-fail/30 text-fail hover:bg-fail/10"
              onClick={onRetry}
            >
              {t.chat.retry}
            </button>
          )}
        </Failure>
      )}
      <SourceList sources={message.citations} onOpenSource={onOpenSource} />
      <Attachments items={message.attachments} />
      {message.content && (
        <div className="mt-2 flex flex-wrap items-center gap-1">
          <CopyButton text={message.content} />
          <Feedback messageId={message.id} initial={message.feedback} />
        </div>
      )}
    </>
  )
}

interface SourceListProps {
  sources: Source[]
  onOpenSource: Props['onOpenSource']
}

function SourceList({ sources, onOpenSource }: SourceListProps) {
  if (!sources.length) return null
  return (
    <div className="mt-4 border-t border-rule pt-3">
      <h3 className="text-xs font-semibold text-soft">{t.sources.list}</h3>
      <ol className="mt-1.5 space-y-1">
        {sources.map((source) => (
          <li key={source.marker}>
            <button
              type="button"
              onClick={() => onOpenSource(source)}
              className="flex w-full gap-2 rounded px-1 py-0.5 text-start text-sm hover:bg-shelf"
            >
              <span className="w-5 shrink-0 text-end font-semibold text-brand">
                {source.marker.slice(1)}
              </span>
              <span className="min-w-0 [overflow-wrap:anywhere]">
                {source.title}, {t.sources.edition(source.edition_year).toLowerCase()},{' '}
                {source.location}
                {source.article_title && (
                  <span className="text-soft"> · {source.article_title}</span>
                )}
              </span>
            </button>
          </li>
        ))}
      </ol>
    </div>
  )
}

interface FailureProps {
  message: string
  /** Announced by screen readers: only for a failure that has just happened. */
  live?: boolean
  children?: ReactNode
}

function Failure({ message, live, children }: FailureProps) {
  return (
    <div
      role={live ? 'alert' : undefined}
      className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-md bg-fail-wash px-3 py-2.5 text-sm text-fail"
    >
      <Icon name="warn" />
      <p className="min-w-0 flex-1 basis-48">{message}</p>
      {children}
    </div>
  )
}

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false)
  const copy = async () => {
    try {
      // Markers mean nothing outside the application.
      await navigator.clipboard.writeText(text.replace(/\s*\[S\d+\]/g, ''))
    } catch {
      return // refused by the browser: nothing was copied, so say nothing
    }
    setCopied(true)
    setTimeout(() => setCopied(false), 2000)
  }
  const label = copied ? t.chat.copied : t.chat.copy
  return (
    <button
      type="button"
      className={`icon-btn ${copied ? 'text-ok hover:text-ok' : ''}`}
      onClick={copy}
      aria-label={label}
      title={label}
    >
      <Icon name={copied ? 'check' : 'copy'} size={17} />
    </button>
  )
}
