-- StarRenewals voice: everything about calls. Policies' source of truth stays customers.db on the laptops.
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE contacts (
  mobile TEXT PRIMARY KEY,
  display_name TEXT NOT NULL DEFAULT '',
  preferred_language TEXT,
  language_source TEXT NOT NULL DEFAULT 'learned',
  streak_language TEXT,
  streak_count INTEGER NOT NULL DEFAULT 0,
  call_consent TEXT NOT NULL DEFAULT 'unknown',
  do_not_call INTEGER NOT NULL DEFAULT 0,
  dnc_reason TEXT NOT NULL DEFAULT '',
  dnc_at TEXT,
  wrong_number INTEGER NOT NULL DEFAULT 0,
  family_ok INTEGER NOT NULL DEFAULT 0,
  dad_says_paid_at TEXT,
  answered_morning INTEGER NOT NULL DEFAULT 0,
  answered_lunch INTEGER NOT NULL DEFAULT 0,
  answered_evening INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL
);

CREATE TABLE policies (
  policy_no TEXT PRIMARY KEY,
  mobile TEXT NOT NULL,
  name TEXT NOT NULL,
  product TEXT NOT NULL DEFAULT '',
  premium TEXT NOT NULL DEFAULT '',
  sum_insured TEXT NOT NULL DEFAULT '',
  cumulative_bonus TEXT NOT NULL DEFAULT '',
  addon_premium TEXT NOT NULL DEFAULT '',
  members TEXT NOT NULL DEFAULT '[]',
  to_date TEXT NOT NULL,
  renewed INTEGER NOT NULL DEFAULT 0,
  renewed_seen_at TEXT,
  cycle_attempts INTEGER NOT NULL DEFAULT 0,
  next_try_at TEXT,
  last_slot TEXT,
  batch_id TEXT,
  synced_at TEXT NOT NULL
);
CREATE INDEX policies_mobile ON policies(mobile);

CREATE TABLE batches (
  id TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  state TEXT NOT NULL,
  dad_approval TEXT NOT NULL,
  policy_nos TEXT NOT NULL,
  dad_excluded TEXT NOT NULL DEFAULT '{}',
  token TEXT UNIQUE,
  expires_at TEXT,
  decided_at TEXT,
  data_synced_at TEXT NOT NULL
);

CREATE TABLE calls (
  id TEXT PRIMARY KEY,
  batch_id TEXT,
  kind TEXT NOT NULL,
  mobile TEXT NOT NULL,
  policy_nos TEXT NOT NULL DEFAULT '[]',
  sarvam_attempt_id TEXT UNIQUE,
  dialled_number TEXT NOT NULL,
  placed_at TEXT NOT NULL,
  result_at TEXT,
  connected INTEGER,
  duration_sec INTEGER,
  disposition TEXT,
  language TEXT,
  summary TEXT,
  extracted TEXT,
  transcript TEXT,
  needs_review INTEGER NOT NULL DEFAULT 0,
  retry_of TEXT,
  slot TEXT,
  try_no INTEGER
);

CREATE TABLE promises (
  id TEXT PRIMARY KEY,
  policy_no TEXT NOT NULL,
  promised_date TEXT,
  after_expiry INTEGER NOT NULL DEFAULT 0,
  source TEXT NOT NULL,
  source_call_id TEXT,
  state TEXT NOT NULL DEFAULT 'open',
  created_at TEXT NOT NULL
);

CREATE TABLE todos (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  mobile TEXT,
  policy_no TEXT,
  detail TEXT NOT NULL,
  call_id TEXT,
  created_at TEXT NOT NULL,
  done_at TEXT
);
