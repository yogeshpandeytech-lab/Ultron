"""Approvals asked aloud (services/approval_voice.py) and the Google tools listed only for Google goals."""

from app.nexus.application.registry import _is_google_goal
from app.services import approval_voice


def test_approval_event_is_marked_for_listening_with_a_spoken_question():
    event = {"type": "nexus.task.waiting_confirmation", "action": "ui.step", "title": "WhatsApp par message bhejna"}
    question = approval_voice.prepare(event)
    assert question == "Manzoori chahiye: WhatsApp par message bhejna. Approve karun? Haan ya nahi boliye."
    assert event["listen"] is True and event["spoken_question"] == question


def test_other_events_are_left_alone():
    event = {"type": "nexus.task.completed"}
    assert approval_voice.prepare(event) is None and "listen" not in event
    assert approval_voice.prepare("not a dict") is None


def test_google_tools_only_for_google_goals():
    assert _is_google_goal("aaj ki latest email batao")
    assert _is_google_goal("YouTube channel ke videos dikhao")
    assert not _is_google_goal('WhatsApp kholo, "Vishal Tara Bua" chat mein message bhejo')
    assert _is_google_goal("")  # no goal: list everything


def test_messages_say_they_come_from_the_owners_assistant(monkeypatch):
    from app.config import settings
    from app.services import on_behalf

    monkeypatch.setattr(settings, "OWNER_FULL_NAME", "Yogesh Pandey")
    signed = on_behalf.sign("Laptop list neeche hai.")
    assert signed.startswith("Laptop list neeche hai.")
    assert signed.endswith("Yeh message Yogesh Pandey ki taraf se bheja gaya hai.")
    assert on_behalf.sign(signed) == signed  # never twice
    assert "Yogesh Pandey" in on_behalf.rule_for_prompt()


def test_chat_messages_get_the_line_on_one_line_but_name_searches_do_not(monkeypatch):
    from app.config import settings
    from app.nexus.application.orchestrator import _sign_chat_message

    monkeypatch.setattr(settings, "OWNER_FULL_NAME", "Yogesh Pandey")
    goal = "send a WhatsApp message to Neeraj"
    search = _sign_chat_message("background.type", {"target_app": "WhatsApp", "text": "Neeraj"}, "", goal)
    assert search["text"] == "Neeraj"
    msg = _sign_chat_message("background.type", {"target_app": "WhatsApp", "text": "Good evening bhai,\nkaise ho aap?"}, "", goal)
    assert "\n" not in msg["text"] and msg["text"].startswith("Good evening bhai, kaise ho aap?")
    assert msg["text"].endswith("Yogesh Pandey ki taraf se bheja gaya hai.")


def test_short_follow_up_continues_an_unfinished_task_only():
    from app.services import task_followup

    task_followup.remember_task("u9", "send WhatsApp to Neeraj", {"status": "failed"})
    goal = task_followup.follow_up_goal("u9", "now send the messge")
    assert goal and goal.startswith("send WhatsApp to Neeraj") and "now send the messge" in goal
    assert task_followup.follow_up_goal("u9", "aaj mausam kaisa hai") is None
    task_followup.remember_task("u9", goal, {"status": "failed"})  # a continued task keeps its first goal
    assert task_followup.follow_up_goal("u9", "retry").count("The owner now says") == 1
    task_followup.remember_task("u9", "send WhatsApp to Neeraj", {"status": "completed"})
    assert task_followup.follow_up_goal("u9", "retry") is None


def test_step_log_hides_typed_text_and_screen_text():
    from app.nexus.application.orchestrator import _output_for_log, _params_for_log

    line = _params_for_log({"target_app": "WhatsApp", "text": "Hello Neeraj bhai", "press_enter": False})
    assert "Neeraj" not in line and "<17 chars>" in line and "WhatsApp" in line
    out = _output_for_log({"ok": False, "reason": "box missing", "text": "private screen words"})
    assert "private" not in out and "box missing" in out


def test_orders_missed_on_23_dec_are_seen_as_pc_orders():
    from app.nexus.application.fast_router import is_pc_order

    for order in ["Neera Pande ko message bhejo ki main aa raha hoon.", "Increase the system volume by 70%.",
                  "Stop the song and watch full system.", "Teams mein Neerant ko meeting ka message bhejo.",
                  "गाना बंद करो", "volume badhao"]:
        assert is_pc_order(order), order
    for question in ["uksssc ka si 2026 bharti mai physical paper kb se honge", "Any update for me?",
                     "The video is posted on YouTube."]:
        assert not is_pc_order(question), question


def test_urdu_script_from_groq_whisper_is_asked_again_in_hindi(monkeypatch):
    import types
    import groq
    from app.providers.speech.fast_stt_provider import FastHybridSTTProvider

    calls = []

    class FakeTranscriptions:
        def create(self, **kw):
            calls.append(kw.get("language"))
            if kw.get("language") == "hi":
                return types.SimpleNamespace(text="आवाज़ बढ़ा दो", language="hindi")
            return types.SimpleNamespace(text="آواز بڑا دو", language="urdu")

    class FakeGroq:
        def __init__(self, **kw):
            self.audio = types.SimpleNamespace(transcriptions=FakeTranscriptions())

    monkeypatch.setattr(groq, "Groq", FakeGroq)
    res = FastHybridSTTProvider()._transcribe_groq_sync(b"x", "a.webm", api_key="k")
    assert calls == [None, "hi"]
    assert res == {"transcript": "आवाज़ बढ़ा दो", "language": "hi"}


def test_names_come_from_one_setting(monkeypatch):
    from app.config import settings
    from app.services import on_behalf

    monkeypatch.setattr(settings, "ASSISTANT_NAME", "ULTRON")
    monkeypatch.setattr(settings, "OWNER_FULL_NAME", "Yogesh Pandey")
    assert settings.brand_line == "ULTRON — Assistant of Yogesh Pandey"
    assert on_behalf.signature().startswith("— ULTRON (Yogesh Pandey ka assistant)")
    monkeypatch.setattr(settings, "ASSISTANT_NAME", "Jarvis")
    assert settings.brand_line == "Jarvis — Assistant of Yogesh Pandey"
    assert on_behalf.signature().startswith("— Jarvis (")
    assert on_behalf.is_signed(on_behalf.sign("Hello"))
