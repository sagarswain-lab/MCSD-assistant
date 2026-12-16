PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sha256 TEXT NOT NULL UNIQUE,
    filename TEXT NOT NULL,
    stored_path TEXT,
    lab_number INTEGER,
    title TEXT,
    doc_type TEXT NOT NULL DEFAULT 'docx',
    imported_at TEXT NOT NULL,
    blocks_count INTEGER NOT NULL DEFAULT 0,
    questions_count INTEGER NOT NULL DEFAULT 0,
    warnings_json TEXT NOT NULL DEFAULT '[]',
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS blocks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL,
    kind TEXT NOT NULL,
    style TEXT,
    section TEXT,
    text TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    UNIQUE(document_id, ordinal)
);

CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    lab_number INTEGER,
    section TEXT NOT NULL,
    question_number TEXT NOT NULL,
    question_key TEXT NOT NULL,
    question_label TEXT NOT NULL,
    question_type TEXT NOT NULL DEFAULT 'theory',
    language TEXT NOT NULL DEFAULT 'theory',
    difficulty TEXT NOT NULL DEFAULT 'medium',
    prompt TEXT NOT NULL,
    answer TEXT NOT NULL DEFAULT '',
    answer_kind TEXT NOT NULL DEFAULT 'theory',
    expected_output TEXT NOT NULL DEFAULT '',
    objective TEXT NOT NULL DEFAULT '',
    topics TEXT NOT NULL DEFAULT '',
    source_location TEXT NOT NULL DEFAULT '',
    is_official INTEGER NOT NULL DEFAULT 1,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    UNIQUE(document_id, question_key)
);

CREATE INDEX IF NOT EXISTS idx_questions_lab ON questions(lab_number);
CREATE INDEX IF NOT EXISTS idx_questions_section ON questions(section);
CREATE INDEX IF NOT EXISTS idx_questions_language ON questions(language);
CREATE INDEX IF NOT EXISTS idx_blocks_document ON blocks(document_id, ordinal);

CREATE VIRTUAL TABLE IF NOT EXISTS questions_fts USING fts5(
    prompt,
    answer,
    topics,
    content='questions',
    content_rowid='id',
    tokenize='unicode61 remove_diacritics 2'
);

CREATE VIRTUAL TABLE IF NOT EXISTS blocks_fts USING fts5(
    text,
    content='blocks',
    content_rowid='id',
    tokenize='unicode61 remove_diacritics 2'
);
