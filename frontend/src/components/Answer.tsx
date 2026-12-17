import { memo, useMemo, type ComponentProps } from 'react'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

import { t } from '../i18n/fr'
import type { Source } from '../types/api'
import { linkMarkers } from './markers'

interface Props {
  text: string
  sources: Source[]
  onOpenSource: (source: Source) => void
}

const PREFIX = '#source-'

/** Assistant text: Markdown without raw HTML or images, with [S1] markers turned into buttons. */
export const Answer = memo(function Answer({ text, sources, onOpenSource }: Props) {
  const components = useMemo(
    () => ({
      a: ({ href, children }: ComponentProps<'a'>) => {
        if (href?.startsWith(PREFIX)) {
          const marker = href.slice(PREFIX.length)
          const source = sources.find((s) => s.marker === marker)
          return source ? <Chip source={source} onOpen={onOpenSource} /> : null
        }
        return (
          <a href={href} target="_blank" rel="noopener noreferrer nofollow">
            {children}
          </a>
        )
      },
      table: ({ children }: ComponentProps<'table'>) => (
        <div className="table-scroll">
          <table>{children}</table>
        </div>
      ),
    }),
    [sources, onOpenSource],
  )
  return (
    <div className="answer" dir="auto">
      <Markdown
        remarkPlugins={[remarkGfm]}
        skipHtml
        // A remote image would send a request, and possibly data, to a third party.
        disallowedElements={['img']}
        components={components}
      >
        {linkMarkers(text, PREFIX)}
      </Markdown>
    </div>
  )
})

function Chip({ source, onOpen }: { source: Source; onOpen: (source: Source) => void }) {
  return (
    <button
      type="button"
      onClick={() => onOpen(source)}
      aria-label={t.sources.open(source.marker, source.location)}
      title={`${source.title} ${source.edition_year}, ${source.location}`}
      dir="ltr"
      className="mx-0.5 inline-flex h-5 min-w-5 -translate-y-px items-center justify-center rounded bg-brand-wash px-1 align-middle text-xs font-semibold text-brand hover:bg-brand hover:text-white"
    >
      {source.marker.slice(1)}
    </button>
  )
}
