export interface User {
  id: string
  email: string
  role: string
}

export interface Conversation {
  id: string
  title: string
  created_at: string
  updated_at: string
}

/** A passage the assistant cites or has just retrieved. */
export interface Source {
  marker: string
  chunk_id: string
  title: string
  edition_year: number
  article_number: string | null
  article_title: string | null
  location: string
  excerpt: string
}

/** The full passage behind a citation. */
export interface Passage {
  chunk_id: string
  title: string
  edition_year: number
  article_number: string | null
  article_title: string | null
  article_label: string | null
  location: string
  hierarchy: string[]
  context: string | null
  text: string
  footnotes: string[]
  page_start: number
  page_end: number
  source_url: string | null
}

export interface UploadAttachment {
  kind: 'upload'
  file_id: string
  filename: string
  mime_type: string
}

export interface ReportAttachment {
  kind: 'report'
  file_id: string
  filename: string
}

export interface InvoiceLine {
  description: string | null
  quantity: string | null
  unit_price: string | null
  amount_ht: string | null
  vat_rate: string | null
}

export interface InvoiceData {
  seller_name: string | null
  seller_ice: string | null
  seller_tax_id: string | null
  seller_other_ids: string | null
  buyer_name: string | null
  buyer_ice: string | null
  buyer_tax_id: string | null
  invoice_number: string | null
  invoice_date: string | null
  currency: string | null
  line_items: InvoiceLine[]
  total_ht: string | null
  total_vat: string | null
  total_ttc: string | null
}

export interface Issue {
  field: string
  code: string
  message: string
  severity: 'error' | 'warning'
}

export interface ExtractionAttachment {
  kind: 'extraction'
  extraction_id: string
  filename: string
  /** null once the file has been deleted */
  data: InvoiceData | null
  issues: Issue[]
}

export type Attachment = UploadAttachment | ReportAttachment | ExtractionAttachment

export interface Message {
  id: string
  role: 'user' | 'assistant'
  content: string
  citations: Source[]
  attachments: Attachment[]
  status: 'complete' | 'error' | 'stopped'
  created_at: string
  tools: string[]
  feedback: 'up' | 'down' | null
}

export interface ConversationDetail extends Conversation {
  messages: Message[]
}

export interface UploadedFile {
  id: string
  filename: string
  mime_type: string
  size_bytes: number
}

export type TurnEvent =
  | { event: 'message_start'; data: { message_id: string } }
  | { event: 'delta'; data: { text: string } }
  | { event: 'tool_start'; data: { tool: string; label: string } }
  | { event: 'tool_end'; data: { tool: string; status: 'ok' | 'error' } }
  | { event: 'sources'; data: { sources: Source[] } }
  | {
      event: 'message_end'
      data: {
        message_id: string
        content: string
        citations: Source[]
        attachments: Attachment[]
      }
    }
  | { event: 'error'; data: { code: string; message: string; message_id: string } }
