/* Local synthetic media adapter used exclusively by the demo launcher. */
window.YT = { Player: class {
  constructor(element, options) {
    this.root = element;
    this.caption = document.createElement('p');
    this.audio = document.createElement('audio');
    this.root.style.cssText = 'height:100%;display:grid;place-content:center;gap:12px;text-align:center;color:white';
    this.audio.controls = true;
    this.audio.src = '/demo/timeline.wav';
    this.audio.setAttribute('aria-label', 'Synthetic lesson timeline');
    this.root.append(this.caption, this.audio);
    this.cueVideoById({ videoId: options.videoId, startSeconds: options.playerVars?.start || 0 });
    this.audio.addEventListener('timeupdate', () => this.render());
    this.audio.addEventListener('ended', () => options.events.onStateChange?.({ data: 0, target: this }));
    queueMicrotask(() => options.events.onReady({ target: this }));
  }
  render() {
    const seconds = Math.floor(this.audio.currentTime);
    const topic = this.id === 'synthetic01'
      ? seconds >= 65 ? 'Verify two reference readings' : 'Subtract 4 from 29 to get 25'
      : seconds >= 80 ? 'Filter mesh measures 31 micrometres' : seconds >= 42
        ? 'Pressure hold lasts 73 seconds' : 'Inlet valve opens at 17 degrees';
    this.caption.textContent = `Synthetic timeline (silent) · ${topic}`;
  }
  cueVideoById(options) {
    this.id = options.videoId;
    this.audio.pause();
    this.seekTo(options.startSeconds || 0);
  }
  seekTo(seconds) { this.audio.currentTime = seconds; this.render(); }
  playVideo() { this.audio.play().catch(() => {}); }
  pauseVideo() { this.audio.pause(); }
  setPlaybackRate(rate) { this.audio.playbackRate = rate; }
  getPlayerState() { return this.audio.paused ? 2 : 1; }
  getCurrentTime() { return this.audio.currentTime; }
  destroy() { this.audio.pause(); this.root.remove(); }
}};
