#!/usr/bin/env python
# -*- coding: utf-8 -*-
from app.utils.hinglish_speech import hinglish_to_devanagari

test_cases = [
    # Basic Hinglish
    ("Aapka kaam ho gaya hai Boss.", "आपका काम हो गया है बॉस."),
    ("Theek hai Boss.", "ठीक है बॉस."),
    ("Ab kya karna hai?", "अब क्या करना है?"),

    # English should remain unchanged
    ("The main meeting is at ten.", "The main meeting is at ten."),
    ("Open the file to see me.", "Open the file to see me."),
    ("", ""),

    # Mixed sentences
    ("Kal meeting hai", "कल मीटिंग है"),
    ("Aaj kal kya chal raha hai?", "आज कल क्या चल रहा है?"),

    # Common phrases
    ("Main ja raha hoon", "मैं जा रहा हूँ"),
    ("Aap theek hain?", "आप ठीक हैं?"),
]

write_output = open("test_output.txt", "w", encoding="utf-8")
write_output.write("=" * 60 + "\n")
write_output.write("Hinglish to Devanagari Conversion Tests\n")
write_output.write("=" * 60 + "\n\n")

all_pass = True
for i, (input_text, expected) in enumerate(test_cases, 1):
    result = hinglish_to_devanagari(input_text)
    passed = result == expected
    all_pass = all_pass and passed
    status = "PASS" if passed else "FAIL"
    write_output.write(f"Test {i}: {status}\n")
    write_output.write(f"  Input:    '{input_text}'\n")
    write_output.write(f"  Output:   '{result}'\n")
    write_output.write(f"  Expected: '{expected}'\n")
    write_output.write(f"  Match: {passed}\n")

write_output.write("\n" + "=" * 60 + "\n")
write_output.write(f"Overall: {'ALL TESTS PASSED ✓' if all_pass else 'SOME TESTS FAILED ✗'}\n")
write_output.write("=" * 60 + "\n")
write_output.close()
