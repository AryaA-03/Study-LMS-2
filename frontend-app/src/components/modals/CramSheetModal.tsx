import React, { useEffect, useRef, useState } from 'react';
import { Download, Loader2, Printer, RefreshCw, Sparkles, X } from 'lucide-react';
import { api, CramSheet, JobStatus, Lesson } from '../../api/client';
import { MarkdownView } from '../MarkdownView';

export const CramSheetModal: React.FC<{
  courseId: string;
  onClose: () => void;
  onSeekTimestamp: (sec: number, lessonId?: string) => void;
  onToast: (msg: string) => void;
  lessons: Lesson[];
  sources: Array<{ id: string; title: string }>;
}> = ({ courseId, onClose, onSeekTimestamp, onToast, lessons, sources }) => {
  const [scopeType, setScopeType] = useState<'course' | 'video' | 'module'>('course');
  const videos = new Map<string, string>();
  const chapters = [...new Set(lessons.map((lesson) => lesson.chapter_title).filter((title): title is string => !!title))];
  for (const lesson of lessons) {
    if (lesson.video_id && !videos.has(lesson.video_id)) {
      videos.set(lesson.video_id, lesson.start_sec === 0 ? lesson.title :
        sources.find((source) => source.id === lesson.source_id)?.title ?? lesson.title);
    }
  }
  const [selectedVideo, setSelectedVideo] = useState(videos.keys().next().value ?? '');
  const [selectedChapter, setSelectedChapter] = useState(chapters[0] ?? '');
  const [sheet, setSheet] = useState<CramSheet | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [job, setJob] = useState<JobStatus | null>(null);
  const eventSourceRef = useRef<EventSource | null>(null);
  const requestRef = useRef(0);

  const loadSheet = async (refresh = false) => {
    const requestId = ++requestRef.current;
    setLoading(true);
    setError(null);
    const scope = scopeType === 'video' ? { video_id: selectedVideo }
      : scopeType === 'module' ? { chapter_title: selectedChapter } : undefined;
    try {
      const data = refresh ? await api.generateCramSheet(courseId, true, scope) : await api.getCramSheet(courseId, scope);
      if (requestId === requestRef.current) setSheet(data);
    } catch (e: any) {
      if (requestId === requestRef.current) setError(e.message);
    } finally {
      if (requestId === requestRef.current) setLoading(false);
    }
  };

  useEffect(() => {
    loadSheet();
    return () => { requestRef.current++; };
  }, [courseId, scopeType, selectedVideo, selectedChapter]);

  useEffect(() => () => eventSourceRef.current?.close(), []);

  const scopeLessons = lessons.filter((lesson) =>
    scopeType === 'video' ? lesson.video_id === selectedVideo :
      scopeType === 'module' ? lesson.chapter_title === selectedChapter : true,
  );
  const uniqueScopeVideos = new Set(scopeLessons.map((lesson) => lesson.video_id).filter(Boolean));
  const seekInLesson = (sec: number, lessonId: string) => {
    const lesson = scopeLessons.find((item) => item.id === lessonId && item.video_id);
    if (!lesson || sec < (lesson.start_sec ?? 0) || sec >= (lesson.end_sec ?? Infinity)) return;
    onSeekTimestamp(sec, lesson.id);
    onClose();
  };
  const seek = uniqueScopeVideos.size === 1 ? (sec: number) => {
    const lesson = scopeLessons.find((item) => item.video_id && (item.start_sec ?? 0) <= sec && (item.end_sec ?? Infinity) > sec);
    if (!lesson) return;
    onSeekTimestamp(sec, lesson.id);
    onClose();
  } : undefined;

  const download = () => {
    if (!sheet) return;
    const url = URL.createObjectURL(new Blob([sheet.download_markdown ?? sheet.content_markdown], { type: 'text/markdown' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = 'Exam-Cram-Sheet.md';
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  const handleFullSyllabusAsync = async () => {
    try {
      eventSourceRef.current?.close();
      const res = await api.generateFullCramSheetAsync(courseId);
      setJob({ id: res.job_id, job_type: 'cram_sheet_full', status: 'queued', progress_pct: 5, message: 'Starting full syllabus synthesis...' });
      const es = new EventSource(`/api/jobs/${res.job_id}/events`);
      eventSourceRef.current = es;
      es.onmessage = (ev) => {
        try {
          const j = JSON.parse(ev.data) as JobStatus;
          setJob(j);
          if (j.status === 'completed') {
            es.close();
            setScopeType('course');
            loadSheet(false);
            onToast('Full-syllabus Cram Sheet ready!');
          } else if (j.status === 'failed' || j.status === 'cancelled') {
            es.close();
            onToast(`Synthesis ${j.status}: ${j.error_text || ''}`);
          }
        } catch {
          // ignore
        }
      };
      es.onerror = () => es.close();
    } catch (e: any) {
      onToast(`Error: ${e.message}`);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4 backdrop-blur-[2px] print-only-container"
      role="dialog" aria-modal="true" aria-label="Last-Night Exam Cram Sheet"
      onClick={onClose}
    >
      <div
        className="flex max-h-[92vh] w-full max-w-5xl flex-col overflow-hidden rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-card)] shadow-2xl print-only-container"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="no-print flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-5 py-3">
          <div>
            <h2 className="text-sm font-bold text-[var(--fg-primary)]">Last-Night Exam Cram Sheet</h2>
            <p className="text-xs text-[var(--fg-secondary)]">
              Formulas, comparisons, and past exam questions for your selected scope.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-1.5 text-xs">
            <button
              type="button"
              onClick={() => loadSheet(true)}
              disabled={loading}
              className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2.5 py-1.5 font-semibold text-[var(--fg-primary)] hover:bg-[var(--bg-hover)]"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} /> Refresh
            </button>
            <button
              type="button"
              onClick={handleFullSyllabusAsync}
              disabled={scopeType !== 'course' || !!job && (job.status === 'queued' || job.status === 'running')}
              className="inline-flex items-center gap-1 rounded-lg bg-[var(--accent)] px-2.5 py-1.5 font-semibold text-white hover:opacity-90"
            >
              <Sparkles className="h-3.5 w-3.5" /> Synthesize Full Syllabus
            </button>
            <button
              type="button"
              onClick={() => window.print()}
              disabled={loading || !!error || !sheet}
              className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2.5 py-1.5 font-semibold text-[var(--fg-primary)] hover:bg-[var(--bg-hover)]"
            >
              <Printer className="h-3.5 w-3.5" /> Print A4 / PDF
            </button>
            <button
              type="button"
              onClick={download}
              disabled={loading || !!error || !sheet}
              className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2.5 py-1.5 font-semibold text-[var(--fg-primary)] hover:bg-[var(--bg-hover)]"
            >
              <Download className="h-3.5 w-3.5" /> .md
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close Cram Sheet"
              className="rounded-lg p-1.5 text-[var(--fg-secondary)] hover:bg-[var(--bg-hover)]"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="no-print flex flex-wrap items-center gap-2 border-b border-[var(--border-subtle)] px-5 py-2 text-sm">
          <label htmlFor="cram-scope" className="font-semibold">Scope</label>
          <select id="cram-scope" className="rounded-md border border-[var(--border-strong)] bg-[var(--bg-card)] p-1.5"
            value={scopeType} onChange={(event) => setScopeType(event.target.value as typeof scopeType)}>
            <option value="course">Full course</option>
            <option value="video" disabled={!videos.size}>Single video</option>
            <option value="module" disabled={!chapters.length}>Single module</option>
          </select>
          {scopeType === 'video' && <select aria-label="Video" className="max-w-full rounded-md border border-[var(--border-strong)] bg-[var(--bg-card)] p-1.5"
            value={selectedVideo} onChange={(event) => setSelectedVideo(event.target.value)}>
            {[...videos].map(([id, title]) => <option key={id} value={id}>{title}</option>)}
          </select>}
          {scopeType === 'module' && <select aria-label="Module" className="max-w-full rounded-md border border-[var(--border-strong)] bg-[var(--bg-card)] p-1.5"
            value={selectedChapter} onChange={(event) => setSelectedChapter(event.target.value)}>
            {chapters.map((title) => <option key={title}>{title}</option>)}
          </select>}
        </div>

        {job && (job.status === 'queued' || job.status === 'running') && (
          <div className="no-print border-b border-[var(--border-subtle)] bg-[var(--accent-soft)] px-5 py-2 text-xs text-[var(--accent-text)]">
            <div className="flex items-center justify-between font-semibold">
              <span>{job.message || 'Synthesizing lessons across syllabus...'}</span>
              <span>{job.progress_pct}%</span>
            </div>
            <div className="mt-1 h-1.5 w-full rounded-full bg-[var(--bg-card)] overflow-hidden">
              <div className="h-full bg-[var(--accent)] transition-all" style={{ width: `${job.progress_pct}%` }} />
            </div>
          </div>
        )}

        <div className="flex-1 overflow-y-auto px-8 py-6 print-only-container">
          {loading ? (
            <div className="flex h-48 items-center justify-center gap-2 text-xs text-[var(--fg-secondary)]">
              <Loader2 className="h-5 w-5 animate-spin text-[var(--accent-text)]" />
              Compiling high-yield exam cram sheet...
            </div>
          ) : error ? (
            <p role="alert">Could not load the Cram Sheet. {error}</p>
          ) : (
            <>
            {sheet && <p className="mb-3 text-xs text-[var(--fg-secondary)]">{
              sheet.is_generated_by_llm ? 'AI synthesis' : 'Source-based revision sheet'
            }</p>}
            <MarkdownView
              markdown={sheet?.content_markdown || 'No content yet.'}
              onSeekTimestamp={seek}
              onSeekLessonTimestamp={seekInLesson}
            />
            </>
          )}
        </div>
      </div>
    </div>
  );
};
