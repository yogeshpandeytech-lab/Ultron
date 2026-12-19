from app.utils.hinglish_speech import hinglish_to_devanagari as convert


def test_hinglish_is_spelled_in_devanagari() -> None:
    assert convert("Aapka kaam ho gaya hai Boss.") == "आपका काम हो गया है बॉस."
    assert convert("Theek hai Boss.") == "ठीक है बॉस."


def test_english_is_left_alone() -> None:
    for text in ("The main meeting is at ten. Do you want me to join?", "Open the file to see me.", ""):
        assert convert(text) == text
