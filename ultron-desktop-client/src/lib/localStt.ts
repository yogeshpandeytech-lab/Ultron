/**
 * Local / offline Speech-to-Text helper using the browser/WebView SpeechRecognition API.
 * Provides instant dictation and offline voice fallback when the backend STT is unreachable.
 */

interface SpeechRecognitionLike {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  onresult: ((ev: { results: ArrayLike<ArrayLike<{ transcript: string }> & { isFinal?: boolean }> }) => void) | null;
  onerror: ((ev: { error?: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
}

function getRecognitionCtor(): (new () => SpeechRecognitionLike) | null {
  if (typeof window === "undefined") return null;
  const w = window as unknown as {
    SpeechRecognition?: new () => SpeechRecognitionLike;
    webkitSpeechRecognition?: new () => SpeechRecognitionLike;
  };
  return w.SpeechRecognition || w.webkitSpeechRecognition || null;
}

export function isLocalSttSupported(): boolean {
  return getRecognitionCtor() !== null;
}

export function startLocalRecognition(opts: {
  lang?: string;
  onInterim?: (text: string) => void;
  onFinal: (text: string) => void;
  onError?: (reason: string) => void;
  onEnd?: () => void;
}): (() => void) | null {
  const Ctor = getRecognitionCtor();
  if (!Ctor) return null;

  const rec = new Ctor();
  rec.lang = opts.lang || "en-IN";
  rec.interimResults = true;
  rec.continuous = false;

  let finalTranscript = "";
  rec.onresult = (ev) => {
    let interim = "";
    for (let i = 0; i < ev.results.length; i++) {
      const res = ev.results[i];
      const text = res[0]?.transcript || "";
      if (res.isFinal) {
        finalTranscript += text + " ";
      } else {
        interim += text;
      }
    }
    if (interim.trim()) opts.onInterim?.(interim.trim());
  };

  rec.onerror = (ev) => {
    opts.onError?.(ev.error || "speech-error");
  };

  rec.onend = () => {
    const clean = finalTranscript.trim();
    if (clean) opts.onFinal(clean);
    opts.onEnd?.();
  };

  rec.start();
  return () => {
    try {
      rec.stop();
    } catch {
      // ignore stop errors
    }
  };
}
