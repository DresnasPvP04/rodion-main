import { useState, type FormEvent } from 'react'

import { api, errorMessage } from '../api/client'
import { t } from '../i18n/fr'
import { Icon } from './Icon'

type Rating = 'up' | 'down'

/** Green for "useful", red for "to correct": on hover, and for good once chosen. */
const TONE = {
  up: { idle: 'hover:text-ok', chosen: 'bg-ok/10 text-ok hover:bg-ok/15 hover:text-ok' },
  down: {
    idle: 'hover:text-fail',
    chosen: 'bg-fail-wash text-fail hover:bg-fail-wash hover:text-fail',
  },
}

export function Feedback({ messageId, initial }: { messageId: string; initial: Rating | null }) {
  const [rating, setRating] = useState(initial)
  const [asking, setAsking] = useState(false)
  const [comment, setComment] = useState('')
  const [notice, setNotice] = useState<string | null>(null)

  const save = async (value: Rating, text?: string) => {
    try {
      await api.feedback(messageId, value, text)
      setRating(value)
      return true
    } catch (error) {
      setNotice(errorMessage(error))
      return false
    }
  }
  const rate = async (value: Rating) => {
    setNotice(null)
    if (await save(value)) setAsking(true)
  }
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (rating && (await save(rating, comment.trim() || undefined))) {
      setAsking(false)
      setNotice(t.feedback.thanks)
    }
  }

  return (
    <>
      {(['up', 'down'] as const).map((value) => (
        <button
          key={value}
          type="button"
          className={`icon-btn ${TONE[value][rating === value ? 'chosen' : 'idle']}`}
          aria-label={t.feedback[value]}
          title={t.feedback[value]}
          aria-pressed={rating === value}
          onClick={() => rate(value)}
        >
          <Icon name={value} size={17} />
        </button>
      ))}
      {notice && (
        <span role="status" className="px-2 text-sm text-soft">
          {notice}
        </span>
      )}
      {asking && (
        <form onSubmit={submit} className="mt-1 flex w-full flex-wrap gap-2">
          <input
            className="field min-w-56 flex-1 text-sm"
            aria-label={t.feedback.comment}
            placeholder={t.feedback.comment}
            maxLength={2000}
            dir="auto"
            value={comment}
            onChange={(e) => setComment(e.target.value)}
          />
          <button type="submit" className="btn-quiet">
            {t.feedback.send}
          </button>
          <button type="button" className="btn-quiet" onClick={() => setAsking(false)}>
            {t.feedback.skip}
          </button>
        </form>
      )}
    </>
  )
}
