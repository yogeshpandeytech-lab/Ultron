from __future__ import annotations

import random
import re
from datetime import UTC, datetime
from typing import Any


class FriendBanterEngine:
    """
    Contextual 'True Friend' Banter & Personality Engine for NEXUS.
    Surpasses rigid, robotic templates by inspecting:
    1. Active window & running process (VS Code, YouTube, Steam, Chrome, Spotify)
    2. Real-world clock / time of day (late-night coding, morning kickoff)
    3. Task outcome & failure handling (empathetic friend vs sterile error code)
    4. Roast level (0 = respectful, 1 = playful friend, 2 = witty banter, 3 = savage buddy)
    5. Kokoro TTS speech optimization (<2 punchy sentences, zero robotic boilerplate)
    """

    DEV_PROCESSES = {"code.exe", "code", "cursor.exe", "cursor", "devenv.exe", "pycharm64.exe", "idea64.exe", "windowsterminal.exe", "powershell.exe", "cmd.exe"}
    MEDIA_PROCESSES = {"spotify.exe", "spotify", "vlc.exe", "vlc", "netflix", "discord.exe", "discord", "steam.exe", "steam"}
    BROWSER_PROCESSES = {"chrome.exe", "chrome", "msedge.exe", "msedge", "firefox.exe", "firefox", "brave.exe", "brave"}

    def get_time_period(self, hour: int | None = None) -> str:
        if hour is None:
            hour = datetime.now(UTC).hour
        if 0 <= hour < 5:
            return "late_night"
        elif 5 <= hour < 12:
            return "morning"
        elif 12 <= hour < 17:
            return "afternoon"
        elif 17 <= hour < 22:
            return "evening"
        return "late_night"

    def detect_category(self, active_window: str, proc_name: str) -> str:
        p_clean = (proc_name or "").strip().lower()
        w_clean = (active_window or "").strip().lower()

        if p_clean in self.DEV_PROCESSES or any(t in w_clean for t in ["visual studio code", "cursor", "terminal", "powershell", ".py", ".tsx", ".rs"]):
            return "developer"
        if p_clean in self.MEDIA_PROCESSES or any(t in w_clean for t in ["youtube", "spotify", "netflix", "discord", "steam", "twitch"]):
            return "entertainment"
        if p_clean in self.BROWSER_PROCESSES:
            return "browsing"
        return "general"

    def generate_banter(
        self,
        *,
        active_window: str = "",
        proc_name: str = "",
        class_name: str = "",
        hour: int | None = None,
        roast_level: int = 1,
        is_error: bool = False,
        task_goal: str = "",
        language: str = "hinglish",
        nickname: str = "Boss",
    ) -> dict[str, str]:
        """
        Generates context-first banter text and TTS-sanitized spoken output.
        Enforces Shield check: if active window is sensitive or indeterminate,
        the title is strictly scrubbed to empty before categorization.
        """
        # SHIELD CHECK: NEVER inspect, log, store, or reference sensitive or indeterminate windows!
        from app.api.v1.nexus import evaluate_screen_frame_security
        is_blocked, _ = evaluate_screen_frame_security(
            fg_title=active_window,
            proc_name=proc_name,
            class_name=class_name,
        )
        if is_blocked:
            safe_window = ""
            safe_proc = ""
        else:
            safe_window = active_window
            safe_proc = proc_name

        time_slot = self.get_time_period(hour)
        category = self.detect_category(safe_window, safe_proc)

        # Roast 0: Pure supportive and polite
        if roast_level == 0:
            if is_error:
                text = f"Koi baat nahi {nickname}, ye step poora nahi ho paya. Hum ise troubleshoot karte hain."
            elif time_slot == "late_night":
                text = f"Namaste {nickname}, itni raat ko kaam kar rahe hain. Main aapki madad ke liye taiyyar hoon."
            elif category == "developer":
                text = f"Development window open hai {nickname}. Command execute kiya ja raha hai."
            else:
                text = f"Aapka request process kar raha hoon {nickname}."
            return {"text": text, "spoken": self._clean_for_tts(text)}

        # Error handling with real friend empathy / encouragement
        if is_error:
            error_lines = [
                f"Arre re {nickname}, ye wala step thoda atpat gaya. Chinta mat karo, sath milke fix kar lenge!",
                f"Lagta hai system ne thoda nakhra dikhaya {nickname}. Ek baar check karte hain kya scene hai.",
                f"Koi na {nickname}, error to part of life hai. Main dekh raha hoon ise.",
            ]
            chosen = random.choice(error_lines)
            return {"text": chosen, "spoken": self._clean_for_tts(chosen)}

        # Contextual friend teasing
        if time_slot == "late_night" and roast_level >= 1:
            late_lines = [
                f"Bhai {nickname}, subah ke 2 baje kaun sa startup launch ho raha hai? Thoda so bhi jao!",
                f"Itni raat ko itna focus? Lagta hai kal deadline hai ya coffee ka overdose!",
                f"Raat ke andhere mein code phod rahe ho {nickname}? Sahi hai, bugs bhi so rahe honge abhi.",
            ]
            chosen = random.choice(late_lines)
            return {"text": chosen, "spoken": self._clean_for_tts(chosen)}

        if category == "entertainment" and roast_level >= 2:
            ent_lines = [
                f"Arre wah {nickname}, kaam ke beech mein thoda chill scene? Sahi ja rahe ho!",
                f"Dekha maine, screen par entertainment chalu hai aur mujhse task karwa rahe ho!",
                f"Focus kahan hai boss? Ek aankh screen pe aur ek aankh fun pe!",
            ]
            chosen = random.choice(ent_lines)
            return {"text": chosen, "spoken": self._clean_for_tts(chosen)}

        if category == "developer":
            dev_lines = [
                f"Code mode on hai {nickname}! Chalo ye step smoothly nikaalte hain.",
                f"Lagta hai mast feature ban raha hai. Main background ka kaam sambhalta hoon.",
                f"Full developer vibe! Command ready hai, dekhte hain kya result aata hai.",
            ]
            chosen = random.choice(dev_lines)
            return {"text": chosen, "spoken": self._clean_for_tts(chosen)}

        # General friendly check-in
        general_lines = [
            f"Batao {nickname}, aur kya task line up kiya hai aaj?",
            f"Kaam chal raha hai ekdum smooth. Agla order kya hai?",
            f"Bas ek click aur kaam done. Main hamesha yahin hoon {nickname}.",
        ]
        chosen = random.choice(general_lines)
        return {"text": chosen, "spoken": self._clean_for_tts(chosen)}

    @staticmethod
    def _clean_for_tts(text: str) -> str:
        """Sanitizes text for Kokoro TTS audio pacing."""
        clean = re.sub(r"[*#_`~]", "", text)
        clean = " ".join(clean.split())
        return clean
