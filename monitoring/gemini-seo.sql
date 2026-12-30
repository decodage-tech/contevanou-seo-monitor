CREATE TABLE IF NOT EXISTS gemini_seo_jobs (
  batch TEXT NOT NULL,
  handle TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('pending', 'running', 'review', 'held')),
  priority INTEGER NOT NULL,
  created_ms INTEGER NOT NULL,
  updated_ms INTEGER NOT NULL,
  available_ms INTEGER NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0,
  lease TEXT,
  reason TEXT,
  diagnosis TEXT,
  usage TEXT,
  PRIMARY KEY (batch, handle)
) WITHOUT ROWID;

CREATE INDEX IF NOT EXISTS gemini_seo_due
  ON gemini_seo_jobs (state, available_ms, priority, created_ms);

CREATE TABLE IF NOT EXISTS gemini_seo_gate (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  lease TEXT,
  lease_until_ms INTEGER NOT NULL DEFAULT 0,
  blocked_until_ms INTEGER NOT NULL DEFAULT 0,
  halted TEXT,
  period_end_ms INTEGER NOT NULL DEFAULT 0,
  requests INTEGER NOT NULL DEFAULT 0
);

INSERT OR IGNORE INTO gemini_seo_gate (id) VALUES (1);
