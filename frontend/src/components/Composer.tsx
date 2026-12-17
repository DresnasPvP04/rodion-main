import {
  useEffect,
  useRef,
  useState,
  type ChangeEvent,
  type FormEvent,
  type KeyboardEvent,
} from 'react'

import { api, errorMessage } from '../api/client'
import { t } from '../i18n/fr'
import type { UploadAttachment } from '../types/api'
import { Icon } from './Icon'

const MAX_BYTES = 10 * 1024 * 1024
const MAX_FILES = 5
const MAX_LENGTH = 8000

export interface Draft {
  text: string
  files: UploadAttachment[]
}

interface Props {
  /** A new object replaces what is typed: an example, or a message that was refused. */
  draft: Draft | null
  busy: boolean
  onSend: (text: string, files: UploadAttachment[]) => void
  onStop: () => void
}

export function Composer({ draft, busy, onSend, onStop }: Props) {
  const [text, setText] = useState('')
  const [files, setFiles] = useState<UploadAttachment[]>([])
  const [uploading, setUploading] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const [seenDraft, setSeenDraft] = useState<Draft | null>(null)
  const input = useRef<HTMLTextAreaElement>(null)
  const picker = useRef<HTMLInputElement>(null)

  if (draft !== seenDraft) {
    setSeenDraft(draft)
    if (draft) {
      setText(draft.text)
      setFiles(draft.files)
    }
  }

  useEffect(() => {
    if (draft) input.current?.focus()
  }, [draft])
  useEffect(() => {
    const element = input.current
    if (!element) return
    element.style.height = 'auto'
    element.style.height = `${Math.min(element.scrollHeight, 220)}px`
  }, [text])

  const canSend = !busy && uploading === 0 && (text.trim() !== '' || files.length > 0)
  const submit = (event?: FormEvent) => {
    event?.preventDefault()
    if (!canSend) return
    onSend(text.trim() || t.composer.fileOnly, files)
    setText('')
    setFiles([])
    setError(null)
  }
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      submit()
    }
  }
  const onPick = async (event: ChangeEvent<HTMLInputElement>) => {
    const picked = [...(event.target.files ?? [])]
    event.target.value = ''
    setError(null)
    if (files.length + picked.length > MAX_FILES) return setError(t.composer.tooMany)
    for (const file of picked) {
      if (file.size > MAX_BYTES) {
        setError(t.composer.tooBig(file.name))
        continue
      }
      setUploading((n) => n + 1)
      try {
        const { id: file_id, filename, mime_type } = await api.upload(file)
        setFiles((list) => [...list, { kind: 'upload', file_id, filename, mime_type }])
      } catch (failure) {
        setError(`${file.name} : ${errorMessage(failure)}`)
      } finally {
        setUploading((n) => n - 1)
      }
    }
  }
  const removeFile = (id: string) => {
    setFiles((list) => list.filter((f) => f.file_id !== id))
    api.deleteFile(id).catch(() => {})
  }

  return (
    <form onSubmit={submit} className="mx-auto w-full max-w-3xl px-4 sm:px-6">
      {error && (
        <p role="alert" className="mb-2 text-sm text-fail">
          {error}
        </p>
      )}
      <div className="rounded-xl border border-rule bg-page p-2 shadow-sm focus-within:border-brand focus-within:ring-2 focus-within:ring-brand/20">
        {(files.length > 0 || uploading > 0) && (
          <ul className="mb-1 flex flex-wrap gap-2 px-1 pt-1">
            {files.map((file) => (
              <li
                key={file.file_id}
                className="flex max-w-full items-center gap-1.5 rounded-md bg-shelf py-0.5 ps-2.5 text-sm"
              >
                <Icon name="file" size={16} />
                <span className="truncate">{file.filename}</span>
                <button
                  type="button"
                  className="icon-btn size-7"
                  aria-label={t.composer.removeFile(file.filename)}
                  onClick={() => removeFile(file.file_id)}
                >
                  <Icon name="close" size={14} />
                </button>
              </li>
            ))}
            {uploading > 0 && (
              <li role="status" className="px-2 py-1 text-sm text-soft">
                {t.composer.uploading}
              </li>
            )}
          </ul>
        )}
        <div className="flex items-end gap-1">
          <input
            ref={picker}
            type="file"
            hidden
            multiple
            accept="application/pdf,image/png,image/jpeg"
            onChange={onPick}
            data-testid="file-input"
          />
          <button
            type="button"
            className="icon-btn"
            aria-label={t.composer.attach}
            title={t.composer.attach}
            onClick={() => picker.current?.click()}
          >
            <Icon name="clip" />
          </button>
          <textarea
            ref={input}
            rows={1}
            dir="auto"
            value={text}
            maxLength={MAX_LENGTH}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={onKeyDown}
            aria-label={t.composer.label}
            placeholder={t.composer.placeholder}
            className="max-h-56 min-h-9 flex-1 resize-none bg-transparent px-1 py-1.5 leading-6 placeholder:text-soft focus:outline-none"
          />
          {busy ? (
            <button
              type="button"
              className="btn size-9 p-0"
              onClick={onStop}
              aria-label={t.composer.stop}
            >
              <Icon name="stop" />
            </button>
          ) : (
            <button
              type="submit"
              className="btn size-9 p-0"
              disabled={!canSend}
              aria-label={t.composer.send}
            >
              <Icon name="send" />
            </button>
          )}
        </div>
      </div>
    </form>
  )
}
