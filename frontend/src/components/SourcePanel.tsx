import { useQuery } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'

import { api, errorMessage } from '../api/client'
import { t } from '../i18n/fr'
import type { Source } from '../types/api'
import { Icon } from './Icon'

/** The cited passage, beside the conversation on wide screens and over it on narrow ones. */
export function SourcePanel({ source, onClose }: { source: Source; onClose: () => void }) {
  const closeButton = useRef<HTMLButtonElement>(null)
  const { data, error, isPending } = useQuery({
    queryKey: ['source', source.chunk_id],
    queryFn: () => api.source(source.chunk_id),
    staleTime: Infinity,
  })

  useEffect(() => {
    const previous = document.activeElement
    closeButton.current?.focus()
    return () => {
      if (previous instanceof HTMLElement) previous.focus()
    }
  }, [source.chunk_id])

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const title = data?.article_number
    ? `Article ${data.article_number}`
    : (data?.article_label ?? data?.hierarchy.at(-1))
  return (
    <>
      <div className="fixed inset-0 z-30 bg-ink/30 xl:hidden" onClick={onClose} />
      <aside
        aria-label={t.sources.panel}
        className="fixed inset-y-0 end-0 z-30 flex w-full flex-col border-rule bg-shelf shadow-xl sm:w-[27rem] sm:border-s xl:static xl:z-auto xl:shrink-0 xl:shadow-none"
      >
        <header className="flex items-center justify-between border-b border-rule px-5 py-3">
          <h2 className="text-sm font-semibold">{t.sources.panel}</h2>
          <button
            ref={closeButton}
            type="button"
            className="icon-btn"
            onClick={onClose}
            aria-label={t.sources.close}
          >
            <Icon name="close" />
          </button>
        </header>
        <div className="scroll-area flex-1 px-5 py-5">
          {isPending && <p className="text-sm text-soft">{t.sources.loading}</p>}
          {error && (
            <p role="alert" className="text-sm text-fail">
              {errorMessage(error)}
            </p>
          )}
          {data && (
            <article lang="fr">
              <p className="text-sm text-soft">
                {data.title} · {t.sources.edition(data.edition_year)} ·{' '}
                {t.sources.pages(data.page_start, data.page_end)}
              </p>
              <h3 className="mt-2 font-serif text-xl font-semibold">{title}</h3>
              {data.article_title && <p className="font-serif">{data.article_title}</p>}
              {data.hierarchy.length > 0 && (
                <p className="mt-2 text-xs leading-5 text-soft">{data.hierarchy.join(' › ')}</p>
              )}
              {data.context && (
                <details className="mt-4 text-sm">
                  <summary className="cursor-pointer text-brand underline underline-offset-2">
                    {t.sources.context}
                  </summary>
                  <PassageText text={data.context} />
                </details>
              )}
              <PassageText text={data.text} />
              {data.footnotes.length > 0 && (
                <section className="mt-6 border-t border-rule pt-3">
                  <h4 className="text-xs font-semibold text-soft">{t.sources.footnotes}</h4>
                  <ul className="mt-2 space-y-1 text-xs leading-5 text-soft">
                    {data.footnotes.map((note) => (
                      <li key={note}>{note}</li>
                    ))}
                  </ul>
                </section>
              )}
              {data.source_url && (
                <a
                  className="mt-6 inline-block text-sm text-brand underline underline-offset-2"
                  href={`${data.source_url}#page=${data.page_start}`}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  {t.sources.original}
                </a>
              )}
            </article>
          )}
        </div>
      </aside>
    </>
  )
}

/** Paragraphs are separated by blank lines; table rows are stored as "| a | b |". */
function PassageText({ text }: { text: string }) {
  return (
    <div className="mt-4 space-y-3 font-serif text-[0.95rem] leading-7">
      {text.split('\n\n').map((block, i) =>
        block.startsWith('| ') ? (
          <div key={i} className="overflow-x-auto">
            <table className="w-full border-collapse font-sans text-xs leading-5">
              <tbody>
                {block.split('\n').map((row, r) => (
                  <tr key={r}>
                    {row
                      .replace(/^\| | \|$/g, '')
                      .split(' | ')
                      .map((cell, c) => (
                        <td key={c} className="border border-rule bg-page px-2 py-1 align-top">
                          {cell}
                        </td>
                      ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p key={i} className="whitespace-pre-line">
            {block}
          </p>
        ),
      )}
    </div>
  )
}
