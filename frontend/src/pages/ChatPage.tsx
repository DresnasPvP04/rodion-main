import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useMatch, useNavigate } from 'react-router'

import { api, ApiError, errorMessage } from '../api/client'
import { Composer, type Draft } from '../components/Composer'
import { Icon } from '../components/Icon'
import { Sidebar } from '../components/Sidebar'
import { SourcePanel } from '../components/SourcePanel'
import { Thread } from '../components/Thread'
import { storedBefore } from '../hooks/turn'
import { useChat } from '../hooks/useChat'
import { useStored } from '../hooks/useStored'
import { t } from '../i18n/fr'
import type { Source, UploadAttachment } from '../types/api'

const isBoolean = (value: unknown): value is boolean => typeof value === 'boolean'

/** Serves "/" and "/c/:id": a new conversation keeps its stream when it gets its address. */
export function ChatPage() {
  const id = useMatch('/c/:id')?.params.id
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { turn, refused, failures, send, stop, dismiss } = useChat()
  const [menu, setMenu] = useState(false)
  const [collapsed, setCollapsed] = useStored('fiscal.sidebar.collapsed', false, isBoolean)
  const toggled = useRef(false)
  const [opened, setOpened] = useState<{ source: Source; conversation?: string } | null>(null)
  const [example, setExample] = useState<Draft | null>(null)
  const [creating, setCreating] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)

  const conversation = useQuery({
    queryKey: ['conversation', id],
    queryFn: () => api.conversation(id!),
    enabled: id !== undefined,
    retry: (count, error) => !(error instanceof ApiError && error.status === 404) && count < 2,
  })
  const current = turn && turn.conversationId === id ? turn : null
  const stored = useMemo(
    () => storedBefore(conversation.data?.messages ?? [], current),
    [conversation.data, current],
  )
  const source = opened && opened.conversation === id ? opened.source : null

  const openSource = useCallback(
    (value: Source) => setOpened({ source: value, conversation: id }),
    [id],
  )
  const closeSource = useCallback(() => setOpened(null), [])
  const closeMenu = useCallback(() => setMenu(false), [])
  const collapse = (value: boolean) => {
    toggled.current = true
    setCollapsed(value)
  }
  // The button that was pressed has just left the screen: the focus goes to its counterpart.
  useEffect(() => {
    if (!toggled.current) return
    toggled.current = false
    const buttons = document.querySelectorAll<HTMLElement>('[data-sidebar-toggle]')
    ;[...buttons].find((button) => button.offsetParent !== null)?.focus()
  }, [collapsed])
  const draft = useMemo<Draft | null>(
    () => (refused?.question ? { text: refused.question, files: refused.attachments } : example),
    [refused, example],
  )

  const submit = async (text: string, files: UploadAttachment[]) => {
    setCreateError(null)
    let target = id
    if (!target) {
      setCreating(true)
      try {
        const created = await api.createConversation()
        target = created.id
        queryClient.setQueryData(['conversation', target], { ...created, messages: [] })
        await navigate(`/c/${target}`)
      } catch (error) {
        setCreateError(errorMessage(error))
        setExample({ text, files })
        setCreating(false)
        return
      }
    }
    const sent = send(target, text, files)
    setCreating(false)
    await sent
  }

  const missing = conversation.error instanceof ApiError && conversation.error.status === 404
  const problem = refused?.message ?? createError
  const empty = !current && (!id || (conversation.data !== undefined && stored.length === 0))
  const title = (id && (conversation.data?.title || current?.question)) || t.sidebar.create

  useEffect(() => {
    document.title = id ? `${title} · ${t.app.name}` : t.app.name
  }, [id, title])

  return (
    <div className="flex h-full overflow-hidden">
      <Sidebar
        open={menu}
        onClose={closeMenu}
        collapsed={collapsed}
        onCollapse={() => collapse(true)}
      />
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center gap-2 border-b border-rule px-3 md:px-6">
          <button
            type="button"
            className="icon-btn md:hidden"
            aria-label={t.sidebar.open}
            onClick={() => setMenu(true)}
          >
            <Icon name="menu" />
          </button>
          {collapsed && (
            <button
              type="button"
              data-sidebar-toggle
              className="icon-btn hidden md:-ms-2 md:inline-flex"
              aria-label={t.sidebar.open}
              title={t.sidebar.open}
              onClick={() => collapse(false)}
            >
              <Icon name="panel" />
            </button>
          )}
          <h1 className="min-w-0 flex-1 truncate text-sm font-medium" dir="auto">
            {title}
          </h1>
          {id && (
            <Link
              to="/"
              className={`icon-btn ${collapsed ? '' : 'md:hidden'}`}
              aria-label={t.sidebar.create}
              title={t.sidebar.create}
            >
              <Icon name="plus" />
            </Link>
          )}
        </header>
        {/* Before the first message the composer is in the middle of the page, between the
            greeting and the suggestions; afterwards it is at the bottom, under the conversation.
            It is the same element in both layouts (the second child), so what is typed or
            attached stays when the layout changes. */}
        <main
          className={
            empty
              ? 'scroll-area flex flex-1 flex-col [scrollbar-gutter:stable]'
              : 'flex min-h-0 flex-1 flex-col'
          }
        >
          {empty ? (
            <Greeting key="greeting" />
          ) : (
            // The gutter is kept on this block and on the composer's so that the text and the
            // composer stay aligned whether or not a scrollbar is shown.
            <div
              key="thread"
              data-scroller
              className="scroll-area flex-1 [scrollbar-gutter:stable]"
            >
              {missing ? (
                <div className="p-8 text-center">
                  <p>{t.chat.notFound}</p>
                  <Link to="/" className="mt-2 inline-block text-brand underline">
                    {t.chat.back}
                  </Link>
                </div>
              ) : conversation.error ? (
                <div role="alert" className="p-8 text-center">
                  <p>{errorMessage(conversation.error)}</p>
                  <button
                    type="button"
                    className="btn-quiet mt-3"
                    onClick={() => conversation.refetch()}
                  >
                    {t.errors.retry}
                  </button>
                </div>
              ) : conversation.isPending && !current ? (
                <p role="status" className="p-8 text-center text-sm text-soft">
                  {t.chat.loading}
                </p>
              ) : (
                <Thread
                  key={id}
                  messages={stored}
                  turn={current}
                  failures={failures}
                  onOpenSource={openSource}
                  onRetry={submit}
                />
              )}
            </div>
          )}
          <div
            className={
              empty ? 'shrink-0' : 'shrink-0 overflow-y-hidden pt-2 [scrollbar-gutter:stable]'
            }
          >
            {problem && (
              <div className="mx-auto mb-2 w-full max-w-3xl px-4 sm:px-6">
                <div
                  role="alert"
                  className="flex items-center gap-2 rounded-md bg-fail-wash px-3 py-2 text-sm text-fail"
                >
                  <Icon name="warn" />
                  <span className="flex-1">{problem}</span>
                  <button
                    type="button"
                    className="icon-btn size-7 text-fail"
                    aria-label={t.errors.dismiss}
                    onClick={() => {
                      dismiss()
                      setCreateError(null)
                    }}
                  >
                    <Icon name="close" size={15} />
                  </button>
                </div>
              </div>
            )}
            <Composer
              draft={draft}
              busy={creating || turn !== null}
              onSend={submit}
              onStop={stop}
            />
          </div>
          {empty && <Suggestions onPick={(text) => setExample({ text, files: [] })} />}
        </main>
        <p className="shrink-0 px-4 pt-2 pb-3 text-center text-xs text-soft">{t.app.disclaimer}</p>
      </div>
      {source && <SourcePanel source={source} onClose={closeSource} />}
    </div>
  )
}

/** Above the composer on an empty conversation. Its top margin and the suggestions' bottom
    margin share the free height, which centres the three blocks; none is left when the window is
    too short, and the page area scrolls instead. */
function Greeting() {
  return (
    <div className="mx-auto mt-auto w-full max-w-3xl px-4 pt-10 pb-7 text-center sm:px-6">
      <h2 className="font-serif text-3xl font-semibold">{t.chat.heading}</h2>
      <p className="mx-auto mt-3 max-w-xl leading-7 text-soft">{t.chat.intro}</p>
    </div>
  )
}

function Suggestions({ onPick }: { onPick: (text: string) => void }) {
  return (
    <ul className="mx-auto mb-auto flex w-full max-w-3xl flex-col items-center gap-2 px-4 pt-5 pb-10 sm:px-6">
      {t.chat.examples.map((text) => (
        <li key={text} className="max-w-full">
          <button
            type="button"
            className="rounded-2xl border border-rule px-4 py-2 text-sm text-soft hover:border-brand hover:text-ink"
            onClick={() => onPick(text)}
          >
            {text}
          </button>
        </li>
      ))}
    </ul>
  )
}
