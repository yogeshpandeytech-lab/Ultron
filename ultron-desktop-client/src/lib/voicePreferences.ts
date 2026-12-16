export interface VoicePreferences {
  wakeWordEnabled: boolean;
  neuralVadEnabled: boolean;
  vadSensitivity: number;
}

export const VOICE_PREF_KEYS = {
  wakeWord: "ultron.voice.wakeWordEnabled",
  neuralVad: "ultron.voice.neuralVadEnabled",
  vadSensitivity: "ultron.voice.vadSensitivity",
} as const;

export const DEFAULT_VOICE_PREFERENCES: VoicePreferences = {
  wakeWordEnabled: false,
  neuralVadEnabled: true,
  vadSensitivity: 0.6,
};

function safeStorage(): Storage | null {
  try {
    return typeof window !== "undefined" && window.localStorage ? window.localStorage : null;
  } catch {
    return null;
  }
}

export function getVoicePreferences(): VoicePreferences {
  const store = safeStorage();
  if (!store) return { ...DEFAULT_VOICE_PREFERENCES };

  const wakeRaw = store.getItem(VOICE_PREF_KEYS.wakeWord);
  const vadRaw = store.getItem(VOICE_PREF_KEYS.neuralVad);
  const sensRaw = Number(store.getItem(VOICE_PREF_KEYS.vadSensitivity));

  return {
    wakeWordEnabled: wakeRaw === null ? DEFAULT_VOICE_PREFERENCES.wakeWordEnabled : wakeRaw === "true",
    neuralVadEnabled: vadRaw === null ? DEFAULT_VOICE_PREFERENCES.neuralVadEnabled : vadRaw === "true",
    vadSensitivity:
      Number.isFinite(sensRaw) && sensRaw >= 0.1 && sensRaw <= 1.0
        ? Math.round(sensRaw * 100) / 100
        : DEFAULT_VOICE_PREFERENCES.vadSensitivity,
  };
}

export function saveVoicePreferences(next: Partial<VoicePreferences>): VoicePreferences {
  const current = getVoicePreferences();
  const merged: VoicePreferences = {
    wakeWordEnabled:
      typeof next.wakeWordEnabled === "boolean" ? next.wakeWordEnabled : current.wakeWordEnabled,
    neuralVadEnabled:
      typeof next.neuralVadEnabled === "boolean" ? next.neuralVadEnabled : current.neuralVadEnabled,
    vadSensitivity:
      typeof next.vadSensitivity === "number" && Number.isFinite(next.vadSensitivity)
        ? Math.max(0.1, Math.min(1, Math.round(next.vadSensitivity * 100) / 100))
        : current.vadSensitivity,
  };

  const store = safeStorage();
  if (store) {
    store.setItem(VOICE_PREF_KEYS.wakeWord, String(merged.wakeWordEnabled));
    store.setItem(VOICE_PREF_KEYS.neuralVad, String(merged.neuralVadEnabled));
    store.setItem(VOICE_PREF_KEYS.vadSensitivity, String(merged.vadSensitivity));
    window.dispatchEvent(new CustomEvent("ultron:voice-prefs-changed", { detail: merged }));
  }

  return merged;
}
