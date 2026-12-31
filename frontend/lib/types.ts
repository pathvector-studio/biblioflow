export const WEBHOOK_EVENT_TYPES = [
  "paper.created",
  "paper.pdf_attached",
  "paper.indexed",
  "paper.trashed",
  "paper.restored",
  "paper.deleted",
  "import_job.finished",
] as const;
export type WebhookEventType = (typeof WEBHOOK_EVENT_TYPES)[number];

export interface Webhook {
  id: string;
  workspace_id: string;
  url_display: string;
  description: string;
  events: string[];
  enabled: boolean;
  disabled_reason: "failures" | null;
  consecutive_failures: number;
  last_delivery_at: string | null;
  last_delivery_ok: boolean | null;
  created_at: string;
  updated_at: string;
}

export interface WebhookWithSecret extends Webhook {
  secret: string;
}

export interface WebhookDelivery {
  id: string;
  event_id: string;
  event_type: string;
  attempt: number;
  host: string;
  status_code: number | null;
  outcome: "success" | "http_error" | "timeout" | "network_error" | "blocked";
  duration_ms: number;
  created_at: string;
}

export type PaperStatus = "unread" | "reading" | "read" | "wishlist";
export const PAPER_STATUSES: PaperStatus[] = ["unread", "reading", "read", "wishlist"];

export type PaperItemType = "paper" | "chapter" | "phdthesis" | "mastersthesis";
export type ItemType = PaperItemType | "book";
export const ITEM_TYPES: PaperItemType[] = ["paper", "chapter", "phdthesis", "mastersthesis"];

export type Role = "viewer" | "editor" | "owner";

export interface Author {
  family: string;
  given?: string | null;
}

export interface User {
  id: string;
  email: string;
  display_name: string;
  is_admin: boolean;
}

export interface SearchStatus {
  provider: "none" | "local" | "voyage" | "openai";
  model_state: "disabled" | "absent" | "loading" | "ready" | "unreachable";
  chunks_total: number;
  chunks_embedded: number;
  degraded: boolean;
}

export interface SearchHit {
  paper_id: string;
  workspace_id: string;
  title: string;
  year: number | null;
  citekey: string | null;
  chunk_id: string;
  page_number: number;
  section: string | null;
  snippet: string;
  score: number;
  matched: string[];
}

export interface OpenAccessStatus {
  enabled: boolean;
  problem: string | null;
}

export type OpenAccessReason =
  | "unknown_doi"
  | "not_open_access"
  | "lookup_failed"
  | "download_failed"
  | "blocked"
  | "too_large"
  | "invalid_pdf"
  | "timeout";

export interface OpenAccessResult {
  outcome: "attached" | "not_found" | "failed";
  reason: OpenAccessReason | null;
  attempts: number;
  source: { url: string; host_type: string | null; version: string | null; license: string | null } | null;
  paper: PaperDetail | null;
}

export interface MeResponse {
  user: User;
  auth_method: "session" | "pat";
  scopes: string[];
}

export interface Workspace {
  id: string;
  name: string;
  slug: string;
  kind: "personal" | "shared";
  role: Role;
}

export interface Member {
  user_id: string;
  email: string;
  display_name: string;
  role: Role;
}

export interface WorkspaceDetail extends Workspace {
  members: Member[];
}

export interface MyInvitation {
  id: string;
  workspace_name: string;
  role: Role;
  invited_by_name: string;
  expires_at: string;
}

export interface WorkspaceInvitation {
  id: string;
  email: string;
  role: Role;
  created_at: string;
  expires_at: string;
}

export type ExportFormat = "bibtex" | "ris" | "csljson";

export interface AutoExport {
  id: string;
  workspace_id: string;
  filename: string;
  format: ExportFormat;
  path: string;
  q: string | null;
  tag: string | null;
  collection_id: string | null;
  year: number | null;
  status: PaperStatus | null;
  paper_count: number | null;
  last_written_at: string | null;
  last_error: string | null;
  created_at: string;
}

export type RetractionNoticeKind = "retracted" | "concern" | "corrected";
export type RetractionStatus = "none" | RetractionNoticeKind;
export type RetractionCheckReason = "unknown_doi" | "lookup_failed" | "timeout";

