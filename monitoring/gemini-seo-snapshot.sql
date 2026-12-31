CREATE TABLE IF NOT EXISTS gemini_seo_public_evidence (
  batch TEXT NOT NULL,
  handle TEXT NOT NULL,
  captured_ms INTEGER NOT NULL,
  evidence TEXT NOT NULL CHECK (json_valid(evidence)),
  PRIMARY KEY (batch, handle),
  FOREIGN KEY (batch, handle) REFERENCES gemini_seo_jobs (batch, handle) ON DELETE CASCADE
) WITHOUT ROWID;

CREATE INDEX IF NOT EXISTS gemini_seo_evidence_fresh
  ON gemini_seo_public_evidence (handle, captured_ms DESC);

CREATE INDEX IF NOT EXISTS gemini_seo_jobs_handle ON gemini_seo_jobs (handle);

CREATE TABLE IF NOT EXISTS gemini_seo_selection (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  day TEXT NOT NULL
);
