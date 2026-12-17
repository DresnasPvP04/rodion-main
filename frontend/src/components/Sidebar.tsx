import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent,
} from 'react'
import { Link, NavLink, useMatch, useNavigate } from 'react-router'

import { api, errorMessage } from '../api/client'
import { useAuth } from '../hooks/useAuth'
import { useStored } from '../hooks/useStored'
import { t } from '../i18n/fr'
import type { Conversation } from '../types/api'
import { Icon } from './Icon'
import { Logo } from './Logo'

/** The list's width on a wide screen, in pixels. `index.css` holds the same bounds. */
const WIDTH = { min: 220, initial: 288, max: 520, step: 16 }
const isWidth = (value: unknown): value is number =>
  typeof value === 'number' && value >= WIDTH.min && value <= WIDTH.max
export const clampWidth = (value: number) =>
  Math.round(Math.min(Math.max(value, WIDTH.min), WIDTH.max))

interface Props {
  /** On a narrow screen the list is a drawer: is it shown? */
  open: boolean
  onClose: () => void
  /** On a wide screen the list sits beside the conversation: is it put away? */
  collapsed: boolean
  onCollapse: () => void
}

export function Sidebar({ open, onClose, collapsed, onCollapse }: Props) {
  const { user, logout } = useAuth()
  const { data, error } = useQuery({ queryKey: ['conversations'], queryFn: api.conversations })
  const [deleting, setDeleting] = useState<Conversation | null>(null)
  const [width, setWidth] = useStored('fiscal.sidebar.width', WIDTH.initial, isWidth)
  const nav = useRef<HTMLElement>(null)
  const closeButton = useRef<HTMLButtonElement>(null)
  /** The width under the pointer while the edge is dragged; kept only when the drag ends. */
  const dragged = useRef<number | null>(null)

  // Written to the element itself (the content security policy forbids style attributes), and
  // directly while dragging, so that the list of conversations is not rendered at every move.
  const show = (value: number) => nav.current?.style.setProperty('--sidebar-width', `${value}px`)
  useLayoutEffect(() => {
    nav.current?.style.setProperty('--sidebar-width', `${width}px`)
  }, [width])

  const startDrag = (event: PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return
    event.preventDefault() // no text selection while dragging
    event.currentTarget.setPointerCapture(event.pointerId)
    event.currentTarget.focus()
  }
  const drag = (event: PointerEvent<HTMLDivElement>) => {
    if (!nav.current || !event.currentTarget.hasPointerCapture(event.pointerId)) return
    const box = nav.current.getBoundingClientRect()
    const rtl = getComputedStyle(nav.current).direction === 'rtl'
    dragged.current = clampWidth(rtl ? box.right - event.clientX : event.clientX - box.left)
    show(dragged.current)
  }
  const endDrag = () => {
    if (dragged.current !== null) setWidth(dragged.current)
    dragged.current = null
  }
  const onHandleKey = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    const rtl = getComputedStyle(event.currentTarget).direction === 'rtl'
    const wider = rtl ? 'ArrowLeft' : 'ArrowRight'
    const narrower = rtl ? 'ArrowRight' : 'ArrowLeft'
    const next =
      event.key === wider
        ? width + WIDTH.step
        : event.key === narrower
          ? width - WIDTH.step
          : event.key === 'Home'
            ? WIDTH.min
            : event.key === 'End'
              ? WIDTH.max
              : null
    if (next === null) return
    event.preventDefault()
    setWidth(clampWidth(next))
  }

  // On narrow screens the list is a drawer: it takes the focus, and Escape closes it.
  useEffect(() => {
    if (!open) return
    const previous = document.activeElement
    closeButton.current?.focus()
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('keydown', onKey)
      if (previous instanceof HTMLElement) previous.focus()
    }
  }, [open, onClose])

  return (
    <>
      {open && <div className="fixed inset-0 z-10 bg-ink/30 md:hidden" onClick={onClose} />}
      <nav
        ref={nav}
        aria-label={t.sidebar.title}
        data-open={open}
        className={`sidebar slide fixed inset-y-0 start-0 z-20 flex shrink-0 max-md:w-72 max-md:max-w-[85vw] flex-col border-e border-rule bg-page md:visible md:relative md:translate-x-0 md:transition-none ${open ? 'translate-x-0 shadow-xl md:shadow-none' : 'invisible -translate-x-full rtl:translate-x-full'} ${collapsed ? 'md:hidden' : ''}`}
      >
        <div className="flex items-center justify-between px-4 pt-4 pb-2">
          <span className="flex min-w-0 items-center gap-2.5 font-semibold">
            <Logo />
            <span className="truncate">{t.app.name}</span>
          </span>
          <button
            ref={closeButton}
            type="button"
            className="icon-btn md:hidden"
            aria-label={t.sidebar.close}
            onClick={onClose}
          >
            <Icon name="close" />
          </button>
          <button
            type="button"
            data-sidebar-toggle
            className="icon-btn hidden md:inline-flex"
            aria-label={t.sidebar.close}
            title={t.sidebar.close}
            onClick={onCollapse}
          >
            <Icon name="panel" />
          </button>
        </div>
        <Link
          to="/"
          onClick={onClose}
          className="mx-3 my-2 flex items-center justify-center gap-2 rounded-xl bg-brand px-3 py-2.5 text-sm font-medium text-white hover:bg-brand-deep"
        >
          <Icon name="plus" />
          {t.sidebar.create}
        </Link>
        <ul className="scroll-area flex-1 space-y-0.5 px-3 py-2">
          {error && <li className="px-2 text-sm text-fail">{errorMessage(error)}</li>}
          {data?.length === 0 && <li className="px-2 text-sm text-soft">{t.sidebar.empty}</li>}
          {data?.map((conversation) => (
            <Item
              key={conversation.id}
              conversation={conversation}
              onOpen={onClose}
              onDelete={() => setDeleting(conversation)}
            />
          ))}
        </ul>
        <div className="flex items-center gap-2 border-t border-rule px-4 py-3">
          <span className="min-w-0 flex-1 truncate text-sm text-soft" title={user?.email}>
            {user?.email}
          </span>
          <button
            type="button"
            className="icon-btn text-fail hover:bg-fail-wash hover:text-fail"
            onClick={logout}
            aria-label={t.auth.signOut}
            title={t.auth.signOut}
          >
            <Icon name="exit" />
          </button>
        </div>
        {/* The edge, to drag (or to move with the arrow keys) on a wide screen. */}
        <div
          role="separator"
          aria-orientation="vertical"
          aria-label={t.sidebar.resize}
          aria-valuemin={WIDTH.min}
          aria-valuemax={WIDTH.max}
          aria-valuenow={width}
          tabIndex={0}
          className="absolute inset-y-0 -end-1 hidden w-2 cursor-col-resize touch-none hover:bg-brand/15 active:bg-brand/25 md:block"
          onPointerDown={startDrag}
          onPointerMove={drag}
          onPointerUp={endDrag}
          onLostPointerCapture={endDrag}
          onDoubleClick={() => setWidth(WIDTH.initial)}
          onKeyDown={onHandleKey}
        />
      </nav>
      {deleting && <DeleteDialog conversation={deleting} onClose={() => setDeleting(null)} />}
    </>
  )
}

