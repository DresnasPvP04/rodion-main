import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'

import type { ExtractionAttachment, Source } from '../types/api'
import { Answer } from './Answer'
import { ExtractionCard } from './ExtractionCard'

const source: Source = {
  marker: 'S1',
  chunk_id: 'c',
  title: 'Code de test',
  edition_year: 1999,
  article_number: '9001',
  article_title: null,
  location: 'article 9001, p. 2',
  excerpt: '',
}

test('a marker opens its source; an unknown one is not shown', async () => {
  const open = vi.fn()
  render(<Answer text="Vrai [S1], faux [S9]." sources={[source]} onOpenSource={open} />)
  expect(screen.getAllByRole('button')).toHaveLength(1)
  await userEvent.click(screen.getByRole('button', { name: /article 9001/ }))
  expect(open).toHaveBeenCalledWith(source)
})

test('hostile Markdown is inert', () => {
  const text = [
    '<img src=x onerror=alert(1)><script>alert(1)</script>',
    '![pixel](https://evil.test/?q=secret)',
    '[clic](javascript:alert(1))',
    '[site](https://exemple.test)',
  ].join('\n\n')
  const { container } = render(<Answer text={text} sources={[]} onOpenSource={() => {}} />)
  expect(container.querySelector('img, script, [onerror]')).toBeNull()
  expect(container.innerHTML).not.toContain('javascript:')
  expect(screen.getByRole('link', { name: 'site' })).toHaveAttribute(
    'rel',
    expect.stringContaining('noopener'),
  )
})

const extraction: ExtractionAttachment = {
  kind: 'extraction',
  extraction_id: 'e',
  filename: 'facture.pdf',
  data: {
    seller_name: null,
    seller_ice: null,
    seller_tax_id: null,
    seller_other_ids: null,
    buyer_name: 'Client fictif',
    buyer_ice: null,
    buyer_tax_id: null,
    invoice_number: 'F-1',
    invoice_date: '2001-02-03',
    currency: null,
    line_items: [
      { description: 'x', quantity: '1', unit_price: '10.00', amount_ht: '10.00', vat_rate: '33' },
    ],
    total_ht: '10.00',
    total_vat: null,
    total_ttc: '99.00',
  },
  issues: [
    { field: 'seller_name', code: 'missing_field', message: 'Vendeur absent.', severity: 'error' },
    { field: 'line_items[0].vat_rate', code: 'x', message: 'Taux inconnu.', severity: 'error' },
  ],
}

test('issues are listed and highlighted where they stand', () => {
  render(<ExtractionCard extraction={extraction} />)
  expect(screen.getByText('2 points à vérifier')).toBeInTheDocument()
  expect(screen.getByText('Vendeur absent.')).toBeInTheDocument()
  expect(screen.getByRole('cell', { name: '33 %' }).className).toContain('warn')
  expect(screen.getByRole('cell', { name: 'x' }).className).not.toContain('warn')
  expect(within(screen.getByText('Vendeur').parentElement!).getByText('Non lu')).toBeVisible()
})

test('an extraction whose file was deleted says so', () => {
  render(<ExtractionCard extraction={{ ...extraction, data: null, issues: [] }} />)
  expect(screen.getByText(/a été supprimé/)).toBeInTheDocument()
})
