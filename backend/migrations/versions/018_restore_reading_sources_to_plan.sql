-- Give older indexed readings a lesson without replacing a lesson, note, or chunk.
WITH unreadings AS (
    SELECT s.id, s.course_id, s.title,
           MAX(60, (SUM(COALESCE(c.token_count, 0)) * 60 + 259) / 260) AS duration,
           ROW_NUMBER() OVER (PARTITION BY s.course_id ORDER BY s.created_at, s.id) AS position
    FROM sources s
    JOIN chunks c ON c.source_id = s.id AND c.course_id = s.course_id AND c.lesson_id IS NULL
    WHERE s.is_approved = 1 AND s.source_type IN ('pdf', 'web_page', 'web', 'url', 'text', 'markdown', 'presentation', 'image')
      AND NOT EXISTS (SELECT 1 FROM lessons l WHERE l.source_id = s.id AND l.course_id = s.course_id)
    GROUP BY s.id, s.course_id, s.title
)
INSERT INTO lessons (
    id, course_id, source_id, title, chapter_title, start_sec, end_sec, raw_duration_sec,
    has_transcript, transcription_status, transcript_type, order_index
)
SELECT 'reading_' || r.id, r.course_id, r.id, r.title, r.title, 0, r.duration, r.duration,
       1, 'completed', 'document',
       COALESCE((SELECT MAX(l.order_index) FROM lessons l WHERE l.course_id = r.course_id), -1) + r.position
FROM unreadings r;

-- The existing content-update trigger syncs the index entry with its new lesson.
UPDATE chunks AS c
SET lesson_id = 'reading_' || c.source_id, content = content
WHERE c.lesson_id IS NULL
  AND EXISTS (
      SELECT 1 FROM lessons l WHERE l.id = 'reading_' || c.source_id
        AND l.course_id = c.course_id AND l.source_id = c.source_id AND l.transcript_type = 'document'
  );
