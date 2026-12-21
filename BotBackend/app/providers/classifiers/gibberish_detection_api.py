from collections import OrderedDict
from dataclasses import dataclass, field
import re
from typing import List, Optional
from wordfreq import zipf_frequency

_gibberish_cache: OrderedDict[str, "GibberishDetectionResult"] = OrderedDict()
_MAX_CACHE_SIZE = 1024

# ----------------------------------------------------------------------
# Regex signals — script-agnostic, catch shape-level junk
# ----------------------------------------------------------------------
REPEATED_CHAR_RE = re.compile(r"(.)\1{3,}", re.UNICODE)          # aaaa, kkkk
CONSONANT_CLUSTER_RE = re.compile(r"[bcdfghjklmnpqrstvwxyz]{5,}", re.IGNORECASE)
VOWEL_RE = re.compile(r"[aeiou]", re.IGNORECASE)
DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
VOWEL_MATRA_RE = re.compile(r"[\u093E-\u094C\u0962\u0963]")


@dataclass(slots=True)
class GibberishDetectionResult:
    is_gibberish: bool
    has_partial_gibberish: bool
    language: str = "unknown"
    gibberish_words: List[str] = field(default_factory=list)
    message: Optional[str] = None


class GibberishDetectionModel:
    def __init__(
        self,
        min_word_len: int = 4,
        max_word_len: int = 18,
        word_freq_threshold: float = 2.5,   # lower = more permissive on "real word"
        full_gibberish_ratio: float = 0.6,  # % of words needed to call WHOLE msg gibberish
    ):
        self.min_word_len = min_word_len
        self.max_word_len = max_word_len
        self.word_freq_threshold = word_freq_threshold
        self.full_gibberish_ratio = full_gibberish_ratio

    # --------------------------------------------------------------
    # Is this a real word in English or Hindi (covers Hinglish too,
    # since wordfreq scores romanized Hindi tokens under "hi" poorly
    # but common ones still surface — good enough as a first filter)
    # --------------------------------------------------------------
    def _is_known_word(self, w: str) -> bool:
        try:
            return (
                zipf_frequency(w, "en") >= self.word_freq_threshold
                or zipf_frequency(w, "hi") >= self.word_freq_threshold
            )
        except Exception:
            return False

    def _is_gibberish_devanagari(self, tok: str) -> bool:
        clean = re.sub(r"[^\u0900-\u097F]", "", tok)
        if not clean:
            return False
        if REPEATED_CHAR_RE.search(clean):
            return True
        # long Devanagari token with no vowel-matra is usually keysmash
        if len(clean) > 5 and not VOWEL_MATRA_RE.search(clean):
            return True
        return False

    def _is_gibberish_latin(self, tok: str) -> bool:
        w = re.sub(r"[^a-zA-Z]", "", tok).lower()
        if len(w) < self.min_word_len:
            return False

        # 1. obvious keysmash shape — check before dictionary lookup
        if REPEATED_CHAR_RE.search(w):
            return True
        if len(w) > self.max_word_len:
            return True

        # 2. known real word (English or Hindi) → not gibberish
        if self._is_known_word(w):
            return False

        # 3. unknown word — fall back to shape heuristics
        if CONSONANT_CLUSTER_RE.search(w):
            return True
        if len(w) >= 6 and not VOWEL_RE.search(w):
            return True

        # unknown but not obviously fake (e.g. product name, typo,
        # domain jargon) — don't punish it
        return False

    def _is_structured_token(self, raw_tok: str) -> bool:
        t = (raw_tok or "").strip(".,;:!?\"'()[]{}<>")
        if not t:
            return True
        # Email addresses, mentions, URLs, domains, file paths, or code identifiers are valid structured tokens
        if "@" in t and "." in t:
            return True
        if t.lower().startswith(("http://", "https://", "www.")):
            return True
        if re.search(r"[./\\_-].*[a-zA-Z0-9]", t) and (":" in t or "/" in t or "\\" in t or "." in t):
            return True
        if any(ch.isdigit() for ch in t):
            return True
        return False

    def _is_gibberish_token(self, raw_tok: str) -> bool:
        if self._is_structured_token(raw_tok):
            return False
        if DEVANAGARI_RE.search(raw_tok):
            return self._is_gibberish_devanagari(raw_tok)
        return self._is_gibberish_latin(raw_tok)

    def _detect_language(self, text: str) -> str:
        has_dev = bool(DEVANAGARI_RE.search(text))
        has_latin = bool(re.search(r"[a-zA-Z]", text))
        if has_dev and has_latin:
            return "hinglish"
        if has_dev:
            return "hindi"
        if has_latin:
            return "english"
        return "unknown"

    @staticmethod
    def _reply_full_gibberish() -> str:
        return (
            "I'm sorry, I couldn't understand your message. "
            "Could you please rephrase your query so I can assist you better?"
        )

    @staticmethod
    def _reply_partial_gibberish(words: List[str]) -> str:
        joined = ", ".join(f"'{w}'" for w in words)
        return f"I am not able to understand this: {joined}. Can you explain it?"

    # --------------------------------------------------------------
    # Public API — same shape as before with LRU caching
    # --------------------------------------------------------------
    def predict(self, query: str) -> GibberishDetectionResult:
        text = (query or "").strip()
        if not text:
            return GibberishDetectionResult(False, False, "empty")

        cache_key = text.lower()
        cached = _gibberish_cache.get(cache_key)
        if cached is not None:
            return cached

        language = self._detect_language(text)
        words = text.split()
        bad_words = [w for w in words if self._is_gibberish_token(w)]
        # One odd word in a long sentence (a name, a misheard word) must not block the whole request.
        if len(words) >= 8 and len(bad_words) / len(words) <= 0.15:
            bad_words = []

        if not bad_words:
            result = GibberishDetectionResult(False, False, language)
        else:
            ratio = len(bad_words) / len(words)
            if ratio >= self.full_gibberish_ratio:
                result = GibberishDetectionResult(
                    is_gibberish=True,
                    has_partial_gibberish=False,
                    language=language,
                    gibberish_words=[],
                    message=self._reply_full_gibberish(),
                )
            else:
                result = GibberishDetectionResult(
                    is_gibberish=False,
                    has_partial_gibberish=True,
                    language=language,
                    gibberish_words=bad_words,
                    message=self._reply_partial_gibberish(bad_words),
                )

        if len(_gibberish_cache) >= _MAX_CACHE_SIZE:
            _gibberish_cache.popitem(last=False)
        _gibberish_cache[cache_key] = result

        return result
