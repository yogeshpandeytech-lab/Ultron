"""
Neural Voice Activity Detection (VAD) Gate (ULT-112).

Uses `silero_vad` when installed and available, with a deterministic numpy
RMS + zero-crossing-rate + minimum-speech-duration fallback so short transient
noise bursts are reliably rejected without crashing when `silero_vad` is absent.
"""

from __future__ import annotations

import logging
import wave
from dataclasses import dataclass
from io import BytesIO
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class VADResult:
    is_speech: bool
    backend: str
    speech_ms: float
    rms: float
    zcr: float
    confidence: float
    reason: str


def _decode_audio(
    audio: bytes | bytearray | np.ndarray,
    sample_rate: int,
) -> tuple[np.ndarray, int]:
    """Converts PCM16/WAV bytes or numpy array into float32 mono samples in [-1, 1]."""
    if isinstance(audio, np.ndarray):
        samples = np.asarray(audio)
        if samples.ndim > 1:
            samples = np.mean(samples, axis=1)
        if np.issubdtype(samples.dtype, np.integer):
            samples = samples.astype(np.float32) / 32768.0
        else:
            samples = samples.astype(np.float32)
        return np.clip(samples, -1.0, 1.0), sample_rate

    raw = bytes(audio)
    if not raw:
        return np.zeros(0, dtype=np.float32), sample_rate

    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
        try:
            with wave.open(BytesIO(raw), "rb") as wf:
                sr = wf.getframerate() or sample_rate
                channels = wf.getnchannels() or 1
                sampwidth = wf.getsampwidth()
                frames = wf.readframes(wf.getnframes())
            if sampwidth == 2:
                pcm = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
            elif sampwidth == 1:
                pcm = (np.frombuffer(frames, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
            else:
                pcm = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
            if channels > 1 and pcm.size >= channels:
                pcm = pcm[: (pcm.size // channels) * channels].reshape(-1, channels).mean(axis=1)
            return np.clip(pcm, -1.0, 1.0), sr
        except Exception as exc:
            logger.debug("WAV parse failed in VAD gate (%s); treating as raw PCM16.", exc)

    even_len = len(raw) - (len(raw) % 2)
    if even_len <= 0:
        return np.zeros(0, dtype=np.float32), sample_rate
    pcm = np.frombuffer(raw[:even_len], dtype=np.int16).astype(np.float32) / 32768.0
    return np.clip(pcm, -1.0, 1.0), sample_rate


def _frame_zcr(frame: np.ndarray) -> float:
    if frame.size < 2:
        return 0.0
    signs = np.signbit(frame)
    crossings = np.count_nonzero(signs[1:] != signs[:-1])
    return float(crossings) / float(frame.size - 1)


class NeuralVADGate:
    """
    Voice Activity Detection gate rejecting silence and short transient noise bursts.
    """

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        rms_threshold: float = 0.015,
        min_speech_ms: float = 200.0,
        frame_ms: float = 20.0,
        min_zcr: float = 0.005,
        max_zcr: float = 0.35,
        use_silero: bool = True,
    ) -> None:
        self.sample_rate = sample_rate
        self.rms_threshold = rms_threshold
        self.min_speech_ms = min_speech_ms
        self.frame_ms = frame_ms
        self.min_zcr = min_zcr
        self.max_zcr = max_zcr
        self.use_silero = use_silero
        self._silero_model: Any | None = None
        self._silero_get_speech_timestamps: Any | None = None
        self._silero_attempted = False

    def _ensure_silero(self) -> bool:
        if not self.use_silero:
            return False
        if self._silero_attempted:
            return self._silero_model is not None
        self._silero_attempted = True
        try:
            import silero_vad  # type: ignore[import-not-found]

            self._silero_model = silero_vad.load_silero_vad()
            self._silero_get_speech_timestamps = silero_vad.get_speech_timestamps
            logger.info("NeuralVADGate initialized with silero_vad backend.")
            return True
        except Exception as exc:
            logger.debug("silero_vad unavailable (%s); using numpy RMS+ZCR VAD fallback.", exc)
            self._silero_model = None
            self._silero_get_speech_timestamps = None
            return False

    def _evaluate_numpy(self, samples: np.ndarray, sr: int) -> VADResult:
        if samples.size == 0 or sr <= 0:
            return VADResult(
                is_speech=False,
                backend="numpy",
                speech_ms=0.0,
                rms=0.0,
                zcr=0.0,
                confidence=0.0,
                reason="empty_audio",
            )

        total_rms = float(np.sqrt(np.mean(samples * samples)))
        total_zcr = _frame_zcr(samples)
        frame_len = max(1, int(sr * (self.frame_ms / 1000.0)))
        num_frames = samples.size // frame_len

        if num_frames == 0:
            duration_ms = (samples.size / float(sr)) * 1000.0
            return VADResult(
                is_speech=False,
                backend="numpy",
                speech_ms=0.0,
                rms=total_rms,
                zcr=total_zcr,
                confidence=0.0,
                reason=f"too_short ({duration_ms:.1f}ms < {self.frame_ms:.1f}ms)",
            )

        trimmed = samples[: num_frames * frame_len].reshape(num_frames, frame_len)
        frame_rms = np.sqrt(np.mean(trimmed * trimmed, axis=1))

        active_flags: list[bool] = []
        for idx in range(num_frames):
            rms_val = float(frame_rms[idx])
            if rms_val < self.rms_threshold:
                active_flags.append(False)
                continue
            zcr_val = _frame_zcr(trimmed[idx])
            active_flags.append(self.min_zcr <= zcr_val <= self.max_zcr)

        # Allow 1-frame (20ms) micro-dip bridging within sustained speech
        max_run = 0
        current_run = 0
        gap = 0
        for is_act in active_flags:
            if is_act:
                current_run += 1 + gap
                gap = 0
                if current_run > max_run:
                    max_run = current_run
            else:
                if current_run > 0 and gap == 0:
                    gap = 1
                else:
                    current_run = 0
                    gap = 0

        speech_ms = float(max_run) * self.frame_ms
        passed = speech_ms >= self.min_speech_ms
        confidence = min(1.0, (speech_ms / max(self.min_speech_ms, 1.0)) * 0.7 + min(total_rms / max(self.rms_threshold, 1e-6), 2.0) * 0.15)
        reason = "speech_detected" if passed else f"insufficient_speech_duration ({speech_ms:.1f}ms < {self.min_speech_ms:.1f}ms)"

        return VADResult(
            is_speech=passed,
            backend="numpy",
            speech_ms=speech_ms,
            rms=total_rms,
            zcr=total_zcr,
            confidence=round(float(confidence), 3),
            reason=reason,
        )

    def evaluate(
        self,
        audio: bytes | bytearray | np.ndarray,
        sample_rate: int | None = None,
    ) -> VADResult:
        sr = sample_rate or self.sample_rate
        samples, resolved_sr = _decode_audio(audio, sr)

        if self._ensure_silero() and samples.size > 0:
            try:
                import torch  # type: ignore[import-not-found]

                tensor = torch.from_numpy(samples)
                timestamps = self._silero_get_speech_timestamps(
                    tensor,
                    self._silero_model,
                    sampling_rate=resolved_sr,
                    min_speech_duration_ms=int(self.min_speech_ms),
                )
                speech_samples = sum(int(t["end"] - t["start"]) for t in timestamps)
                speech_ms = (speech_samples / float(resolved_sr)) * 1000.0
                total_rms = float(np.sqrt(np.mean(samples * samples)))
                total_zcr = _frame_zcr(samples)
                passed = bool(timestamps) and speech_ms >= self.min_speech_ms
                return VADResult(
                    is_speech=passed,
                    backend="silero_vad",
                    speech_ms=speech_ms,
                    rms=total_rms,
                    zcr=total_zcr,
                    confidence=0.95 if passed else 0.1,
                    reason="silero_speech" if passed else "silero_rejected",
                )
            except Exception as exc:
                logger.debug("silero_vad inference failed (%s); falling back to numpy.", exc)

        return self._evaluate_numpy(samples, resolved_sr)

    def is_speech(
        self,
        audio: bytes | bytearray | np.ndarray,
        sample_rate: int | None = None,
    ) -> bool:
        return self.evaluate(audio, sample_rate=sample_rate).is_speech

    def filter_speech(
        self,
        audio: bytes | bytearray,
        sample_rate: int | None = None,
    ) -> bytes | None:
        raw = bytes(audio)
        if self.is_speech(raw, sample_rate=sample_rate):
            return raw
        return None
