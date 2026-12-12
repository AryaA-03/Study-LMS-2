import React, { useEffect, useRef, useState } from 'react';
import { ExternalLink, PlayCircle } from 'lucide-react';

declare global {
  interface Window {
    YT?: any;
    onYouTubeIframeAPIReady?: () => void;
  }
}

interface YouTubePlayerProps {
  visible?: boolean;
  videoId?: string | null;
  videoUrl?: string | null;
  startSec?: number;
  endSec?: number;
  playbackSpeed?: number;
  seekRequest?: { sec: number; ts: number } | null;
  lessonTitle?: string;
  onTimeUpdate?: (sec: number) => void;
  onRangeEnd?: () => void;
}

let ytApiPromise: Promise<void> | null = null;
function loadYTApi(): Promise<void> {
  if (window.YT && window.YT.Player) return Promise.resolve();
  if (ytApiPromise) return ytApiPromise;
  ytApiPromise = new Promise((resolve) => {
    const prev = window.onYouTubeIframeAPIReady;
    window.onYouTubeIframeAPIReady = () => {
      if (prev) prev();
      resolve();
    };
    if (!document.querySelector('script[src*="youtube.com/iframe_api"]')) {
      const tag = document.createElement('script');
      tag.src = 'https://www.youtube.com/iframe_api';
      document.head.appendChild(tag);
    }
  });
  return ytApiPromise;
}

export function extractVideoId(videoId?: string | null, videoUrl?: string | null): string | null {
  if (videoId && /^[a-zA-Z0-9_-]{11}$/.test(videoId)) return videoId;
  if (!videoUrl) return null;
  const m = videoUrl.match(/(?:v=|youtu\.be\/|embed\/)([a-zA-Z0-9_-]{11})/);
  return m ? m[1] : null;
}

