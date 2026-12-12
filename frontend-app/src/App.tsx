import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowRight,
  BookOpen,
  ChevronDown,
  Layers,
  MoreHorizontal,
  Zap,
  Camera,
  CheckCircle2,
  Copy,
  Download,
  FileAudio,
  SkipForward,
  Eye,
  EyeOff,
  GraduationCap,
  Loader2,
  Menu,
  Moon,
  PanelRightClose,
  PanelRightOpen,
  Pencil,
  Plus,
  Printer,
  RefreshCw,
  Settings,
  Sparkles,
  Sun,
  Undo2,
} from 'lucide-react';
import { AllocationItem, api, Course, Lesson, LessonNotes, LessonScreenshot, ScheduleResponse, SourceItem, JobStatus
} from './api/client';
import { NotesModal } from './components/modals/NotesModal';
import { LeftSyllabusRail } from './components/LeftSyllabusRail';
import { RightStudioPanel, StudioTab } from './components/RightStudioPanel';
import { YouTubePlayer } from './components/YouTubePlayer';
import { MarkdownView, extractMarkdownHeadings } from './components/MarkdownView';
import {
  AddSourceModal,
  CramSheetModal,
  EditCourseModal,
  ExamModal,
  NewCourseModal,
  SettingsModal,
  SyllabusModal,
} from './components/modals';
import { CommandPaletteModal, CurriculumDrawerModal, EditLessonModal } from './components/ExtraModals';


function safeStorageGet(key: string): string | null {
  try { return window.localStorage.getItem(key); } catch { return null; }
}
function safeStorageSet(key: string, val: string): void {
  try { window.localStorage.setItem(key, val); } catch { /* ignore */ }
}

function formatHoursMin(minutes?: number): string {
  const m = Math.max(0, Math.round(minutes || 0));
  const h = Math.floor(m / 60);
  const r = m % 60;
  return h > 0 ? `${h}h ${String(r).padStart(2, '0')}m` : `${r}m`;
}

