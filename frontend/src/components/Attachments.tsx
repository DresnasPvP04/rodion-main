import { useState } from 'react'

import { api, errorMessage } from '../api/client'
import { t } from '../i18n/fr'
import type { Attachment, ReportAttachment } from '../types/api'
import { ExtractionCard } from './ExtractionCard'
import { Icon } from './Icon'

export function Attachments({ items }: { items: Attachment[] }) {
  if (!items.length) return null
  return (
    <div className="mt-4 space-y-4">
      {items.map((item, i) =>
        item.kind === 'extraction' ? (
          <ExtractionCard key={item.extraction_id} extraction={item} />
        ) : item.kind === 'report' ? (
          <ReportCard key={item.file_id} report={item} />
        ) : (
          <FileTag key={`${item.file_id}-${i}`} name={item.filename} />
        ),
      )}
    </div>
  )
}

export function FileTag({ name }: { name: string }) {
  return (
    <span className="inline-flex max-w-full items-center gap-2 rounded-md border border-rule bg-page px-2.5 py-1 text-sm">
      <Icon name="file" size={16} />
      <span className="truncate" dir="auto">
        {name}
      </span>
    </span>
  )
}

function ReportCard({ report }: { report: ReportAttachment }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const download = async () => {
    setBusy(true)
    setError(null)
    try {
      await api.download(report.file_id, report.filename)
    } catch (failure) {
      setError(errorMessage(failure))
    }
    setBusy(false)
  }
  return (
    <section className="flex flex-wrap items-center gap-x-4 gap-y-3 rounded-lg border border-rule p-4">
      <span className="text-brand">
        <Icon name="file" size={26} />
      </span>
      <div className="min-w-0 flex-1">
        <h3 className="text-sm font-semibold">{t.report.title}</h3>
        <p className="truncate text-sm text-soft">{report.filename}</p>
        {error && (
          <p role="alert" className="text-sm text-fail">
            {error}
          </p>
        )}
      </div>
      <button type="button" className="btn" onClick={download} disabled={busy}>
        <Icon name="download" />
        {busy ? t.report.downloading : t.report.download}
      </button>
    </section>
  )
}
