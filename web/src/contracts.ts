export interface Credentials {
  email: string
  password: string
}

export interface User {
  id: string
  email: string
  created_at: string
}

export interface TokenPair {
  access_token: string
  token_type: 'bearer'
  expires_in: number
  refresh_token: string
  refresh_expires_at: string
}

type DeletionState = 'active' | 'deleting'
export type ProcessingStatus = 'pending' | 'processing' | 'completed' | 'failed'

export interface KnowledgeBase {
  id: string
  name: string
  created_at: string
  updated_at: string
  deletion_state: DeletionState
}

export interface Doc {
  id: string
  knowledge_base_id: string
  filename: string
  content_type: 'application/pdf' | 'text/plain'
  file_size: number
  status: ProcessingStatus
  error_message: string | null
  deletion_state: DeletionState
  created_at: string
  updated_at: string
}

export type Scope =
  | { type: 'document'; document_id: string }
  | { type: 'knowledge_base'; knowledge_base_id: string }
  | { type: 'collection' }

export interface Conversation {
  id: string
  scope: Scope
  created_at: string
}

export interface Citation {
  chunk_id: string
  document_id: string
  knowledge_base_id: string
  filename: string
  page_number: number | null
  start_offset: number
  end_offset: number
  quote: string
  available: boolean
}

export interface Message {
  id: string
  position: number
  created_at: string
  role: 'user' | 'assistant'
  status: 'answered' | 'insufficient_evidence' | null
  text: string | null
  citations: Citation[]
}

export interface History extends Conversation {
  messages: Message[]
}

export interface Turn {
  question: Message
  answer: Message
}

export interface ResolvedCitation {
  available: boolean
  text: string | null
}
