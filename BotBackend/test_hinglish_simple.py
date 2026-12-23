#!/usr/bin/env python
# -*- coding: utf-8 -*-
from app.utils.hinglish_speech import hinglish_to_devanagari

# Test cases from the test file
result1 = hinglish_to_devanagari("Aapka kaam ho gaya hai Boss.")
expected1 = "आपका काम हो गया है बॉस."
with open("test_output.txt", "w", encoding="utf-8") as f:
    f.write(f"Test 1: {result1}\n")
    f.write(f"Expected: {expected1}\n")
    f.write(f"Pass: {result1 == expected1}\n")

result2 = hinglish_to_devanagari("Theek hai Boss.")
expected2 = "ठीक है बॉस."
with open("test_output.txt", "a", encoding="utf-8") as f:
    f.write(f"\nTest 2: {result2}\n")
    f.write(f"Expected: {expected2}\n")
    f.write(f"Pass: {result2 == expected2}\n")

# English should stay unchanged
result3 = hinglish_to_devanagari("The main meeting is at ten. Do you want me to join?")
with open("test_output.txt", "a", encoding="utf-8") as f:
    f.write(f"\nTest 3: {result3}\n")
    f.write(f"Should be unchanged: {result3 == 'The main meeting is at ten. Do you want me to join?'}\n")

print("Test complete - check test_output.txt")
