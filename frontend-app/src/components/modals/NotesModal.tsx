import React, { useEffect, useMemo, useState } from 'react';
import { api, CourseNoteOverview, Lesson } from '../../api/client';
import { MarkdownView, formatSecToPill } from '../MarkdownView';
import { ModalShell } from './ModalShell';

interface NotesModalProps {
  courseId: string;
  activeLesson: Lesson | null;
  lessons: Lesson[];
  onClose: () => void;
  onOpenCram: () => void;
  onOpenLesson: (lesson: Lesson, seconds?: number) => void;
}

export function NotesModal({ courseId, activeLesson, lessons, onClose, onOpenCram, onOpenLesson }: NotesModalProps) {
  const [view, setView] = useState<'topic' | 'full'>('topic');
  const [selectedId, setSelectedId] = useState(activeLesson?.id ?? '');
  const [overview, setOverview] = useState<CourseNoteOverview[] | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    api.getCourseNotesOverview(courseId, controller.signal)
      .then(setOverview)
      .catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => controller.abort();
  }, [courseId]);

  const topics = useMemo(() => {
    const byTopic = new Map<string, { key: string; title: string; items: CourseNoteOverview[] }>();
    for (const item of overview ?? []) {
      const chapter = item.chapter_title?.trim();
      const key = chapter ? `topic:${chapter}` : `lesson:${item.id}`;
      const topic = byTopic.get(key);
      if (topic) topic.items.push(item);
      else byTopic.set(key, { key, title: chapter || item.title, items: [item] });
    }
    return [...byTopic.values()];
  }, [overview]);
  const selected = topics.find((topic) => topic.items.some((item) => item.id === selectedId)) ?? topics[0];
  const visible = view === 'full' ? topics : selected ? [selected] : [];
  const buttonStyle = 'rounded-md border border-[var(--border-subtle)] px-3 py-1.5 text-sm font-medium hover:bg-[var(--bg-hover)] aria-pressed:bg-[var(--accent-soft)] aria-pressed:text-[var(--accent-text)]';

  return (
    <ModalShell title="Notes" wide onClose={onClose}>
      <nav aria-label="Notes views" className="mb-4 flex flex-wrap items-center gap-2">
        <button type="button" className={buttonStyle} aria-pressed={view === 'topic'} onClick={() => setView('topic')}>Topic notes</button>
        <button type="button" className={buttonStyle} aria-pressed={view === 'full'} onClick={() => setView('full')}>Full Notes</button>
        <button type="button" className={buttonStyle} onClick={onOpenCram}>Exam Cram Sheet</button>
        {view === 'full' && !!overview?.length && (
          <a className={buttonStyle} href={`/api/courses/${encodeURIComponent(courseId)}/notes/archive`}
            download="full-course-notes.zip">Download Full Notes (.zip)</a>
        )}
      </nav>
      {error && <p role="alert">Course notes could not be loaded.</p>}
      {!overview && !error && <p role="status">Loading course notes…</p>}
      {overview?.length === 0 && <p>Add a lesson to see its notes here.</p>}
      {view === 'topic' && selected && (
        <label className="mb-4 block text-sm">
          Topic
          <select className="ml-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-card)] p-1"
            value={selected.items[0].id} onChange={(event) => setSelectedId(event.target.value)}>
            {topics.map((topic) => <option key={topic.key} value={topic.items[0].id}>{topic.title}</option>)}
          </select>
        </label>
      )}
      {visible.map((topic) => (
        <section key={topic.key} className="border-t border-[var(--border-subtle)] py-4">
          <h3 className="mb-3 text-lg font-semibold">{topic.title}</h3>
          {topic.items.map((item) => {
            const lesson = lessons.find((entry) => entry.id === item.id);
            const seek = lesson && (lesson.video_id || lesson.video_url)
              ? (seconds: number) => onOpenLesson(lesson, seconds) : undefined;
            const noteTitle = item.study_notes_markdown?.trimStart().match(/^# +([^\r\n]+)/)?.[1].trim();
            return (
              <article key={item.id} className="mb-4 last:mb-0">
                {item.title !== topic.title && item.title !== noteTitle && <h4 className="mb-1 font-semibold">{item.title}</h4>}
                {item.study_notes_markdown ? (
                  <MarkdownView markdown={item.study_notes_markdown} onSeekTimestamp={seek} className="prose-study" />
                ) : (
                  <>
                    <p className="mb-1 text-sm text-[var(--fg-secondary)]">No saved Study Notes yet.</p>
                    {item.excerpts.length > 0 && (
                      <>
                        <p className="mb-1 text-sm font-medium">Source excerpts</p>
                        <ul className="space-y-2">
                          {item.excerpts.map((excerpt, index) => (
                            <li key={index} className="text-base">
                              {excerpt.text}{' '}
                              {seek && excerpt.start_sec != null && (
                                <button className="ts-pill" type="button"
                                  aria-label={`Jump to ${item.title} at ${formatSecToPill(excerpt.start_sec)}`}
                                  onClick={() => seek(excerpt.start_sec ?? 0)}>
                                  {formatSecToPill(excerpt.start_sec)}
                                </button>
                              )}
                            </li>
                          ))}
                        </ul>
                      </>
                    )}
                    {lesson && (
                      <button className="mt-2 text-sm text-[var(--accent-text)] hover:underline"
                        type="button" onClick={() => onOpenLesson(lesson)}>Open lesson notes</button>
                    )}
                  </>
                )}
              </article>
            );
          })}
        </section>
      ))}
    </ModalShell>
  );
}