interface ItemProps {
  conversation: Conversation
  onOpen: () => void
  onDelete: () => void
}

function Item({ conversation, onOpen, onDelete }: ItemProps) {
  const queryClient = useQueryClient()
  const [title, setTitle] = useState<string | null>(null)
  const rename = useMutation({
    mutationFn: (value: string) => api.renameConversation(conversation.id, value),
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: ['conversations'] }),
        queryClient.invalidateQueries({ queryKey: ['conversation', conversation.id] }),
      ]),
  })
  const name = conversation.title || t.sidebar.untitled

  if (title !== null) {
    const submit = (event: FormEvent) => {
      event.preventDefault()
      const value = title.trim()
      if (value && value !== conversation.title) rename.mutate(value)
      setTitle(null)
    }
    return (
      <li>
        <form onSubmit={submit}>
          <input
            autoFocus
            className="field py-1.5 md:text-sm"
            aria-label={t.sidebar.renameLabel}
            maxLength={200}
            dir="auto"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            onBlur={submit}
            onKeyDown={(e) => e.key === 'Escape' && setTitle(null)}
          />
        </form>
      </li>
    )
  }
  return (
    <li className="group flex items-center rounded-md hover:bg-shelf has-[a[aria-current=page]]:bg-brand-wash">
      <NavLink
        to={`/c/${conversation.id}`}
        onClick={onOpen}
        dir="auto"
        className="min-w-0 flex-1 truncate rounded-md px-2.5 py-2 text-sm aria-[current=page]:font-medium"
      >
        {name}
      </NavLink>
      {/* With a mouse the actions appear on hover or focus, and the title has the whole width.
          A touch screen has no hover, so they stay visible there. */}
      <span className="flex pe-1 group-focus-within:flex group-hover:flex [@media(hover:hover)]:hidden">
        <button
          type="button"
          className="icon-btn size-7"
          aria-label={`${t.sidebar.rename} : ${name}`}
          onClick={() => setTitle(conversation.title)}
        >
          <Icon name="edit" size={15} />
        </button>
        <button
          type="button"
          className="icon-btn size-7 hover:bg-fail-wash hover:text-fail"
          aria-label={`${t.sidebar.remove} : ${name}`}
          onClick={onDelete}
        >
          <Icon name="trash" size={15} />
        </button>
      </span>
    </li>
  )
}

interface DeleteDialogProps {
  conversation: Conversation
  onClose: () => void
}

function DeleteDialog({ conversation, onClose }: DeleteDialogProps) {
  const dialog = useRef<HTMLDialogElement>(null)
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const shown = useMatch('/c/:id')?.params.id
  const remove = useMutation({
    mutationFn: () => api.deleteConversation(conversation.id),
    onSuccess: async () => {
      if (shown === conversation.id) await navigate('/')
      queryClient.removeQueries({ queryKey: ['conversation', conversation.id] })
      await queryClient.invalidateQueries({ queryKey: ['conversations'] })
      onClose()
    },
  })
  useEffect(() => {
    dialog.current?.showModal()
  }, [])

  return (
    <dialog
      ref={dialog}
      onClose={onClose}
      aria-labelledby="delete-title"
      className="m-auto w-[min(26rem,calc(100vw-2rem))] rounded-lg bg-page p-5 text-ink backdrop:bg-ink/40"
    >
      <h2 id="delete-title" className="font-semibold">
        {t.sidebar.confirmTitle}
      </h2>
      <p className="mt-1 truncate text-sm" dir="auto">
        {conversation.title}
      </p>
      <p className="mt-2 text-sm text-soft">{t.sidebar.confirmText}</p>
      {remove.error && (
        <p role="alert" className="mt-2 text-sm text-fail">
          {errorMessage(remove.error)}
        </p>
      )}
      <div className="mt-5 flex justify-end gap-2">
        <button type="button" className="btn-quiet" onClick={() => dialog.current?.close()}>
          {t.sidebar.cancel}
        </button>
        <button
          type="button"
          className="btn bg-fail hover:bg-fail/90"
          disabled={remove.isPending}
          onClick={() => remove.mutate()}
        >
          {t.sidebar.remove}
        </button>
      </div>
    </dialog>
  )
}
