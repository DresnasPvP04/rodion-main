import { t } from '../i18n/fr'
import type { ExtractionAttachment, InvoiceData, InvoiceLine, Issue } from '../types/api'
import { Icon } from './Icon'

type Field = Exclude<keyof InvoiceData, 'line_items'>

const DETAILS: [Field, string][] = [
  ['invoice_number', t.invoice.number],
  ['invoice_date', t.invoice.date],
  ['seller_name', t.invoice.seller],
  ['buyer_name', t.invoice.buyer],
  ['seller_ice', `${t.invoice.ice} (${t.invoice.seller.toLowerCase()})`],
  ['buyer_ice', `${t.invoice.ice} (${t.invoice.buyer.toLowerCase()})`],
  ['seller_tax_id', `${t.invoice.taxId} (${t.invoice.seller.toLowerCase()})`],
  ['buyer_tax_id', `${t.invoice.taxId} (${t.invoice.buyer.toLowerCase()})`],
  ['seller_other_ids', t.invoice.otherIds],
  ['currency', t.invoice.currency],
]
const ALWAYS_SHOWN = new Set<Field>(['invoice_number', 'invoice_date', 'seller_name', 'buyer_name'])
const COLUMNS: [keyof InvoiceLine, string][] = [
  ['description', t.invoice.description],
  ['quantity', t.invoice.quantity],
  ['unit_price', t.invoice.unitPrice],
  ['amount_ht', t.invoice.amount],
  ['vat_rate', t.invoice.rate],
]
const TOTALS: [Field, string][] = [
  ['total_ht', t.invoice.totalHt],
  ['total_vat', t.invoice.totalVat],
  ['total_ttc', t.invoice.totalTtc],
]
const FLAGGED = 'bg-warn-wash text-warn'

/** Fields read on an invoice. Those named by an issue are highlighted where they stand. */
export function ExtractionCard({ extraction }: { extraction: ExtractionAttachment }) {
  const { data, issues, filename } = extraction
  const flagged = new Set(issues.map((issue) => issue.field))
  const mark = (field: string) => (flagged.has(field) ? FLAGGED : '')

  return (
    <section className="overflow-hidden rounded-lg border border-rule text-sm">
      <header className="flex flex-wrap items-baseline gap-x-3 border-b border-rule bg-shelf px-4 py-2.5">
        <h3 className="font-semibold">{t.invoice.title}</h3>
        <span className="min-w-0 truncate text-soft" dir="auto">
          {filename}
        </span>
      </header>
      {!data ? (
        <p className="px-4 py-3 text-soft">{t.invoice.deleted}</p>
      ) : (
        <>
          <Issues issues={issues} />
          <dl className="grid grid-cols-1 gap-x-6 px-4 py-3 sm:grid-cols-2">
            {DETAILS.filter(([field]) => data[field] || ALWAYS_SHOWN.has(field)).map(
              ([field, label]) => (
                <div key={field} className={`flex gap-2 rounded px-1.5 py-1 ${mark(field)}`}>
                  <dt className="w-28 shrink-0 text-soft sm:w-32">{label}</dt>
                  <dd className="min-w-0 [overflow-wrap:anywhere]" dir="auto">
                    {data[field] ?? <Missing />}
                  </dd>
                </div>
              ),
            )}
          </dl>
          <div className={`overflow-x-auto border-t border-rule ${mark('line_items')}`}>
            <table className="w-full border-collapse tabular-nums">
              <caption className="sr-only">{t.invoice.lines}</caption>
              <thead>
                <tr className="text-soft">
                  {COLUMNS.map(([column, label]) => (
                    <th
                      key={column}
                      scope="col"
                      className={`px-4 py-2 font-medium ${align(column)}`}
                    >
                      {label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.line_items.map((line, i) => (
                  <tr key={i} className="border-t border-rule">
                    {COLUMNS.map(([column]) => (
                      <td
                        key={column}
                        dir={column === 'description' ? 'auto' : undefined}
                        className={`px-4 py-2 ${align(column)} ${mark(`line_items[${i}].${column}`)}`}
                      >
                        {line[column] === null ? (
                          <Missing />
                        ) : column === 'vat_rate' ? (
                          `${line[column]} %`
                        ) : (
                          line[column]
                        )}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <dl className="flex flex-wrap justify-end gap-x-6 gap-y-1 border-t border-rule px-4 py-3 tabular-nums">
            {TOTALS.map(([field, label]) => (
              <div key={field} className={`flex gap-2 rounded px-1.5 py-1 ${mark(field)}`}>
                <dt className="text-soft">{label}</dt>
                <dd className="font-semibold">{data[field] ?? <Missing />}</dd>
              </div>
            ))}
          </dl>
          <p className="border-t border-rule px-4 py-3 text-soft">{t.invoice.confirm}</p>
        </>
      )}
    </section>
  )
}

function Issues({ issues }: { issues: Issue[] }) {
  if (!issues.length) {
    return (
      <p className="flex items-center gap-2 border-b border-rule px-4 py-2.5 text-ok">
        <Icon name="check" size={16} />
        {t.invoice.noIssue}
      </p>
    )
  }
  return (
    <div className="border-b border-warn-rule bg-warn-wash px-4 py-3 text-warn">
      <p className="flex items-center gap-2 font-semibold">
        <Icon name="warn" size={16} />
        {t.invoice.issues(issues.length)}
      </p>
      <ul className="mt-1.5 list-disc space-y-1 ps-6">
        {issues.map((issue, i) => (
          <li key={i} className="[overflow-wrap:anywhere]">
            {issue.message}
          </li>
        ))}
      </ul>
    </div>
  )
}

const Missing = () => <span className="italic text-soft">{t.invoice.missing}</span>
const align = (column: keyof InvoiceLine) => (column === 'description' ? 'text-start' : 'text-end')
