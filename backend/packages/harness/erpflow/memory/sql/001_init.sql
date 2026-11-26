-- Memory V2 schema (PostgreSQL 15+).
-- {{schema}} is replaced by PostgresMemoryRepository.ensure_schema().
-- No Chinese parser extension is required: search_terms is written by Python jieba.

CREATE SCHEMA IF NOT EXISTS {{schema}};

-- Optional fuzzy matching. Ignore failure: the main path does not need it.
DO $$
BEGIN
    CREATE EXTENSION IF NOT EXISTS pg_trgm;
EXCEPTION WHEN OTHERS THEN
    RAISE NOTICE 'pg_trgm unavailable: %', SQLERRM;
END $$;

CREATE TABLE IF NOT EXISTS {{schema}}.memory_items (
    id               TEXT PRIMARY KEY,
    user_id          TEXT NOT NULL,
    type             TEXT NOT NULL
                     CHECK (type IN ('semantic', 'episodic', 'procedural')),
    key              TEXT NOT NULL DEFAULT '',
    subject          TEXT NOT NULL DEFAULT '',
    category         TEXT NOT NULL DEFAULT '',
    content          TEXT NOT NULL,
    summary          TEXT NOT NULL DEFAULT '',
    tags             TEXT[] NOT NULL DEFAULT '{}',
    source           JSONB NOT NULL DEFAULT '{}'::jsonb,
    confidence       REAL NOT NULL DEFAULT 0.6,
    pinned           BOOLEAN NOT NULL DEFAULT FALSE,
    evidence         TEXT NOT NULL DEFAULT '',
    valid_from       TIMESTAMPTZ NOT NULL DEFAULT now(),
    invalidated_at   TIMESTAMPTZ,
    supersedes       TEXT,
    ttl_days         INTEGER,
    access_count     INTEGER NOT NULL DEFAULT 0,
    last_accessed_at TIMESTAMPTZ,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    search_terms     TEXT NOT NULL DEFAULT '',
    search_vector    TSVECTOR GENERATED ALWAYS AS (
                         to_tsvector('simple'::regconfig, search_terms)
                     ) STORED,
    CONSTRAINT mem_items_search_terms_required
        CHECK (content = '' OR search_terms <> '')
);

CREATE INDEX IF NOT EXISTS idx_mem_items_fts
    ON {{schema}}.memory_items USING GIN (search_vector);

CREATE INDEX IF NOT EXISTS idx_mem_items_user_type
    ON {{schema}}.memory_items (user_id, type, invalidated_at);