export interface RetractionNotice {
  kind: RetractionNoticeKind;
  type: string | null;
  label: string | null;
  doi: string | null;
  date: string | null;
  source: string | null;
}

export interface WebSnapshot {
  id: string;
  url: string;
  final_url: string;
  title: string | null;
  content_type: string;
  size: number;
  sha256: string;
  captured_at: string;
}

export interface EpubAttachment {
  id: string;
  filename: string;
  title: string | null;
  authors: string[];
  isbn: string | null;
  size: number;
  sha256: string;
  uploaded_at: string;
}

export interface RetractionCheckResult {
  outcome: "checked" | "not_found" | "failed";
  status: RetractionStatus | null;
  notices: RetractionNotice[];
  checked_at: string | null;
  reason: RetractionCheckReason | null;
  paper: PaperDetail | null;
}

export interface PaperLight {
  id: string;
  identifier: string;
  citekey: string | null;
  title: string;
  authors: Author[];
  year: number | null;
  venue: string | null;
  tags: string[];
  status: PaperStatus;
  has_pdf: boolean;
  relative_file_path: string | null;
  item_type: ItemType;
  retraction_status: RetractionStatus | null;
  retraction_dismissed: boolean;
}

/** ゴミ箱の論文（`GET /papers/trash`） */
export interface TrashedPaper extends PaperLight {
  deleted_at: string;
  deleted_by_name: string | null;
}

/** 関連文献（`GET /papers/{id}/related`。リンクに向きはない） */
export interface RelatedPaper extends PaperLight {
  related_at: string;
}

export interface PaperDetail extends PaperLight {
  workspace_id: string;
  identifier_type: "arxiv" | "doi" | "internal" | "isbn";
  publisher: string | null;
  doi: string | null;
  arxiv_id: string | null;
  abstract: string | null;
  bibtex: string | null;
  notes_md: string;
  collection_ids: string[];
  page_count: number | null;
  retraction_checked_at: string | null;
  retraction_dismissed_at: string | null;
  retraction_notices: RetractionNotice[];
  updated_at: string;
}

export interface PaperPatch {
  title?: string;
  authors?: Author[];
  year?: number | null;
  venue?: string | null;
  publisher?: string | null;
  abstract?: string | null;
  status?: PaperStatus;
  item_type?: PaperItemType;
  citekey?: string;
  notes_md?: string;
  tags?: string[];
  collection_ids?: string[];
}

export interface LookupItem {
  identifier: string;
  identifier_type: "arxiv" | "doi" | "internal";
  title: string;
  authors: Author[];
  year: number | null;
  venue: string | null;
  item_type?: ItemType;
  bibtex: string;
}

export interface LookupResult {
  query: string;
  kind: "arxiv" | "doi" | "title";
  results: LookupItem[];
}

export interface BookLookupStatus {
  enabled: boolean;
  problem: string | null;
}

export interface BookLookupResult {
  outcome: "found" | "not_found" | "failed";
  reason: "lookup_failed" | "blocked" | "timeout" | null;
  isbn: string;
  book: {
    isbn: string;
    title: string;
    authors: Author[];
    year: number | null;
    publisher: string | null;
    source: "openlibrary";
  } | null;
}

export interface Tag {
  id: string;
  name: string;
  color: string | null;
  paper_count: number;
}

export interface Collection {
  id: string;
  workspace_id: string;
  name: string;
  parent_id: string | null;
  paper_count: number;
}

/** 保存した検索。条件の欄は GET /papers/light のクエリと同じ名前 */
export interface SavedSearch {
  id: string;
  workspace_id: string;
  name: string;
  q: string | null;
  tag: string | null;
  collection_id: string | null;
  year: number | null;
  status: PaperStatus | null;
  created_at: string;
}

export interface ApiToken {
  id: string;
  name: string;
  token_prefix: string;
  scopes: string[];
  expires_at: string | null;
  last_used_at: string | null;
  revoked_at: string | null;
  created_at: string;
}

export interface CreatedApiToken extends ApiToken {
  token: string;
}

export type AnnotationKind = "highlight" | "area" | "note" | "underline";

export interface Annotation {
  id: string;
  paper_id: string;
  user_id: string;
  user_display_name: string;
  kind: AnnotationKind;
  page_number: number;
  position: unknown;
  content_text: string | null;
  comment: string | null;
  color: string | null;
  created_at: string;
}

