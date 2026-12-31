(() => {
  const H = window.__heavy = { act: "boot", split: "", frames: [], events: [] };
  const src = (u) => String(u || "").split("/").pop().split("?")[0];
  try {
    new PerformanceObserver((l) => {
      for (const e of l.getEntries()) H.frames.push({
        t: e.startTime, ms: e.duration, blocking: e.blockingDuration, render: e.renderStart, style: e.styleAndLayoutStart,
        scripts: e.scripts.map((s) => ({ ms: s.duration, forced: s.forcedStyleAndLayoutDuration, by: s.invoker, type: s.invokerType,
          at: `${s.sourceFunctionName || "?"}@${src(s.sourceURL)}:${s.sourceCharPosition}` })).sort((a, b) => b.ms - a.ms).slice(0, 3),
      });
    }).observe({ type: "long-animation-frame", buffered: true });
    new PerformanceObserver((l) => {
      for (const e of l.getEntries()) if (e.interactionId) H.events.push({ t: e.startTime, ms: e.duration, name: e.name,
        input: e.processingStart - e.startTime, proc: e.processingEnd - e.processingStart });
    }).observe({ type: "event", durationThreshold: 16, buffered: true });
  } catch {}
})();