export const YouTubePlayer: React.FC<YouTubePlayerProps> = ({
  visible: paneVisible = true,
  videoId,
  videoUrl,
  startSec = 0,
  endSec,
  playbackSpeed = 1.0,
  seekRequest,
  lessonTitle,
  onTimeUpdate,
  onRangeEnd,
}) => {
  const containerRef = useRef<HTMLDivElement>(null);
  const playerRef = useRef<any>(null);
  const readyRef = useRef(false);
  const pendingSeekRef = useRef<number | null>(null);
  const attemptRef = useRef<{ seconds: number; deadline: number; firstTime?: number } | null>(null);
  const requestedTimeRef = useRef(startSec);
  const freshStartRef = useRef<number | null>(null);
  const reachedEndRef = useRef(false);
  const isVisible = useRef(paneVisible);
  isVisible.current = paneVisible;
  const hiddenPlayback = useRef<{ wasPlaying: boolean; seek: typeof seekRequest } | null>(null);
  const rangeEndCallback = useRef(onRangeEnd);
  rangeEndCallback.current = onRangeEnd;

  const signalRangeEnd = () => {
    if (reachedEndRef.current) return;
    reachedEndRef.current = true;
    attemptRef.current = null;
    rangeEndCallback.current?.();
  };
  const [embedError, setEmbedError] = useState(false);
  const [retryCount, setRetryCount] = useState(0);

  const destroyPlayer = () => {
    try {
      playerRef.current?.destroy();
    } catch {
      // The iframe may already have been removed.
    }
    playerRef.current = null;
    readyRef.current = false;
  };

  const startAttempt = (seconds: number) => {
    requestedTimeRef.current = seconds;
    attemptRef.current = { seconds, deadline: performance.now() + 12000 };
  };

  const resolvedId = extractVideoId(videoId, videoUrl);

  useEffect(() => {
    setEmbedError(false);
    reachedEndRef.current = false;
    const freshStart = freshStartRef.current;
    freshStartRef.current = null;
    if (freshStart !== null) {
      destroyPlayer();
      pendingSeekRef.current = null;
    } else {
      requestedTimeRef.current = startSec;
      attemptRef.current = null;
    }
    if (!resolvedId) {
      destroyPlayer();
      return;
    }

    let cancelled = false;
    const initialize = () => {
      if (cancelled || !containerRef.current) return;
      if (playerRef.current && readyRef.current) {
        try {
          playerRef.current.cueVideoById({
            videoId: resolvedId,
            startSeconds: startSec || 0,
            ...(endSec && endSec > (startSec || 0) ? { endSeconds: endSec } : {}),
          });
          if (playbackSpeed) playerRef.current.setPlaybackRate(playbackSpeed);
          return;
        } catch {
          destroyPlayer();
        }
      }

      destroyPlayer();
      containerRef.current.replaceChildren();
      const mountEl = document.createElement('div');
      containerRef.current.appendChild(mountEl);

      playerRef.current = new window.YT.Player(mountEl, {
        width: '100%',
        height: '100%',
        videoId: resolvedId,
        playerVars: {
          rel: 0,
          modestbranding: 1,
          origin: window.location.origin,
          start: Math.floor(freshStart ?? startSec),
          ...(endSec && endSec > (startSec || 0) ? { end: Math.floor(endSec) } : {}),
        },
        events: {
          onReady: (ev: any) => {
            if (ev.target !== playerRef.current) return;
            readyRef.current = true;
            try {
              if (playbackSpeed) ev.target.setPlaybackRate(playbackSpeed);
              if (!isVisible.current) return;
              // A newer citation may arrive while the retry iframe is loading.
              if (pendingSeekRef.current !== null) {
                ev.target.seekTo(pendingSeekRef.current, true);
                pendingSeekRef.current = null;
                ev.target.playVideo();
              } else if (freshStart !== null) {
                ev.target.playVideo();
              }
            } catch {
              // ignore
            }
          },
          onStateChange: (event: any) => {
            if (event.target === playerRef.current && event.data === 0) signalRangeEnd();
          },
          onError: (event: any) => {
            if (event.target !== playerRef.current) return;
            attemptRef.current = null;
            setEmbedError(true);
          },
        },
      });
    };
    if (window.YT?.Player) initialize();
    else loadYTApi().then(initialize);

    return () => {
      cancelled = true;
    };
  }, [resolvedId, startSec, endSec, retryCount]);

  useEffect(() => destroyPlayer, []);

  useEffect(() => {
    if (!paneVisible) return;
    const timer = window.setInterval(() => {
      try {
        const player = readyRef.current ? playerRef.current : null;
        const playing = player?.getPlayerState() === 1;
        const cur: number = playing ? player.getCurrentTime() || 0 : 0;
        const attempt = attemptRef.current;
        if (playing && endSec != null && endSec > startSec && cur >= endSec) {
          player.pauseVideo();
          onTimeUpdate?.(endSec);
          signalRangeEnd();
        } else if (playing) {
          onTimeUpdate?.(Math.floor(cur));
        }
        if (attemptRef.current && attempt) {
          if (playing && Math.abs(cur - attempt.seconds) < 8) {
            attempt.firstTime ??= cur;
            if (cur > attempt.firstTime + 0.2) attemptRef.current = null;
          }
          if (attemptRef.current && performance.now() >= attempt.deadline) {
            attemptRef.current = null;
            player?.pauseVideo();
            setEmbedError(true);
          }
        }
      } catch {
        // ignore
      }
    }, 250);
    return () => window.clearInterval(timer);
  }, [paneVisible, endSec, startSec, onTimeUpdate]);

  useEffect(() => {
    if (playerRef.current && readyRef.current && playbackSpeed) {
      try {
        playerRef.current.setPlaybackRate(playbackSpeed);
      } catch {
        // ignore
      }
    }
  }, [playbackSpeed]);

  useEffect(() => {
    const player = readyRef.current ? playerRef.current : null;
    try {
      if (!paneVisible) {
        hiddenPlayback.current ??= { wasPlaying: player?.getPlayerState() === 1, seek: seekRequest };
        attemptRef.current = null;
        pendingSeekRef.current = null;
        player?.pauseVideo();
        return;
      }
      const hidden = hiddenPlayback.current;
      hiddenPlayback.current = null;
      if (hidden?.wasPlaying && hidden.seek === seekRequest) player?.playVideo();
    } catch {
      // The frame may no longer be available.
    }
  }, [paneVisible, seekRequest]);

  useEffect(() => {
    if (!seekRequest || !isVisible.current) return;
    reachedEndRef.current = false;
    startAttempt(seekRequest.sec);
    if (embedError) {
      freshStartRef.current = seekRequest.sec;
      setRetryCount((count) => count + 1);
    } else if (playerRef.current && readyRef.current) {
      try {
        playerRef.current.seekTo(seekRequest.sec, true);
        playerRef.current.playVideo();
      } catch {
        pendingSeekRef.current = seekRequest.sec;
      }
    } else {
      pendingSeekRef.current = seekRequest.sec;
    }
  }, [seekRequest]);

  if (!resolvedId) {
    return (
      <div className="flex h-full w-full flex-col items-center justify-center rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4 text-center">
        <PlayCircle className="mb-2 h-8 w-8 text-[var(--fg-muted)]" />
        <p className="text-sm font-medium text-[var(--fg-primary)]">{lessonTitle || 'Select a lesson to begin'}</p>
        <p className="mt-1 text-xs text-[var(--fg-secondary)]">
          This lesson is a reading / PDF / manual transcript unit — study directly in the structured notes below.
        </p>
      </div>
    );
  }

  const watchHref = `https://www.youtube.com/watch?v=${resolvedId}&t=${Math.floor(seekRequest?.sec ?? startSec)}s`;

  return (
    <div className="flex h-full min-h-0 w-full flex-col">
      {!embedError && (
        <div className="mb-1 flex shrink-0 justify-end">
          <a
            href={watchHref}
            target="_blank"
            rel="noreferrer"
            className="inline-flex min-h-6 items-center gap-1 rounded px-2 text-xs font-medium text-[var(--accent-text)] hover:bg-[var(--bg-hover)] hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[var(--accent)]"
          >
            Open on YouTube <ExternalLink size={12} aria-hidden="true" />
          </a>
        </div>
      )}
      <div className="relative min-h-0 flex-1 overflow-hidden rounded-xl bg-black shadow-sm">
        <div ref={containerRef} className={embedError ? 'hidden' : 'h-full w-full'} />
        {embedError && (
          <div role="status" className="flex h-full w-full flex-col items-center justify-center gap-2 bg-[var(--bg-card)] p-4 text-center">
            <p className="font-medium text-[var(--fg-primary)]">YouTube playback did not start here</p>
            <div className="flex flex-wrap justify-center gap-2">
              <button type="button" className="rounded-md border border-[var(--border-strong)] px-3 py-2 text-sm font-medium" onClick={() => {
                const seconds = requestedTimeRef.current;
                startAttempt(seconds);
                freshStartRef.current = seconds;
                setRetryCount((count) => count + 1);
              }}>Retry in Study Desk</button>
              <a
                href={watchHref}
                target="_blank"
                rel="noreferrer"
                className="study-primary"
              >Open on YouTube at this time <ExternalLink size={14} aria-hidden="true" /></a>
            </div>
            <p className="text-sm text-[var(--fg-secondary)]">On YouTube, stop at the end of this topic and return here to continue.</p>
          </div>
        )}
      </div>
    </div>
  );
};