/** GET /papers/{id}/annotations/export */
export interface AnnotationExportPreview {
  markdown: string;
  count: number;
  length: number;
  already_in_notes: boolean;
}

export interface AnnotationDraft {
  kind: AnnotationKind;
  page_number: number;
  position: unknown;
  content_text: string | null;
  comment: string;
  color: string;
}

// ---- AI chat (backend/app/schemas/chat.py) ----
export interface ChatStatus {
  enabled: boolean;
  provider: string;
  model: string | null;
  vision_available: boolean;
  daily_requests_remaining: number | null;
}

/** PDF のポイント単位、原点は左下（y1 < y2）。width / height はそのページの大きさ */
export interface PdfBox {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  width: number;
  height: number;
}

export interface PaperChunks {
  paper_id: string;
  page_from: number;
  page_to: number;
  chunks: { id: string; chunk_index: number; page_number: number; section: string | null; text: string; bboxes: PdfBox[] }[];
}

export interface Citation {
  ref: number;
  chunk_id: string;
  paper_id: string;
  page_number: number;
  section: string | null;
  bboxes: PdfBox[];
  label: string;
  /** 論文のタイトル（サーバーが付ける。古い会話にはないことがある） */
  title?: string;
}

export interface ChatSource {
  ref: number;
  chunk_id: string;
  paper_id: string;
  title: string;
  page_number: number;
  section: string | null;
  bboxes: PdfBox[];
}

export type ChatMessageStatus = "complete" | "error" | "cancelled";

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  citations: Citation[];
  meta: Record<string, unknown> | null;
  status: ChatMessageStatus;
  created_at: string;
}

export interface Conversation {
  id: string;
  workspace_id: string;
  paper_id: string | null;
  title: string;
  created_at: string;
  updated_at: string;
}

export interface ConversationDetail extends Conversation {
  messages: ChatMessage[];
}

export interface ImportItemResult {
  ref: string;
  title: string;
  status: "new" | "matched" | "unreadable";
  identifier: string | null;
  matched_by: "existing" | "file" | null;
  reason: string | null;
}

export interface ImportFolder {
  slug: string;
  exists: boolean;
  files: { name: string; size: number; format: ImportSummary["format"] }[];
}

export interface ImportJob {
  id: string;
  workspace_id: string;
  source: string;
  status: "queued" | "running" | "done" | "failed";
  total: number;
  new: number;
  matched: number;
  unreadable: number;
  with_attachments: number;
  pdfs_processed: number;
  pdfs_attached: number;
  pdfs_failed: number;
  problems: { ref: string; reason: string; stage: "record" | "pdf" }[];
  error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface ImportSummary {
  format: "bibtex" | "ris" | "csljson" | "zotero_rdf";
  dry_run: boolean;
  total: number;
  new: number;
  matched: number;
  unreadable: number;
  with_attachments: number;
  tags_added: number;
  collections_created: number;
  collection_links: number;
  notes_added: number;
  problems: ImportItemResult[];
  items: ImportItemResult[];
  problems_truncated: boolean;
}

export interface UpdateStatus {
  enabled: boolean;
  current: string;
  latest: string | null;
  update_available: boolean;
  security: boolean;
  url: string | null;
  checked_at: string | null;
}

export type DuplicateReason = "doi" | "arxiv" | "file" | "title_year";

export interface DuplicatePaper {
  id: string;
  identifier: string;
  citekey: string | null;
  title: string;
  authors: Author[];
  year: number | null;
  venue: string | null;
  doi: string | null;
  arxiv_id: string | null;
  status: PaperStatus;
  has_pdf: boolean;
  file_sha256: string | null;
  page_count: number | null;
  tags: string[];
  annotation_count: number;
  notes_length: number;
  created_at: string;
}

export interface DuplicateGroup {
  reasons: DuplicateReason[];
  papers: DuplicatePaper[];
}

export interface DuplicateGroups {
  workspace_id: string;
  groups: DuplicateGroup[];
  truncated: boolean;
}

export interface MergeResult {
  paper: PaperDetail;
  merged_id: string;
  pdf: "none" | "kept_primary" | "moved_from_duplicate" | "discarded_duplicate";
  annotations_moved: number;
  annotations_discarded: number;
  conversations_moved: number;
}
