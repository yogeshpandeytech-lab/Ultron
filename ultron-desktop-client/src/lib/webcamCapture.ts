/**
 * Stops every track on a MediaStream safely.
 */
export function stopMediaStream(stream: MediaStream | null | undefined): void {
  if (!stream) return;
  for (const track of stream.getTracks()) {
    try {
      track.stop();
    } catch {
      // Ignore already-stopped tracks
    }
  }
}

export interface CaptureOptions {
  signal?: AbortSignal;
  onStreamAcquired?: (stream: MediaStream) => void;
  onStreamReleased?: () => void;
}

/**
 * Opens the local webcam briefly, captures 1 JPEG frame as a base64 string (without data URL prefix),
 * and immediately stops all MediaStreamTracks in a finally block.
 */
export async function captureSingleWebcamFrame(options: CaptureOptions = {}): Promise<string> {
  const { signal, onStreamAcquired, onStreamReleased } = options;

  if (signal?.aborted) {
    throw new DOMException("Webcam capture aborted", "AbortError");
  }
  if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
    throw new Error("Webcam API (navigator.mediaDevices.getUserMedia) is unavailable in this environment.");
  }

  let stream: MediaStream | null = null;
  let video: HTMLVideoElement | null = null;

  const abortHandler = () => {
    stopMediaStream(stream);
  };
  signal?.addEventListener("abort", abortHandler, { once: true });

  try {
    stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: "user", width: { ideal: 640 }, height: { ideal: 480 } },
      audio: false,
    });

    if (signal?.aborted) {
      throw new DOMException("Webcam capture aborted", "AbortError");
    }

    onStreamAcquired?.(stream);

    video = document.createElement("video");
    video.muted = true;
    video.playsInline = true;
    video.srcObject = stream;

    await new Promise<void>((resolve, reject) => {
      if (!video) return reject(new Error("Video element missing"));
      const onLoaded = () => {
        cleanupListeners();
        resolve();
      };
      const onError = () => {
        cleanupListeners();
        reject(new Error("Failed to read video stream metadata"));
      };
      const onAbort = () => {
        cleanupListeners();
        reject(new DOMException("Webcam capture aborted", "AbortError"));
      };
      const cleanupListeners = () => {
        video?.removeEventListener("loadeddata", onLoaded);
        video?.removeEventListener("error", onError);
        signal?.removeEventListener("abort", onAbort);
      };
      video.addEventListener("loadeddata", onLoaded, { once: true });
      video.addEventListener("error", onError, { once: true });
      signal?.addEventListener("abort", onAbort, { once: true });
      void video.play().catch(() => {
        // Some headless/WebView environments resolve loadeddata without explicit play()
      });
    });

    if (signal?.aborted) {
      throw new DOMException("Webcam capture aborted", "AbortError");
    }

    const width = video.videoWidth || 640;
    const height = video.videoHeight || 480;
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d");
    if (!ctx) {
      throw new Error("Canvas 2D context unavailable");
    }
    ctx.drawImage(video, 0, 0, width, height);

    const dataUrl = canvas.toDataURL("image/jpeg", 0.85);
    const commaIdx = dataUrl.indexOf(",");
    return commaIdx >= 0 ? dataUrl.slice(commaIdx + 1) : dataUrl;
  } finally {
    signal?.removeEventListener("abort", abortHandler);
    if (video) {
      try {
        video.pause();
        video.srcObject = null;
      } catch {
        // Ignore cleanup errors
      }
    }
    stopMediaStream(stream);
    onStreamReleased?.();
  }
}