export const App: React.FC = () => {
  // Theme (Warm Paper Light vs Deep Graphite Dark)
  const [dark, setDark] = useState<boolean>(() => {
    const saved = safeStorageGet('study-lms-theme');
    return saved ? saved === 'dark' : false;
  });

  useEffect(() => {
    document.documentElement.classList.toggle('dark', dark);
    safeStorageSet('study-lms-theme', dark ? 'dark' : 'light');
  }, [dark]);

  // 3-Zone Resizable Layout State (persisted in localStorage)
  const [leftCollapsed, setLeftCollapsed] = useState<boolean>(() => typeof window !== 'undefined' && window.innerWidth < 1024);
  const [leftWidth, setLeftWidth] = useState<number>(() => Number(safeStorageGet('lms-left-w')) || 280);
  const [rightOpen, setRightOpen] = useState<boolean>(() => {
    const saved = safeStorageGet('lms-studio-open');
    return saved === null ? window.innerWidth >= 1200 : saved === 'true';
  });
  useEffect(() => safeStorageSet('lms-studio-open', String(rightOpen)), [rightOpen]);
  const [rightWidth, setRightWidth] = useState<number>(() => Number(safeStorageGet('lms-right-w')) || 370);
  const [videoHeightPct, setVideoHeightPct] = useState<number>(() => Number(safeStorageGet('lms-vid-h')) || 38);
  const [videoHidden, setVideoHidden] = useState(false);
  const mountedVideoRange = useRef<string | null>(null);
  const [studioTab, setStudioTab] = useState<StudioTab>('ask');
  const [focusReader, setFocusReader] = useState(false);
  const [activeVideoSec, setActiveVideoSec] = useState(0);
  const [activeJob, setActiveJob] = useState<JobStatus | null>(null);
  const [jobsRevision, setJobsRevision] = useState(0);

  // Core Data State
  const [courses, setCourses] = useState<Course[]>([]);
  const [coursesLoading, setCoursesLoading] = useState(true);
  const [activeCourseId, setActiveCourseId] = useState<string | null>(null);
  const [schedule, setSchedule] = useState<ScheduleResponse | null>(null);
  const [lessons, setLessons] = useState<Lesson[]>([]);
  const [sources, setSources] = useState<SourceItem[]>([]);
  const [activeLesson, setActiveLesson] = useState<Lesson | null>(null);
  const [activeAlloc, setActiveAlloc] = useState<AllocationItem | null>(null);
  const [notes, setNotes] = useState<LessonNotes | null>(null);
  const [studySourcesRevision, setStudySourcesRevision] = useState(0);
  const studySourcesRevisionRef = useRef(studySourcesRevision);
  const refreshStudySources = () => {
    studySourcesRevisionRef.current += 1;
    setStudySourcesRevision(studySourcesRevisionRef.current);
  };
  const [frames, setFrames] = useState<LessonScreenshot[]>([]);
  useEffect(() => {
    setFrames([]);
    if (!activeLesson?.id) return;
    let current = true;
    api.listScreenshots(activeLesson.id).then((result) => {
      if (current) setFrames(result);
    }).catch(() => {});
    return () => { current = false; };
  }, [activeLesson?.id]);
  const [notesLoading, setNotesLoading] = useState(false);
  const [notesError, setNotesError] = useState<string | null>(null);
  const [completing, setCompleting] = useState(false);
  const latestCourseRequest = useRef(0);
  const activeLessonIdRef = useRef<string | null>(null);
  activeLessonIdRef.current = activeLesson?.id ?? null;
  const [seekRequest, setSeekRequest] = useState<{ lessonId: string; sec: number; ts: number } | null>(null);
  const [preferLessonRange, setPreferLessonRange] = useState(false);
  const [endedRange, setEndedRange] = useState<string | null>(null);
  const [externalAskPrompt, setExternalAskPrompt] = useState<{ text: string; ts: number } | null>(null);

  // Banners & Toasts
  const [undoBanner, setUndoBanner] = useState<string | null>(null);
  const [preparingMsg, setPreparingMsg] = useState<string | null>(null);
  const [planMenuOpen, setPlanMenuOpen] = useState(false);
  const [planPosition, setPlanPosition] = useState({ left: 0, top: 0 });
  const [lessonMenuOpen, setLessonMenuOpen] = useState(false);
  const autoPreparedRef = useRef<Set<string>>(new Set());
  const [toast, setToast] = useState<string | null>(null);

  // Modals
  const [modal, setModal] = useState<
    null | 'new-course' | 'edit-course' | 'edit-lesson' | 'curriculum' | 'cmdk' | 'add-source' | 'cram' | 'notes' | 'diagnostic' | 'mock_exam' | 'syllabus' | 'settings'
  >(null);


  const applyLessonTitle = useCallback((lessonId: string, title?: string) => {
    if (!title) return;
    setActiveLesson((lesson) => lesson?.id === lessonId ? { ...lesson, title } : lesson);
    setLessons((items) => items.map((lesson) => lesson.id === lessonId ? { ...lesson, title } : lesson));
    setSchedule((previous) => previous && ({
      ...previous,
      days: previous.days.map((day) => ({
        ...day,
        allocations: day.allocations.map((item) => item.lesson_id === lessonId ? { ...item, lesson_title: title } : item),
      })),
    }));
  }, []);

  // Global ⌘K / Ctrl+K Command Palette shortcut
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setModal((m) => (m === 'cmdk' ? null : 'cmdk'));
      } else if (e.key === 'Escape') {
        setModal(null);
        setPlanMenuOpen(false);
        setLessonMenuOpen(false);
        setFocusReader(false);
      } else if (
        (e.key === 'f' || e.key === 'F') &&
        !modal && !e.metaKey && !e.ctrlKey && !e.altKey &&
        !['INPUT', 'TEXTAREA', 'SELECT'].includes((e.target as HTMLElement)?.tagName || '')
      ) {
        e.preventDefault();
        setFocusReader((prev) => !prev);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [modal]);

  // Drag Resizer Refs
  const centerRef = useRef<HTMLElement>(null);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
    setTimeout(() => setToast((cur) => (cur === msg ? null : cur)), 3400);
  }, []);

  const activeCourse = useMemo(
    () => courses.find((c) => c.id === activeCourseId) || null,
    [courses, activeCourseId],
  );

  // Load courses
  const loadCourses = useCallback(async (selectId?: string) => {
    try {
      const list = await api.listCourses();
      setCourses(list || []);
      if (selectId) {
        setActiveCourseId(selectId);
      } else if (list.length > 0) {
        setActiveCourseId((prev) => (prev && list.some((c) => c.id === prev) ? prev : list[0].id));
      } else {
        setActiveCourseId(null);
      }
    } catch (e: any) {
      showToast(`Failed to load courses: ${e.message}`);
    } finally {
      setCoursesLoading(false);
    }
  }, [showToast]);

  useEffect(() => {
    loadCourses();
  }, [loadCourses]);

  // Load course details (schedule + lessons + sources)
  const loadCourseData = useCallback(async (courseId: string) => {
    const requestId = ++latestCourseRequest.current;
    try {
      const [sched, lesList, srcList] = await Promise.all([
        api.getSchedule(courseId).catch(() => null),
        api.listLessons(courseId).catch(() => []),
        api.listSources(courseId).catch(() => []),
      ]);
      if (requestId !== latestCourseRequest.current) return;
      setSchedule(sched);
      setLessons(lesList || []);
      setSources(srcList || []);

      // Auto-upgrade long fixed-slice [MM:SS - MM:SS] videos using subtitles + enqueue background notes/quizzes/cards
      const fixedSliceCount = (lesList || []).filter((l) =>
        /(?:\[\d{1,2}:\d{2}(?::\d{2})?\s*[-–—]\s*\d{1,2}:\d{2}(?::\d{2})?\]|[-–—]\s*Part\s+\d+)\s*$/i.test(l.title || ''),
      ).length;
      if (fixedSliceCount >= 1 && !autoPreparedRef.current.has(courseId)) {
        autoPreparedRef.current.add(courseId);
        api.smartPrepareCourse(courseId, false, true)
          .then(() => setJobsRevision((value) => value + 1))
          .catch(() => autoPreparedRef.current.delete(courseId));
      }

      const allocations = sched?.days.flatMap((day) => day.allocations) ?? [];
      const current = lesList.find((item) => item.id === activeLessonIdRef.current && !item.is_excluded);
      const firstPending = allocations.find((item) => !item.is_completed);
      const selected = current ?? lesList.find((item) => item.id === firstPending?.lesson_id && !item.is_excluded)
        ?? lesList.find((item) => !item.is_excluded);
      setActiveLesson(selected ?? null);
      setActiveAlloc((previous) =>
        allocations.find((item) => item.id === previous?.id && item.lesson_id === selected?.id)
        ?? allocations.find((item) => item.lesson_id === selected?.id && !item.is_completed)
        ?? allocations.find((item) => item.lesson_id === selected?.id)
        ?? null,
      );
    } catch (e: any) {
      showToast(`Load error: ${e.message}`);
    }
  }, [showToast]);

  useEffect(() => {
    if (activeCourseId) {
      setActiveLesson(null);
      setActiveAlloc(null);
      loadCourseData(activeCourseId);
    }
  }, [activeCourseId, loadCourseData]);


  // Live SSE Background Job Pill tracker
  useEffect(() => {
    if (!activeCourseId) return;
    let es: EventSource | null = null;
    let cancelled = false;
    api.listJobs(activeCourseId).then((res) => {
      if (cancelled) return;
      const running = (res?.jobs || []).find((j) => j.status === 'queued' || j.status === 'running');
      if (!running) {
        setActiveJob(null);
        return;
      }
      setActiveJob(running);
      es = new EventSource(`/api/jobs/${running.id}/events`);
      es.onmessage = (ev) => {
        try {
          const j = JSON.parse(ev.data) as JobStatus;
          setActiveJob(j);
          if (j.status === 'completed') {
            setJobsRevision((value) => value + 1);
            es?.close();
            setActiveJob(null);
            loadCourseData(activeCourseId);
            showToast(j.message || 'Background study task completed!');
          } else if (j.status === 'failed' || j.status === 'cancelled') {
            es?.close();
            setActiveJob(null);
            if (j.status === 'failed') showToast(j.message || 'Background task failed');
            setJobsRevision((value) => value + 1);
          }
        } catch {
          // ignore
        }
      };
      es.onerror = () => {
        es?.close();
      };
    }).catch(() => {});
    return () => {
      cancelled = true;
      es?.close();
    };
  }, [activeCourseId, jobsRevision, loadCourseData, showToast]);

  // Load pre-made standalone structured notes when activeLesson changes
  useEffect(() => {
    setNotes(null);
    setNotesError(null);
    const lessonId = activeLesson?.id;
    if (!lessonId) {
      setNotesLoading(false);
      return;
    }
    const ctrl = new AbortController();
    setNotesLoading(true);
    api.getLessonNotes(lessonId, ctrl.signal)
      .then((note) => {
        if (ctrl.signal.aborted) return;
        setNotes(note);
        applyLessonTitle(lessonId, note.lesson_title);
      })
      .catch((error: Error) => {
        if (!ctrl.signal.aborted) setNotesError(error.message);
      })
      .finally(() => {
        if (!ctrl.signal.aborted) setNotesLoading(false);
      });
    return () => ctrl.abort();
  }, [activeLesson?.id, applyLessonTitle, studySourcesRevision]);

  // Smooth Drag Resizers (Left width, Right width, Center Video/Notes height) with iframe drag shield
  const startDragLeft = (e: React.MouseEvent) => {
    e.preventDefault();
    document.body.classList.add('is-resizing');
    e.currentTarget.classList.add('dragging');
    const handle = e.currentTarget;
    const startX = e.clientX;
    const startW = leftWidth;
    const onMove = (ev: MouseEvent) => {
      const next = Math.min(420, Math.max(210, startW + (ev.clientX - startX)));
      setLeftWidth(next);
      safeStorageSet('lms-left-w', String(next));
    };
    const onUp = () => {
      document.body.classList.remove('is-resizing');
      handle.classList.remove('dragging');
      window.removeEventListener('blur', onUp);
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
    window.addEventListener('blur', onUp);
  };

  const startDragRight = (e: React.MouseEvent) => {
    e.preventDefault();
    document.body.classList.add('is-resizing');
    e.currentTarget.classList.add('dragging');
    const handle = e.currentTarget;
    const startX = e.clientX;
    const startW = rightWidth;
    const onMove = (ev: MouseEvent) => {
      const next = Math.min(560, Math.max(290, startW - (ev.clientX - startX)));
      setRightWidth(next);
      safeStorageSet('lms-right-w', String(next));
    };
    const onUp = () => {
      document.body.classList.remove('is-resizing');
      handle.classList.remove('dragging');
      window.removeEventListener('blur', onUp);
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
    window.addEventListener('blur', onUp);
  };

  const startDragVideo = (e: React.MouseEvent) => {
    e.preventDefault();
    if (!centerRef.current) return;
    document.body.classList.add('is-resizing');
    e.currentTarget.classList.add('dragging');
    const handle = e.currentTarget;
    const rect = centerRef.current.getBoundingClientRect();
    const onMove = (ev: MouseEvent) => {
      const pct = Math.round(((ev.clientY - rect.top) / rect.height) * 100);
      const clamped = Math.min(62, Math.max(18, pct));
      setVideoHeightPct(clamped);
      setVideoHidden(false);
      safeStorageSet('lms-vid-h', String(clamped));
    };
    const onUp = () => {
      document.body.classList.remove('is-resizing');
      handle.classList.remove('dragging');
      window.removeEventListener('blur', onUp);
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
    window.addEventListener('blur', onUp);
  };

  // Actions
  const selectLesson = (lesson: Lesson, allocation: AllocationItem | null = null, fullLesson = false) => {
    activeLessonIdRef.current = lesson.id;
    setActiveLesson(lesson);
    setActiveAlloc(allocation);
    setPreferLessonRange(fullLesson);
    setEndedRange(null);
    const start = fullLesson ? lesson.start_sec : allocation?.allocated_start_sec ?? lesson.start_sec;
    setSeekRequest({ lessonId: lesson.id, sec: start ?? 0, ts: Date.now() });
  };

  const handleSeekTimestamp = (sec: number, lessonId?: string) => {
    const target = lessonId ? lessons.find((lesson) => lesson.id === lessonId) : activeLesson;
    if (!target) return;
    if (target.id !== activeLesson?.id) selectLesson(target, null, true);
    else if (activeAlloc && (sec < (activeAlloc.allocated_start_sec ?? 0) || sec >= (activeAlloc.allocated_end_sec ?? Infinity))) {
      setPreferLessonRange(true);
    }
    setFocusReader(false);
    if (videoHidden) setVideoHidden(false);
    setEndedRange(null);
    setSeekRequest({ lessonId: target.id, sec, ts: Date.now() });
  };

  const handleToggleComplete = async (alloc: AllocationItem) => {
    if (!activeCourseId) return;
    try {
      await api.toggleAllocation(activeCourseId, alloc.id);
      await loadCourseData(activeCourseId);
    } catch (e: any) {
      showToast(`Error: ${e.message}`);
    }
  };

  const handleSkipAllocation = async (alloc: AllocationItem) => {
    if (!activeCourseId) return;
    try {
      await api.skipAllocation(activeCourseId, alloc.id);
      setUndoBanner(`Skipped "${alloc.lesson_title}" and repacked remaining days.`);
      await loadCourseData(activeCourseId);
    } catch (e: any) {
      showToast(`Skip error: ${e.message}`);
    }
  };

  const handleUndoSchedule = async () => {
    if (!activeCourseId) return;
    try {
      await api.undoSchedule(activeCourseId);
      setUndoBanner(null);
      showToast('Previous schedule restored');
      await loadCourses(activeCourseId);
      await loadCourseData(activeCourseId);
    } catch (e: any) {
      showToast(`Undo error: ${e.message}`);
    }
  };

  const handleQuickUpdateSchedule = async (patch: Partial<Course>) => {
    if (!activeCourseId) return;
    try {
      await api.replanSchedule(activeCourseId, 'normal', patch);
      await loadCourses(activeCourseId);
      await loadCourseData(activeCourseId);
      setUndoBanner('Schedule repacked with updated study preferences.');
    } catch (e: any) {
      showToast(`Update error: ${e.message}`);
    }
  };

  const handleReplan = async (mode: 'normal' | 'compress' = 'normal') => {
    if (!activeCourseId) return;
    try {
      await api.replanSchedule(activeCourseId, mode);
      await loadCourseData(activeCourseId);
      setUndoBanner(
        mode === 'compress'
          ? 'Compressed schedule by dropping deep-dive units.'
          : 'Schedule repacked deterministically.',
      );
    } catch (e: any) {
      showToast(`Replan error: ${e.message}`);
    }
  };

  const handleClusterTopics = async () => {
    if (!activeCourseId) return;
    try {
      const res = await api.clusterTopics(activeCourseId);
      showToast(`Grouped ${res.lessons_updated} videos into ${res.topics_created} structured topics!`);
      await loadCourseData(activeCourseId);
    } catch (e: any) {
      showToast(`Topic grouping error: ${e.message}`);
    }
  };

  const handleRegenerateNotes = async () => {
    const lessonId = activeLesson?.id;
    if (!lessonId) return;
    const revision = studySourcesRevisionRef.current;
    const isCurrent = () => activeLessonIdRef.current === lessonId && studySourcesRevisionRef.current === revision;
    setNotesLoading(true);
    setNotesError(null);
    try {
      const updated = await api.regenerateLessonNotes(lessonId);
      if (!isCurrent()) return;
      setNotes(updated);
      applyLessonTitle(lessonId, updated.lesson_title);
      showToast(updated.generation_mode === 'llm' ? 'Study notes updated' : 'Showing the transcript outline');
    } catch (e: any) {
      if (isCurrent()) setNotesError(e.message);
    } finally {
      if (isCurrent()) setNotesLoading(false);
    }
  };

  const handleSavePersonalNotes = async (text: string) => {
    if (!activeLesson) return;
    await api.savePersonalNotes(activeLesson.id, text);
    setNotes((prev) => prev?.lesson_id === activeLesson.id ? { ...prev, personal_notes: text } : prev);
  };

  const handleAppendToPersonalNotes = async (snippet: string) => {
    if (!activeLesson) return;
    const updated = `${notes?.personal_notes || ''}${snippet}`;
    await handleSavePersonalNotes(updated);
  };

  const allAllocs = useMemo(() => schedule?.days?.flatMap((d) => d.allocations) || [], [schedule]);
  const planComplete = allAllocs.length > 0 && allAllocs.every((item) => item.is_completed);
  const computedPct = allAllocs.length > 0
    ? Math.round((allAllocs.filter((a) => a.is_completed).length / allAllocs.length) * 100)
    : 0;
  const progressPct = schedule?.progress_pct ? Math.round(schedule.progress_pct) : computedPct;
  const remainingMin = schedule?.remaining_effective_minutes
    ?? Math.round(allAllocs.filter((a) => !a.is_completed).reduce((s, a) => s + (a.effective_minutes || 0), 0));

  const currentAllocationIndex = allAllocs.findIndex((item) => item.id === activeAlloc?.id);
  const followingLesson = lessons.slice(lessons.findIndex((lesson) => lesson.id === activeLesson?.id) + 1)
    .find((lesson) => !lesson.is_excluded);
  const nextAllocation = preferLessonRange
    ? allAllocs.find((item) => item.lesson_id === followingLesson?.id && !item.is_completed && !item.is_skipped)
    : allAllocs.slice(currentAllocationIndex + 1).find((item) => !item.is_completed && !item.is_skipped);
  const nextLesson = planComplete ? undefined : preferLessonRange ? followingLesson
    : nextAllocation ? lessons.find((lesson) => lesson.id === nextAllocation.lesson_id)
    : !activeAlloc ? followingLesson : undefined;
  const resumeAllocation = !planComplete && activeAlloc?.is_completed && !nextLesson
    ? allAllocs.find((item) => !item.is_completed && !item.is_skipped)
    : undefined;
  const resumeLesson = resumeAllocation && lessons.find((lesson) => lesson.id === resumeAllocation.lesson_id && !lesson.is_excluded);
  const readingHeadings = useMemo(() => extractMarkdownHeadings(notes?.content_markdown ?? ''), [notes?.content_markdown]);
  const hasVideo = !!(activeLesson?.video_id || activeLesson?.video_url);

  const playingStart = (preferLessonRange ? activeLesson?.start_sec : activeAlloc?.allocated_start_sec ?? activeLesson?.start_sec) ?? 0;
  const playingEnd = preferLessonRange ? activeLesson?.end_sec : activeAlloc?.allocated_end_sec ?? activeLesson?.end_sec;
  const playbackRange = `${activeLesson?.id ?? ''}:${playingStart}:${playingEnd ?? ''}`;
  const videoVisible = hasVideo && !videoHidden && !focusReader;
  if (videoVisible) mountedVideoRange.current = playbackRange;
  else if (!hasVideo || mountedVideoRange.current !== playbackRange) mountedVideoRange.current = null;

  const completeAndContinue = async () => {
    if (!activeCourseId || completing) return;
    setCompleting(true);
    try {
      const update = activeAlloc && !activeAlloc.is_completed
        ? api.toggleAllocation(activeCourseId, activeAlloc.id) : undefined;
      if (nextLesson) selectLesson(nextLesson, nextAllocation ?? null, preferLessonRange);
      await update;
      await loadCourseData(activeCourseId);
    } catch (error: any) {
      showToast(`Could not update progress: ${error.message}`);
    } finally {
      setCompleting(false);
    }
  };

  const planControl = activeCourse && (
    <div className="relative">
    <button
      type="button"
      aria-expanded={planMenuOpen}
      onClick={(event) => {
        const rect = event.currentTarget.getBoundingClientRect();
        setPlanPosition({ left: Math.max(8, Math.min(rect.left, window.innerWidth - 264)), top: rect.bottom + 4 });
        setPlanMenuOpen((open) => !open);
      }}
      className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-card)] px-2.5 py-1.5 text-xs font-semibold text-[var(--fg-primary)] hover:bg-[var(--bg-hover)]"
    >
      Plan <ChevronDown className="h-3.5 w-3.5 text-[var(--fg-muted)]" />
    </button>
    {planMenuOpen && (
      <div
        className="fixed z-40 w-64 overflow-y-auto rounded-xl border border-[var(--border-strong)] bg-[var(--bg-card)] p-1.5 shadow-xl text-xs"
        style={{ ...planPosition, maxHeight: `calc(100dvh - ${planPosition.top + 8}px)` }}
        onMouseLeave={() => setPlanMenuOpen(false)}
      >
        <button
          type="button"
          onClick={() => { setPlanMenuOpen(false); setModal('new-course'); }}
          className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left font-semibold text-[var(--accent-text)] hover:bg-[var(--accent-soft)]"
        >
          <Plus className="h-3.5 w-3.5" /> New Study Goal / Course
        </button>
        <button
          type="button"
          onClick={() => { setPlanMenuOpen(false); setModal('mock_exam'); }}
          className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left hover:bg-[var(--bg-hover)]"
        >
          <GraduationCap className="h-3.5 w-3.5 text-[var(--accent-text)]" /> Timed Mock Exam
        </button>
        <div className="my-1 h-px bg-[var(--border-subtle)]" />
        <button
          type="button"
          onClick={() => { setPlanMenuOpen(false); setModal('edit-course'); }}
          className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left hover:bg-[var(--bg-hover)]"
        >
          <Pencil className="h-3.5 w-3.5 text-[var(--accent-text)]" /> Edit Course & Timings
        </button>
        <button
          type="button"
          onClick={() => { setPlanMenuOpen(false); setModal('diagnostic'); }}
          className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left hover:bg-[var(--bg-hover)]"
        >
          <Zap className="h-3.5 w-3.5 text-[var(--warning)]" /> 2-Min Diagnostic Pre-Test
        </button>
        <button
          type="button"
          onClick={() => { setPlanMenuOpen(false); setModal('syllabus'); }}
          className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left hover:bg-[var(--bg-hover)]"
        >
          <Layers className="h-3.5 w-3.5 text-[var(--accent-text)]" /> University Syllabus Matcher
        </button>
        <button
          type="button"
          onClick={() => { setPlanMenuOpen(false); setModal('curriculum'); }}
          className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left hover:bg-[var(--bg-hover)]"
        >
          <BookOpen className="h-3.5 w-3.5 text-[var(--fg-secondary)]" /> Curriculum Inspector
        </button>
        <div className="my-1 h-px bg-[var(--border-subtle)]" />
        <button
          type="button"
          onClick={async () => {
            setPlanMenuOpen(false);
            setPreparingMsg('Splitting videos into subtitle-based topics & preparing study bundles...');
            try {
              await api.smartPrepareCourse(activeCourse.id, true, true);
              setJobsRevision((value) => value + 1);
              showToast('Subtitle topic review queued');
              await loadCourseData(activeCourse.id);
            } catch (e: any) {
              showToast(`Smart Prepare error: ${e.message}`);
            } finally {
              setPreparingMsg(null);
            }
          }}
          className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left hover:bg-[var(--bg-hover)]"
        >
          <Sparkles className="h-3.5 w-3.5 text-[var(--accent-text)]" /> Smart Topic Split (Subtitles)
        </button>
        <button
          type="button"
          onClick={() => { setPlanMenuOpen(false); handleReplan('normal'); }}
          className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left hover:bg-[var(--bg-hover)]"
        >
          <RefreshCw className="h-3.5 w-3.5 text-[var(--success)]" /> Instant Repack Schedule
        </button>
      </div>
    )}
  </div>
  );

  return (
    <div className="study-shell flex h-dvh w-full flex-col overflow-hidden bg-[var(--bg-canvas)] text-[var(--fg-primary)]">
      {/* TOP COMMAND BAR (matches all 4 mockups + Live Schedule Telemetry!) */}
      <header className="study-topbar no-print flex h-14 shrink-0 items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--bg-card)] px-3 sm:px-4">
        {/* Left: Collapse Rail + Course Selector + Progress + Live Telemetry */}
        <div className="flex min-w-0 items-center gap-2.5">
          <button
            type="button"
            onClick={() => { setFocusReader(false); setLeftCollapsed((c) => !c); }}
            title="Toggle Lesson Syllabus Rail"
            aria-expanded={!leftCollapsed && !focusReader}
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-card)] text-[var(--fg-primary)] hover:bg-[var(--bg-hover)]"
          >
            <Menu className="h-4 w-4" />
          </button>

          <span className="study-brand hidden items-center gap-2 lg:inline-flex">
            <span className="study-brand-mark"><BookOpen size={16} aria-hidden="true" /></span>
            Study Desk
          </span>
          <select
            aria-label="Study course"
            value={activeCourseId || ''}
            onChange={(e) => setActiveCourseId(e.target.value)}
            className="w-full min-w-0 max-w-[175px] truncate sm:max-w-[190px] rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-card)] px-2.5 py-1.5 text-xs font-bold text-[var(--fg-primary)] outline-none focus:border-[var(--accent)]"
          >
            {courses.length === 0 ? (
              <option value="">No courses yet</option>
            ) : (
              courses.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.title}
                </option>
              ))
            )}
          </select>

          {activeCourse && (
            <div className="hidden items-center gap-3 md:flex">
              <div className="flex items-center gap-2">
                <div className="h-1.5 w-14 overflow-hidden xl:w-20 rounded-full bg-[var(--border-subtle)]">
                  <div
                    className="h-full rounded-full bg-[var(--accent)] transition-all"
                    style={{ width: `${progressPct}%` }}
                  />
                </div>
                <span className="whitespace-nowrap text-xs font-semibold text-[var(--fg-secondary)]">
                  {progressPct}% Completed
                </span>
              </div>

              {/* Compact Live Schedule Pill (Zero Overlap at 1280px & 1440px) */}
              <button
                type="button"
                onClick={() => setModal('edit-course')}
                title="Click to edit Exam Date, Pace & Rest Days"
                className="hidden min-w-0 max-w-[260px] truncate items-center gap-2 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-card)] px-3 py-1 text-xs text-[var(--fg-secondary)] hover:border-[var(--accent)] 2xl:inline-flex"
              >
                <span className="shrink-0">
                  <strong className="text-[var(--fg-primary)]">{formatHoursMin(remainingMin)}</strong> left
                </span>
                {schedule?.projected_finish_date && (
                  <span className="shrink-0">
                    · Finish <strong className="text-[var(--success)]">{schedule.projected_finish_date}</strong>
                  </span>
                )}
                {activeCourse.target_date && (
                  <span className="hidden xl:inline shrink-0">
                    · Exam <strong className="text-[var(--accent-text)]">{activeCourse.target_date}</strong>
                  </span>
                )}
              </button>
            </div>
          )}
        </div>

        {/* Right: Whisper-quiet 5-control bar (Cram Sheet, Plan ▾, Focus, Settings, Studio, Theme) */}
        <div className="flex shrink-0 items-center gap-1.5">
          {!activeCourse && (
            <button
              type="button"
              onClick={() => setModal('new-course')}
              className="inline-flex items-center gap-1 rounded-lg bg-[var(--accent)] px-3 py-1.5 text-xs font-semibold text-white shadow-sm hover:bg-[var(--accent-hover)]"
            >
              <Plus className="h-3.5 w-3.5" /> New Goal
            </button>
          )}

          {activeCourse && (
            <button
              type="button"
              onClick={() => setModal('notes')}
              className="inline-flex items-center gap-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-card)] px-2.5 py-1.5 text-xs font-semibold text-[var(--fg-primary)] hover:bg-[var(--bg-hover)]"
            >
              <BookOpen className="h-3.5 w-3.5" /> Notes
            </button>
          )}

          {activeJob && (
            <div role="status" className="hidden lg:inline-flex items-center gap-1.5 rounded-full border border-[var(--accent)]/40 bg-[var(--accent-soft)] px-2.5 py-1 text-xs font-semibold text-[var(--accent-text)]">
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              <span title={activeJob.message} className="max-w-[220px] truncate">{activeJob.message || activeJob.job_type}</span>
              <span>{activeJob.progress_pct ?? 0}%</span>
              <button
                type="button"
                onClick={async () => {
                  await api.cancelJob(activeJob.id).catch(() => {});
                  setActiveJob(null);
                  setJobsRevision((value) => value + 1);
                  showToast('Background job cancelled');
                }}
                title="Cancel background job"
                className="ml-0.5 rounded px-1 hover:bg-[var(--bg-card)]"
              >
                ×
              </button>
            </div>
          )}

          <button
            type="button"
            onClick={() => {
              setFocusReader((prev) => !prev);
            }}
            title="Toggle Focus Reader Mode (F)"
            aria-pressed={focusReader}
            className={`hidden md:inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition ${
              focusReader
                ? 'border-[var(--accent)] bg-[var(--accent)] text-white'
                : 'border-[var(--border-subtle)] bg-[var(--bg-card)] text-[var(--fg-primary)] hover:bg-[var(--bg-hover)]'
            }`}
          >
            Focus
          </button>

          <button
            type="button"
            onClick={() => setModal('settings')}
            title="Settings, AI Keys & Data Portability"
            className="flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-card)] text-[var(--fg-primary)] hover:bg-[var(--bg-hover)]"
          >
            <Settings className="h-3.5 w-3.5" />
          </button>

          <button
            type="button"
            onClick={() => { if (focusReader) { setFocusReader(false); setRightOpen(true); } else { setRightOpen((o) => !o); } }}
            aria-expanded={rightOpen && !focusReader}
            title={rightOpen ? 'Collapse Studio Panel' : 'Open Studio Panel'}
            className="flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-card)] text-[var(--fg-primary)] hover:bg-[var(--bg-hover)]"
          >
            {rightOpen ? <PanelRightClose className="h-3.5 w-3.5" /> : <PanelRightOpen className="h-3.5 w-3.5" />}
          </button>

          <button
            type="button"
            onClick={() => setDark((d) => !d)}
            title="Toggle Warm Paper Light / Deep Graphite Dark"
            className="flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-card)] text-[var(--fg-primary)] hover:bg-[var(--bg-hover)]"
          >
            {dark ? <Sun className="h-3.5 w-3.5 text-amber-400" /> : <Moon className="h-3.5 w-3.5 text-[var(--accent-text)]" />}
          </button>
        </div>
      </header>

      {/* UNDO REPLAN BANNER */}
      {undoBanner && (
        <div className="no-print flex items-center justify-between border-b border-[var(--accent)]/30 bg-[var(--accent-soft)] px-4 py-1.5 text-xs text-[var(--accent-text)]">
          <span className="font-medium">{undoBanner}</span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleUndoSchedule}
              className="inline-flex items-center gap-1 rounded bg-[var(--accent)] px-2.5 py-0.5 font-semibold text-white"
            >
              <Undo2 className="h-3 w-3" /> Undo Change
            </button>
            <button type="button" onClick={() => setUndoBanner(null)} className="px-1 font-bold">
              ✕
            </button>
          </div>
        </div>
      )}

      {preparingMsg && (
        <div className="no-print flex items-center gap-2 border-b border-[var(--accent)]/25 bg-[var(--accent-soft)] px-4 py-1.5 text-xs font-medium text-[var(--accent-text)]">
          <Loader2 className="h-3.5 w-3.5 animate-spin shrink-0" />
          <span>{preparingMsg}</span>
        </div>
      )}

      {/* BEHIND SCHEDULE WARNING BANNER */}
      {schedule?.is_behind_schedule && (
        <div className="no-print flex flex-wrap items-center justify-between gap-2 border-b border-amber-500/30 bg-amber-500/10 px-4 py-1.5 text-xs text-amber-800 dark:text-amber-200">
          <span className="inline-flex items-center gap-1.5 font-medium">
            <AlertTriangle className="h-3.5 w-3.5" />
            {(schedule as any).pace_notice || schedule.behind_message || 'Projected finish date encroaches on your exam revision buffer.'}
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => handleReplan('compress')}
              className="rounded bg-amber-600 px-2.5 py-0.5 font-semibold text-white hover:bg-amber-700"
            >
              Compress (Drop Deep-Dives)
            </button>
            <button
              type="button"
              onClick={() => setModal('edit-course')}
              className="rounded border border-amber-600/40 px-2.5 py-0.5 font-semibold"
            >
              Adjust Timings
            </button>
          </div>
        </div>
      )}

      {/* MAIN 3-ZONE RESIZABLE WORKSPACE */}
      {coursesLoading ? (<div className="flex flex-1 items-center justify-center text-sm text-[var(--fg-muted)]">Loading your study workspace...</div>) : !activeCourse ? (
        <div className="study-empty flex flex-1 items-center justify-center overflow-auto p-5 sm:p-8">
          <section className="study-empty-card">
            <div className="study-empty-mark" aria-hidden="true"><BookOpen size={29} /></div>
            <h1>Your study desk</h1>
            <p>Give your lectures and reading a place to land. Start a course to organize your sources, make a plan, and study one topic at a time.</p>
          <button
            type="button"
            onClick={() => setModal('new-course')}
            className="mt-5 inline-flex items-center gap-2 rounded-xl bg-[var(--accent)] px-5 py-2.5 text-sm font-semibold text-white shadow-sm hover:opacity-90"
          >
            <Plus className="h-4 w-4" /> Create Your First Study Goal
          </button>
          </section>
        </div>
      ) : (
        <div className="study-workspace relative flex min-h-0 flex-1 overflow-hidden">
          {/* ZONE 1: LEFT SYLLABUS RAIL */}
          {!focusReader && <LeftSyllabusRail
            course={activeCourse}
            schedule={schedule}
            lessons={lessons}
            sources={sources}
            activeLessonId={activeLesson?.id || null}
            collapsed={leftCollapsed}
            planControl={planControl}
            width={leftWidth}
            onToggleCollapse={() => setLeftCollapsed((c) => !c)}
            onSelectLesson={selectLesson}
            onToggleComplete={handleToggleComplete}
            onSkipAllocation={handleSkipAllocation}
            onOpenAddSource={() => setModal('add-source')}
            onDeleteSource={async (sid) => {
              await api.deleteSource(activeCourse.id, sid);
              showToast('Source removed');
              refreshStudySources();
              await loadCourseData(activeCourse.id);
            }}
            onOpenSettings={() => setModal('settings')}
          />}

          {/* VERTICAL DRAG SLIDER (Left <-> Center) */}
          {!focusReader && !leftCollapsed && <div className="no-print resizer-v" onMouseDown={startDragLeft} onDoubleClick={() => { setLeftWidth(280); safeStorageSet('lms-left-w', '280'); }} title="Drag to resize, double-click to reset" />}

          {/* ZONE 2: CENTER STUDY STAGE (Top Video + Draggable Horizontal Divider + Bottom Pre-Made Notes!) */}
          <main ref={centerRef} className="study-main flex min-w-0 flex-1 flex-col overflow-hidden bg-[var(--bg-canvas)]">
            {/* Top Video Pane */}
            {mountedVideoRange.current === playbackRange && (
              <div
                hidden={!videoVisible}
                style={{ height: `${videoHeightPct}%` }}
                className="study-video no-print min-h-[180px] max-h-[55vh] shrink-0 p-3"
              >
                <div className="mx-auto h-full max-w-4xl">
                  <YouTubePlayer
                    key={playbackRange}
                    visible={videoVisible}
                    videoId={activeLesson?.video_id}
                    videoUrl={activeLesson?.video_url}
                    startSec={playingStart}
                    endSec={playingEnd}
                    playbackSpeed={activeCourse.playback_speed || 1.25}
                    seekRequest={seekRequest?.lessonId === activeLesson?.id ? seekRequest : null}
                    onRangeEnd={() => setEndedRange(playbackRange)}
                    lessonTitle={activeLesson?.title}
                    onTimeUpdate={setActiveVideoSec}
                  />
                </div>
              </div>
            )}

            {/* HORIZONTAL DRAG SLIDER + Hide Video / Snap Pills (matches image_23084c.jpg!) */}
            {hasVideo && !focusReader && <div
              id="video-notes-splitter"
              className="no-print resizer-h group"
              role="separator" aria-label="Resize video and notes" aria-orientation="horizontal"
              aria-valuemin={18} aria-valuemax={62} aria-valuenow={videoHeightPct} tabIndex={0}
              onKeyDown={(event) => {
                if (event.target !== event.currentTarget || !['ArrowUp', 'ArrowDown', 'Home'].includes(event.key)) return;
                event.preventDefault();
                const value = event.key === 'Home' ? 38 :
                  Math.min(62, Math.max(18, videoHeightPct + (event.key === 'ArrowDown' ? 4 : -4)));
                setVideoHidden(false);
                setVideoHeightPct(value);
                safeStorageSet('lms-vid-h', String(value));
              }}
              onMouseDown={startDragVideo}
              onDoubleClick={() => {
                setVideoHidden(false);
                setVideoHeightPct(38);
                safeStorageSet('lms-vid-h', '38');
              }}
              title="Drag vertically to resize Video vs Notes (double-click to reset)"
            >
              <div
                className="flex items-center gap-1 rounded-full border border-[var(--border-strong)] bg-[var(--bg-card)] px-2 py-0.5 text-xs font-semibold text-[var(--fg-secondary)] shadow-sm"
                onMouseDown={(e) => e.stopPropagation()}
              >
                <button
                  type="button"
                  onClick={() => {
                    setVideoHidden(false);
                    setVideoHeightPct(25);
                    safeStorageSet('lms-vid-h', '25');
                  }}
                  className="rounded px-1.5 py-0.5 hover:bg-[var(--bg-hover)] hover:text-[var(--fg-primary)]"
                >
                  25%
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setVideoHidden(false);
                    setVideoHeightPct(38);
                    safeStorageSet('lms-vid-h', '38');
                  }}
                  className="rounded px-1.5 py-0.5 hover:bg-[var(--bg-hover)] hover:text-[var(--fg-primary)]"
                >
                  38%
                </button>
                <span className="mx-0.5 text-[var(--border-strong)]">|</span>
                {[1, 1.25, 1.5, 2].map((spd) => (
                  <button
                    key={spd}
                    type="button"
                    onClick={() => handleQuickUpdateSchedule({ playback_speed: spd })}
                    className={`rounded px-1.5 py-0.5 text-xs ${
                      (activeCourse.playback_speed || 1.25) === spd
                        ? 'bg-[var(--accent-soft)] font-bold text-[var(--accent-text)]'
                        : 'hover:bg-[var(--bg-hover)] hover:text-[var(--fg-primary)]'
                    }`}
                  >
                    {spd}x
                  </button>
                ))}
                <button
                  type="button"
                  onClick={() => setVideoHidden((h) => !h)}
                  className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[var(--accent-text)] hover:bg-[var(--bg-hover)]"
                >
                  {videoHidden ? <Eye className="h-3 w-3" /> : <EyeOff className="h-3 w-3" />}
                  {videoHidden ? 'Show Video' : 'Hide Video'}
                </button>
              </div>
            </div>}

            {/* Bottom Pre-Made Standalone Structured Notes Pane */}
            <div className="study-reading-pane min-h-0 flex-1 overflow-y-auto px-4 py-6 sm:px-8">
              <div className="study-paper print-only-container mx-auto max-w-3xl">
                {activeLesson ? (
                  <>
                    {/* Lesson Notes Toolbar */}
                    <div className="mb-4 flex items-start justify-between gap-3 border-b border-[var(--border-subtle)] pb-4">
                      <div className="min-w-0 flex-1">
                        <div className="no-print flex flex-wrap items-center gap-2">
                          <button
                            type="button"
                            onClick={async () => {
                              const next = (activeLesson.priority === 'deep-dive' || activeLesson.priority === 'deep_dive') ? 'core' : 'deep-dive';
                              await api.updateLesson(activeCourse.id, activeLesson.id, { priority: next });
                              showToast(`Priority set to ${next === 'core' ? 'Core' : 'Deep-Dive'}`);
                              loadCourseData(activeCourse.id);
                            }}
                            title="Click to toggle Core / Deep-Dive priority"
                            className="rounded-full border border-[var(--border-subtle)] bg-[var(--accent-soft)] px-2 py-0.5 text-xs font-bold uppercase tracking-wider text-[var(--accent-text)]"
                          >
                            {(activeLesson.priority === 'deep-dive' || activeLesson.priority === 'deep_dive') ? 'Deep-Dive' : 'Core'}
                          </button>
                          {activeLesson.chapter_title && activeLesson.chapter_title.trim().toLowerCase() !== activeLesson.title.trim().toLowerCase() && (
                            <span className="truncate text-xs font-semibold uppercase tracking-wider text-[var(--fg-muted)]">
                              {activeLesson.chapter_title} ›
                            </span>
                          )}
                          <span className="text-xs font-medium text-[var(--fg-muted)]">
                            Clip {Math.max(1, lessons.findIndex((l) => l.id === activeLesson.id) + 1)} of {lessons.length}
                          </span>
                          {notes?.generation_mode && (
                            <span className={`rounded-full px-2 py-0.5 text-xs font-semibold ${
                              notes.generation_mode === 'llm'
                                ? 'bg-[var(--success)]/15 text-[var(--success)]'
                                : 'bg-[var(--bg-elevated)] text-[var(--fg-secondary)] border border-[var(--border-subtle)]'
                            }`}>
                              {notes.generation_mode === 'llm' ? 'AI Notes' : 'Transcript Outline'}
                            </span>
                          )}
                        </div>
                        <div className="mt-1 flex items-center gap-1.5">
                          <h1
                            className="study-lesson-title text-[var(--fg-primary)]"
                          >
                            {activeLesson.title}
                          </h1>
                          <button
                            type="button"
                            onClick={() => setModal('edit-lesson')}
                            title="Edit Lesson Details"
                            className="no-print shrink-0 rounded p-1 text-[var(--fg-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--fg-primary)]"
                          >
                            <Pencil className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </div>
                      <div className="no-print flex items-center gap-2 text-xs">
                        <div className="relative">
                          <button
                            type="button"
                            onClick={() => setLessonMenuOpen((o) => !o)}
                            title="More lesson actions"
                            className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-card)] text-[var(--fg-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--fg-primary)]"
                          >
                            <MoreHorizontal className="h-4 w-4" />
                          </button>
                          {lessonMenuOpen && (
                            <div
                              className="absolute right-0 top-9 z-40 w-52 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-card)] p-1.5 shadow-xl text-xs"
                              onMouseLeave={() => setLessonMenuOpen(false)}
                            >
                              {activeAlloc && !activeAlloc.is_completed && (
                                <button
                                  type="button"
                                  onClick={() => { setLessonMenuOpen(false); handleSkipAllocation(activeAlloc); }}
                                  className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left hover:bg-[var(--bg-hover)]"
                                >
                                  <SkipForward className="h-3.5 w-3.5" /> Skip to Later Day
                                </button>
                              )}
                              <button
                                type="button"
                                onClick={async () => {
                                  setLessonMenuOpen(false);
                                  showToast('Fetching subtitles / transcribing...');
                                  try {
                                    const r = await api.transcribeLesson(activeLesson.id);
                                    if (r.retry_at) {
                                      showToast('YouTube limited caption downloads. Retry scheduled. You can also import a transcript.');
                                      setJobsRevision((value) => value + 1);
                                      return;
                                    }
                                    if (!r.success) {
                                      showToast('No captions found. You can import a transcript from Add Source.');
                                      return;
                                    }
                                    showToast(`Transcribed (${r.chunk_count} chunks)`);
                                    await handleRegenerateNotes();
                                  } catch (e: any) {
                                    showToast(`Transcribe failed: ${e.message}`);
                                  }
                                }}
                                className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left hover:bg-[var(--bg-hover)]"
                              >
                                <FileAudio className="h-3.5 w-3.5" /> Re-Transcribe Captions
                              </button>
                              <button
                                type="button"
                                onClick={async () => {
                                  setLessonMenuOpen(false);
                                  showToast('Capturing slide keyframes...');
                                  try {
                                    const frames = await api.captureScreenshots(activeLesson.id);
                                    if (activeLessonIdRef.current === activeLesson.id) setFrames(frames);
                                    showToast(frames.length ? `Captured ${frames.length} slide keyframes` : 'No slide keyframes were available');
                                  } catch (e: any) {
                                    showToast(`Slide capture failed: ${e.message}`);
                                  }
                                }}
                                className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left hover:bg-[var(--bg-hover)]"
                              >
                                <Camera className="h-3.5 w-3.5" /> Capture Slide Keyframes
                              </button>
                              <button
                                type="button"
                                onClick={() => { setLessonMenuOpen(false); handleRegenerateNotes(); }}
                                className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left hover:bg-[var(--bg-hover)]"
                              >
                                <RefreshCw className="h-3.5 w-3.5" /> Regenerate Notes
                              </button>
                              <button
                                type="button"
                                onClick={async () => {
                                  setLessonMenuOpen(false);
                                  if (notes?.content_markdown) {
                                    await handleAppendToPersonalNotes(`\n\n${notes.content_markdown}`);
                                    setStudioTab('notes');
                                    setRightOpen(true);
                                    showToast('Copied to My Notes');
                                  }
                                }}
                                className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left hover:bg-[var(--bg-hover)]"
                              >
                                <Copy className="h-3.5 w-3.5" /> Copy to My Notes
                              </button>
                              <button
                                type="button"
                                onClick={() => {
                                  setLessonMenuOpen(false);
                                  if (!notes?.content_markdown) return;
                                  const blob = new Blob([notes.content_markdown], { type: 'text/markdown' });
                                  const url = URL.createObjectURL(blob);
                                  const a = document.createElement('a');
                                  a.href = url;
                                  a.download = `${activeLesson.title.replace(/[^a-z0-9]+/gi, '_')}.md`;
                                  a.click();
                                  URL.revokeObjectURL(url);
                                }}
                                className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left hover:bg-[var(--bg-hover)]"
                              >
                                <Download className="h-3.5 w-3.5" /> Download Notes (.md)
                              </button>
                              {notes?.content_markdown && !notesLoading && (
                                <a
                                  href={`/api/lessons/${encodeURIComponent(activeLesson.id)}/notes/archive`}
                                  download="study-notes.zip"
                                  onClick={() => setLessonMenuOpen(false)}
                                  className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left hover:bg-[var(--bg-hover)]"
                                >
                                  <Download className="h-3.5 w-3.5" /> Download Offline Notes (.zip)
                                </a>
                              )}
                              <button
                                type="button"
                                onClick={() => { setLessonMenuOpen(false); window.print(); }}
                                className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left hover:bg-[var(--bg-hover)]"
                              >
                                <Printer className="h-3.5 w-3.5" /> Print Notes
                              </button>
                            </div>
                          )}
                        </div>                      </div>
                    </div>

                    {readingHeadings.length > 0 && !notesLoading && (
                      <nav aria-label="In these notes" className="study-section-nav no-print">
                        <span>On this page</span>
                        {readingHeadings.map((heading) => (
                          <button key={heading.id} type="button"
                            onClick={() => centerRef.current?.querySelector(`#sec-${heading.id}`)?.scrollIntoView({ block: 'start' })}>
                            {heading.text}
                          </button>
                        ))}
                      </nav>
                    )}
                    {notesLoading ? (
                      <div className="flex h-44 items-center justify-center gap-2 text-xs text-[var(--fg-secondary)]">
                        <Loader2 className="h-5 w-5 animate-spin text-[var(--accent-text)]" />
                        Preparing study notes…
                      </div>
                    ) : notesError ? (
                      <div className="space-y-3 py-6 text-sm" role="alert">
                        <p>Could not load study notes. {notesError}</p>
                        <button type="button" className="study-primary" onClick={handleRegenerateNotes}>Retry notes</button>
                      </div>
                    ) : (
                      <MarkdownView
                        markdown={
                          (notes?.content_markdown || '').replace(/^#\s+[^\n]+\n+/, '') ||
                          'Study notes will appear here after the source is ready.'
                        }
                        onSeekTimestamp={hasVideo ? handleSeekTimestamp : undefined}
                        activeTimeSec={hasVideo ? activeVideoSec : undefined}
                        onExplainSelection={(selText) => {
                          setFocusReader(false);
                          setRightOpen(true);
                          setExternalAskPrompt({ text: selText, ts: Date.now() });
                        }}
                        onSaveSelectionToNotes={async (selText) => {
                          await handleAppendToPersonalNotes(`\n- ${selText}\n`);
                          showToast('Saved highlight to My Notes');
                        }}
                      />
                    )}
                    {frames.length > 0 && (
                      <section aria-label="Captured slides" className="mt-6">
                        <h2 className="text-lg font-semibold">Captured slides</h2>
                        <div className="mt-3 grid gap-3 sm:grid-cols-2">
                          {frames.map((frame) => (
                            <figure key={frame.id} className="overflow-hidden rounded-lg border border-[var(--border-subtle)]">
                              <img loading="lazy" src={frame.url} alt={frame.caption} className="w-full" />
                              <figcaption className="p-2 text-sm">{frame.caption}</figcaption>
                              <button type="button" className="no-print m-2 rounded-md border border-[var(--border-strong)] px-2 py-1 text-xs"
                                onClick={async () => {
                                  try {
                                    await handleAppendToPersonalNotes(`\n\n### ${frame.caption} [${frame.formatted_time}]\n\n![${frame.caption}](${frame.url})\n`);
                                    setStudioTab('notes');
                                    setRightOpen(true);
                                    showToast('Saved frame to My Notes');
                                  } catch (error) {
                                    showToast(error instanceof Error ? error.message : 'Could not save frame');
                                  }
                                }}>Save frame to My Notes</button>
                            </figure>
                          ))}
                        </div>
                      </section>
                    )}
                  </>
                ) : (
                  <div className="py-16 text-center text-sm text-[var(--fg-secondary)]">
                    Select a lesson from the left syllabus rail to start studying.
                  </div>
                )}
              </div>
            </div>
            {activeLesson && (activeAlloc || nextLesson || planComplete) && (
              <footer className="study-momentum no-print">
                <div className="min-w-0">
                  {nextLesson && <><span>Up next</span><strong title={nextLesson.title}>{nextLesson.title}</strong></>}
                  {planComplete && <strong>Study plan complete</strong>}
                  {!planComplete && !nextLesson && activeAlloc?.is_completed && <strong>Session complete</strong>}
                </div>
                {!planComplete && (!activeAlloc?.is_completed || nextLesson) && (
                  <button type="button" className="study-primary shrink-0" onClick={completeAndContinue} disabled={completing}>
                    {endedRange === playbackRange && nextLesson && nextLesson.id !== activeLesson.id
                      ? 'Next topic'
                      : activeAlloc?.is_completed || !activeAlloc ? 'Continue' : nextLesson ? 'Mark Complete & Continue' : 'Mark Complete'}
                    {nextLesson ? <ArrowRight size={15} aria-hidden="true" /> : <CheckCircle2 size={15} aria-hidden="true" />}
                  </button>
                )}
                {resumeLesson && resumeAllocation && (
                  <button type="button" className="study-primary shrink-0"
                    onClick={() => selectLesson(resumeLesson, resumeAllocation)}>
                    Resume study plan <ArrowRight size={15} aria-hidden="true" />
                  </button>
                )}
                {activeAlloc?.is_completed && <button type="button" className="study-icon-button" title="Mark incomplete"
                  onClick={() => handleToggleComplete(activeAlloc)}><Undo2 size={16} /></button>}
              </footer>
            )}
          </main>

          {/* VERTICAL DRAG SLIDER (Center <-> Right Studio) */}
          {rightOpen && !focusReader && <div id="studio-splitter" className="no-print resizer-v study-studio-splitter"
            role="separator" aria-label="Resize Studio" aria-orientation="vertical"
            aria-valuemin={290} aria-valuemax={560} aria-valuenow={rightWidth} tabIndex={0}
            onKeyDown={(event) => {
              if (!['ArrowLeft', 'ArrowRight', 'Home'].includes(event.key)) return;
              event.preventDefault();
              const value = event.key === 'Home' ? 370 :
                Math.min(560, Math.max(290, rightWidth + (event.key === 'ArrowLeft' ? 24 : -24)));
              setRightWidth(value);
              safeStorageSet('lms-right-w', String(value));
            }}
            onMouseDown={startDragRight} onDoubleClick={() => { setRightWidth(370); safeStorageSet('lms-right-w', '370'); }} title="Drag to resize, double-click to reset" />}

          {/* ZONE 3: RIGHT FULL-HEIGHT TABBED STUDIO PANEL */}
          {rightOpen && !focusReader && (
            <RightStudioPanel
              key={activeCourse.id}
              courseId={activeCourse.id}
              sourcesRevision={studySourcesRevision}
              activeLesson={activeLesson}
              lessons={lessons}
              activeTab={studioTab}
              onTabChange={setStudioTab}
              width={rightWidth}
              currentTimeSec={activeVideoSec}
              personalNotes={notes?.personal_notes || ''}
              onSavePersonalNotes={handleSavePersonalNotes}
              onAppendToPersonalNotes={handleAppendToPersonalNotes}
              onSeekTimestamp={handleSeekTimestamp}
              externalAskPrompt={externalAskPrompt}
              onAskPromptHandled={() => setExternalAskPrompt(null)}
              onScheduleChanged={() => loadCourseData(activeCourse.id)}
              onToast={showToast}
            />
          )}
        </div>
      )}

      {/* MODALS */}
      {modal === 'new-course' && (
        <NewCourseModal
          onClose={() => setModal(null)}
          onCreated={(cid) => loadCourses(cid)}
          onToast={showToast}
        />
      )}
      {modal === 'edit-course' && activeCourse && (
        <EditCourseModal
          course={activeCourse}
          onClose={() => setModal(null)}
          onSaved={(finishChange) => {
            setUndoBanner(finishChange || 'Schedule repacked');
            loadCourses(activeCourse.id);
            loadCourseData(activeCourse.id);
          }}
          onDeleted={() => loadCourses()}
          onToast={showToast}
        />
      )}
      {modal === 'add-source' && activeCourse && (
        <AddSourceModal
          courseId={activeCourse.id}
          onClose={() => setModal(null)}
          onAdded={() => {
            loadCourseData(activeCourse.id);
            setJobsRevision((value) => value + 1);
            refreshStudySources();
          }}
          onToast={showToast}
        />
      )}
      {modal === 'notes' && activeCourse && (
        <NotesModal
          key={activeCourse.id}
          courseId={activeCourse.id}
          activeLesson={activeLesson}
          lessons={lessons}
          onClose={() => setModal(null)}
          onOpenCram={() => setModal('cram')}
          onOpenLesson={(lesson, seconds) => {
            if (seconds != null) handleSeekTimestamp(seconds, lesson.id);
            else selectLesson(lesson, null, true);
            setModal(null);
          }}
        />
      )}
      {modal === 'cram' && activeCourse && (
        <CramSheetModal
          courseId={activeCourse.id}
          onClose={() => setModal(null)}
          onSeekTimestamp={handleSeekTimestamp}
          onToast={showToast}
          lessons={lessons}
          sources={sources}
        />
      )}
      {(modal === 'diagnostic' || modal === 'mock_exam') && activeCourse && (
        <ExamModal
          courseId={activeCourse.id}
          mode={modal}
          onClose={() => setModal(null)}
          onSeekTimestamp={handleSeekTimestamp}
          onScheduleChanged={() => loadCourseData(activeCourse.id)}
          onToast={showToast}
        />
      )}
      {modal === 'syllabus' && activeCourse && (
        <SyllabusModal
          courseId={activeCourse.id}
          onClose={() => setModal(null)}
          onApplied={() => loadCourseData(activeCourse.id)}
          onToast={showToast}
        />
      )}
      {modal === 'settings' && (
        <SettingsModal
          courseId={activeCourseId}
          onClose={() => setModal(null)}
          onToast={showToast}
        />
      )}


      {modal === 'curriculum' && activeCourse && (
        <CurriculumDrawerModal
          courseId={activeCourse.id}
          lessons={lessons}
          onClose={() => setModal(null)}
          onUpdated={() => loadCourseData(activeCourse.id)}
          onOpenSyllabus={() => setModal('syllabus')}
          onToast={showToast}
        />
      )}
      {modal === 'edit-lesson' && activeCourse && activeLesson && (
        <EditLessonModal
          courseId={activeCourse.id}
          lesson={activeLesson}
          sources={sources}
          onClose={() => setModal(null)}
          onSaved={() => {
            loadCourseData(activeCourse.id);
            refreshStudySources();
          }}
          onToast={showToast}
        />
      )}
      {modal === 'cmdk' && (
        <CommandPaletteModal
          lessons={lessons}
          onClose={() => setModal(null)}
          onSelectLesson={(les) => {
            const matchedAlloc = schedule?.days?.flatMap((d) => d.allocations).find((a) => a.lesson_id === les.id) || null;
            selectLesson(les, matchedAlloc);
          }}
          onAction={(act) => {
            if (act === 'theme') {
              setDark((d) => !d);
              setModal(null);
            } else if (act === 'cluster') {
              setModal(null);
              handleClusterTopics();
            } else {
              setModal(act as any);
            }
          }}
        />
      )}

      {/* SUBTLE TOAST */}
      {toast && (
        <div className="no-print fixed bottom-4 left-1/2 z-50 -translate-x-1/2 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-card)] px-4 py-2 text-xs font-semibold text-[var(--fg-primary)] shadow-xl">
          {toast}
        </div>
      )}
    </div>
  );
};

export default App;
