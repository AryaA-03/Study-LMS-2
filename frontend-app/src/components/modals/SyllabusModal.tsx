import React, { useState } from 'react';
import { Loader2 } from 'lucide-react';
import { api } from '../../api/client';

import { ModalShell } from './ModalShell';

type SyllabusPreview = Awaited<ReturnType<typeof api.matchSyllabus>>;

export const SyllabusModal: React.FC<{
  courseId: string;
  onClose: () => void;
  onApplied: () => void;
  onToast: (msg: string) => void;
}> = ({ courseId, onClose, onApplied, onToast }) => {
  const [text, setText] = useState('');
  const [strictness, setStrictness] = useState<'strict' | 'balanced' | 'comprehensive'>('balanced');
  const [preview, setPreview] = useState<SyllabusPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const [review, setReview] = useState<'topics' | 'videos'>('topics');
  const invalidatePreview = () => { setPreview(null); setSelected([]); };

  const handlePreview = async () => {
    if (!text.trim()) return;
    setBusy(true);
    try {
      const res = await api.matchSyllabus(courseId, text.trim(), strictness);
      setPreview(res);
      setSelected(res.lessons.filter((item) => item.is_matched).map((item) => item.id));
      setReview('topics');
    } catch (e: any) {
      onToast(`Match error: ${e.message}`);
    } finally {
      setBusy(false);
    }
  };

  const handleApply = async () => {
    if (!preview) return;
    setBusy(true);
    try {
      await api.applySyllabus(courseId, text.trim(), selected, strictness);
      onToast(`Applied syllabus alignment (${selected.length} lessons kept)`);
      onApplied();
      onClose();
    } catch (e: any) {
      onToast(`Apply error: ${e.message}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <ModalShell
      title="University Syllabus Auto-Matcher"
      subtitle="Paste your official exam syllabus to automatically exclude out-of-syllabus videos."
      onClose={onClose}
      wide
    >
      <div className="space-y-3 text-xs">
        <textarea
          value={text}
          onChange={(e) => { setText(e.target.value); invalidatePreview(); }}
          disabled={busy}
          aria-label="University syllabus"
          rows={5}
          placeholder="Paste syllabus units here (e.g., Unit 1: DFA, NFA, Epsilon-NFA, Minimization...)"
          className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3 text-[var(--fg-primary)] outline-none focus:border-[var(--accent)]"
        />
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-1.5">
            {(['strict', 'balanced', 'comprehensive'] as const).map((s) => (
              <button
                key={s}
                type="button"
                onClick={() => { setStrictness(s); invalidatePreview(); }}
                disabled={busy}
                aria-pressed={strictness === s}
                className={`rounded-md border px-2.5 py-1 font-semibold capitalize ${
                  strictness === s
                    ? 'border-[var(--accent)] bg-[var(--accent)] text-white'
                    : 'border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--fg-secondary)]'
                }`}
              >
                {s}
              </button>
            ))}
          </div>
          <button
            type="button"
            onClick={handlePreview}
            disabled={busy || !text.trim()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--accent)] px-4 py-1.5 font-semibold text-white"
          >
            {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />} Preview Match
          </button>
        </div>

        {preview && (
          <div className="rounded-xl border border-[var(--border-strong)] bg-[var(--bg-elevated)] p-3 space-y-2">
            <div className="flex items-center justify-between font-bold text-[var(--fg-primary)]">
              <span>Matched: {preview.matched_lessons_count} / {preview.total_lessons} lessons</span>
              <button type="button" onClick={handleApply} disabled={busy || selected.length === 0}
                className="study-primary disabled:opacity-50">Apply to Schedule</button>
            </div>
            <p className="text-[var(--fg-secondary)]">{selected.length} selected · {preview.saved_minutes} min saved by the suggested match</p>
            <div className="flex gap-2">
              <button type="button" aria-pressed={review === 'topics'} onClick={() => setReview('topics')}>By Syllabus Topic</button>
              <button type="button" aria-pressed={review === 'videos'} onClick={() => setReview('videos')}>All Videos Checklist</button>
            </div>
            {review === 'topics' ? (
              <ul aria-label="Matched syllabus topics" className="max-h-44 overflow-y-auto border-t border-[var(--border-subtle)] pt-2">
                {preview.topics.map((item, index) => (
                  <li key={index} className="py-1">{item.topic} · {item.matched_lesson_count} matched</li>
                ))}
              </ul>
            ) : (
              <fieldset aria-label="Choose lessons to keep" className="max-h-44 overflow-y-auto space-y-1 border-t border-[var(--border-subtle)] pt-2">
                {preview.lessons.map((item) => (
                  <label key={item.id} className="flex items-center gap-2">
                    <input type="checkbox" checked={selected.includes(item.id)}
                      onChange={(event) => setSelected((current) => event.target.checked
                        ? [...current, item.id] : current.filter((id) => id !== item.id))} />
                    <span>{item.title}</span>
                    <span className="ml-auto text-[var(--fg-secondary)]">{Math.round(item.match_score * 100)}%</span>
                  </label>
                ))}
              </fieldset>
            )}
          </div>
        )}
      </div>
    </ModalShell>
  );
};

/* ================= 7. SETTINGS, DATA PORTABILITY & STORAGE CLEANUP ================= */
