CREATE TABLE source_visuals (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    media_type TEXT NOT NULL CHECK (media_type IN ('image/png', 'image/jpeg', 'image/webp')),
    content BLOB NOT NULL CHECK (length(content) BETWEEN 16 AND 2097152),
    caption TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX idx_source_visuals_source ON source_visuals(source_id, position);
