ALTER TABLE lessons ADD COLUMN study_source_revision INTEGER NOT NULL DEFAULT 0;
ALTER TABLE notes ADD COLUMN study_source_revision INTEGER NOT NULL DEFAULT 0;

CREATE TABLE lesson_supporting_sources (
    lesson_id TEXT NOT NULL REFERENCES lessons(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    PRIMARY KEY (lesson_id, source_id)
);

CREATE INDEX idx_lesson_supporting_sources_source ON lesson_supporting_sources(source_id);

CREATE TRIGGER trg_lesson_supporting_sources_insert
AFTER INSERT ON lesson_supporting_sources
BEGIN
    UPDATE lessons SET study_source_revision = study_source_revision + 1 WHERE id = NEW.lesson_id;
END;

CREATE TRIGGER trg_lesson_supporting_sources_delete
AFTER DELETE ON lesson_supporting_sources
BEGIN
    UPDATE lessons SET study_source_revision = study_source_revision + 1 WHERE id = OLD.lesson_id;
END;