CREATE INDEX IF NOT EXISTS idx_mem_items_user_updated
    ON {{schema}}.memory_items (user_id, updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_mem_items_user_subject
    ON {{schema}}.memory_items (user_id, subject);

-- Only one active version per (user, semantic key).
CREATE UNIQUE INDEX IF NOT EXISTS uniq_mem_active_semantic_key
    ON {{schema}}.memory_items (user_id, key)
    WHERE type = 'semantic'
      AND invalidated_at IS NULL
      AND key <> '';

-- Optional trigram index for typos / substrings.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm') THEN
        CREATE INDEX IF NOT EXISTS idx_mem_items_trgm
            ON {{schema}}.memory_items
            USING GIN ((content || ' ' || subject || ' ' || summary) gin_trgm_ops);
    END IF;
END $$;

-- Legacy/user-preferences and any other BaseStore namespace that is not
-- ("memories", user_id, type). Kept small and generic.
CREATE TABLE IF NOT EXISTS {{schema}}.memory_kv (
    namespace   TEXT[] NOT NULL,
    key         TEXT NOT NULL,
    value       JSONB NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (namespace, key)
);

CREATE TABLE IF NOT EXISTS {{schema}}.memory_journal (
    id               TEXT PRIMARY KEY,
    user_id          TEXT NOT NULL,
    thread_id        TEXT NOT NULL,
    turn_index       INTEGER NOT NULL,
    user_text        TEXT NOT NULL,
    assistant_text   TEXT NOT NULL,
    tool_notes       TEXT NOT NULL DEFAULT '',
    used_ids         TEXT[] NOT NULL DEFAULT '{}',
    recalled_text    TEXT NOT NULL DEFAULT '',
    consolidated     BOOLEAN NOT NULL DEFAULT FALSE,
    claimed_by       TEXT,
    claimed_at       TIMESTAMPTZ,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    consolidated_at  TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_mem_journal_pending
    ON {{schema}}.memory_journal (user_id, created_at)
    WHERE consolidated = FALSE;

CREATE INDEX IF NOT EXISTS idx_mem_journal_retention
    ON {{schema}}.memory_journal (consolidated, consolidated_at);

CREATE TABLE IF NOT EXISTS {{schema}}.memory_meta (
    user_id              TEXT PRIMARY KEY,
    revision             BIGINT NOT NULL DEFAULT 0,
    pending_count        INTEGER NOT NULL DEFAULT 0,
    last_consolidated_at TIMESTAMPTZ,
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS {{schema}}.memory_events (
    id          BIGSERIAL PRIMARY KEY,
    user_id     TEXT NOT NULL,
    kind        TEXT NOT NULL,
    payload     JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_mem_events_user_time
    ON {{schema}}.memory_events (user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS {{schema}}.memory_item_history (
    history_id  BIGSERIAL PRIMARY KEY,
    item_id     TEXT NOT NULL,
    user_id     TEXT NOT NULL,
    operation   TEXT NOT NULL,
    snapshot    JSONB NOT NULL,
    changed_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_mem_history_item
    ON {{schema}}.memory_item_history (item_id, changed_at DESC);

-- High-impact facts wait here until the user approves them.
CREATE TABLE IF NOT EXISTS {{schema}}.memory_review (
    id           BIGSERIAL PRIMARY KEY,
    user_id      TEXT NOT NULL,
    item_id      TEXT NOT NULL,
    kind         TEXT NOT NULL DEFAULT 'fact',
    payload      JSONB NOT NULL,
    status       TEXT NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending', 'approved', 'rejected')),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    reviewed_at  TIMESTAMPTZ,
    reviewer     TEXT
);

CREATE INDEX IF NOT EXISTS idx_mem_review_pending
    ON {{schema}}.memory_review (user_id, created_at)
    WHERE status = 'pending';

CREATE TABLE IF NOT EXISTS {{schema}}.schema_version (
    version     INTEGER PRIMARY KEY,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO {{schema}}.schema_version (version)
VALUES (1)
ON CONFLICT (version) DO NOTHING;

-- ============================================================
-- Triggers: only database-shaped work. Never tokenize, never call an LLM.
-- ============================================================

CREATE OR REPLACE FUNCTION {{schema}}.tg_set_updated_at()
RETURNS trigger AS $$
BEGIN
    NEW.updated_at := now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_mem_items_updated_at ON {{schema}}.memory_items;
CREATE TRIGGER trg_mem_items_updated_at
BEFORE UPDATE ON {{schema}}.memory_items
FOR EACH ROW EXECUTE FUNCTION {{schema}}.tg_set_updated_at();

CREATE OR REPLACE FUNCTION {{schema}}.tg_bump_revision()
RETURNS trigger AS $$
DECLARE
    uid TEXT := COALESCE(NEW.user_id, OLD.user_id);
BEGIN
    INSERT INTO {{schema}}.memory_meta (user_id, revision, updated_at)
    VALUES (uid, 1, now())
    ON CONFLICT (user_id) DO UPDATE
       SET revision = {{schema}}.memory_meta.revision + 1,
           updated_at = now();
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_mem_items_revision ON {{schema}}.memory_items;
CREATE TRIGGER trg_mem_items_revision
AFTER INSERT OR UPDATE OR DELETE ON {{schema}}.memory_items
FOR EACH ROW EXECUTE FUNCTION {{schema}}.tg_bump_revision();

CREATE OR REPLACE FUNCTION {{schema}}.tg_journal_changed()
RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'INSERT' AND NEW.consolidated = FALSE THEN
        INSERT INTO {{schema}}.memory_meta (user_id, pending_count, updated_at)
        VALUES (NEW.user_id, 1, now())
        ON CONFLICT (user_id) DO UPDATE
           SET pending_count = {{schema}}.memory_meta.pending_count + 1,
               updated_at = now();
        PERFORM pg_notify('memory_journal', NEW.user_id);

    ELSIF TG_OP = 'UPDATE' AND OLD.consolidated = FALSE
          AND NEW.consolidated = TRUE THEN
        UPDATE {{schema}}.memory_meta
           SET pending_count = GREATEST(pending_count - 1, 0),
               last_consolidated_at = now(),
               updated_at = now()
         WHERE user_id = NEW.user_id;

    ELSIF TG_OP = 'DELETE' AND OLD.consolidated = FALSE THEN
        UPDATE {{schema}}.memory_meta
           SET pending_count = GREATEST(pending_count - 1, 0),
               updated_at = now()
         WHERE user_id = OLD.user_id;
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_mem_journal_changed ON {{schema}}.memory_journal;
CREATE TRIGGER trg_mem_journal_changed
AFTER INSERT OR UPDATE OR DELETE ON {{schema}}.memory_journal
FOR EACH ROW EXECUTE FUNCTION {{schema}}.tg_journal_changed();

CREATE OR REPLACE FUNCTION {{schema}}.tg_mem_items_history()
RETURNS trigger AS $$
BEGIN
    INSERT INTO {{schema}}.memory_item_history
        (item_id, user_id, operation, snapshot)
    VALUES (OLD.id, OLD.user_id, lower(TG_OP), to_jsonb(OLD));
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_mem_items_history_upd ON {{schema}}.memory_items;
CREATE TRIGGER trg_mem_items_history_upd
AFTER UPDATE ON {{schema}}.memory_items
FOR EACH ROW EXECUTE FUNCTION {{schema}}.tg_mem_items_history();

DROP TRIGGER IF EXISTS trg_mem_items_history_del ON {{schema}}.memory_items;
CREATE TRIGGER trg_mem_items_history_del
AFTER DELETE ON {{schema}}.memory_items
FOR EACH ROW EXECUTE FUNCTION {{schema}}.tg_mem_items_history();