"""Spell romanised Hindi in Devanagari so a Hindi voice pronounces it correctly."""

from __future__ import annotations

import re

# Words that are only Hindi. Two of these mark a sentence as Hinglish.
_HINDI_ONLY = """
aap आप|aapka आपका|aapke आपके|aapki आपकी|aapko आपको|aaj आज|ab अब|abhi अभी|agla अगला|agle अगले|agli अगली|aur और|aaya आया|aaye आए|
aati आती|aata आता|aao आओ|aaram आराम|aadhaa आधा|aage आगे|aapse आपसे|arre अरे|accha अच्छा|achha अच्छा|acha अच्छा|andar अंदर|apna अपना|apne अपने|apni अपनी|
baad बाद|baar बार|baat बात|baatein बातें|badal बदल|badhao बढ़ाओ|badhein बढ़ें|badhne बढ़ने|bahut बहुत|bahar बाहर|bana बना|banao बनाओ|band बंद|
bas बस|batao बताओ|batata बताता|batayein बताएँ|bataiye बताइए|bata बता|beech बीच|bhai भाई|bhej भेज|bheja भेजा|bhejna भेजना|bhejo भेजो|bhi भी|bina बिना|bolo बोलो|bol बोल|
chahiye चाहिए|chal चल|chala चला|chalo चलो|chalu चालू|chalega चलेगा|chalti चलती|chhota छोटा|chhupa छुपा|chuka चुका|chuki चुकी|chuke चुके|
dega देगा|dein दें|dekh देख|dekhte देखते|dekho देखो|dekhta देखता|dekhti देखती|dekha देखा|dena देना|dene देने|deta देता|dhyan ध्यान|dikha दिखा|dikkat दिक्कत|din दिन|diya दिया|diye दिए|dobara दोबारा|doosra दूसरा|doge दोगे|
dekhein देखें|ek एक|ekdum एकदम|fir फिर|phir फिर|gaadi गाड़ी|gaana गाना|gaya गया|gaye गए|gayi गई|galat गलत|ghanta घंटा|ghante घंटे|
hai है|hain हैं|haan हाँ|hazir हाज़िर|hoga होगा|hogi होगी|honge होंगे|hoon हूँ|hona होना|hone होने|hota होता|hoti होती|hua हुआ|hue हुए|hui हुई|hukum हुकुम|hum हम|humne हमने|
intezar इंतज़ार|isko इसको|iska इसका|iske इसके|iski इसकी|isliye इसलिए|itna इतना|itni इतनी|jaldi जल्दी|jao जाओ|jaye जाए|jayega जाएगा|jaise जैसे|jaisa जैसा|jab जब|jitna जितना|
kaam काम|kaise कैसे|kaisa कैसा|kaisi कैसी|kaha कहा|kahan कहाँ|kahein कहें|kal कल|kar कर|karke करके|karna करना|karne करने|karni करनी|karega करेगा|karein करें|karenge करेंगे|karo करो|karta करता|karte करते|karun करूँ|karu करूँ|
kaun कौन|kaunsa कौनसा|khatam ख़त्म|khol खोल|kholo खोलो|khul खुल|khush खुश|kisi किसी|kitna कितना|kitne कितने|kitni कितनी|kiya किया|koi कोई|kripya कृपया|kuch कुछ|kya क्या|kyun क्यों|kyunki क्योंकि|
laga लगा|lagta लगता|lagega लगेगा|lao लाओ|lekin लेकिन|lenge लेंगे|lijiye लीजिए|liya लिया|liye लिए|likh लिख|likha लिखा|likho लिखो|lena लेना|lene लेने|
maine मैंने|mat मत|mein में|mera मेरा|mere मेरे|meri मेरी|milega मिलेगा|mila मिला|mil मिल|mujhe मुझे|mujhse मुझसे|madad मदद|namaste नमस्ते|nahi नहीं|nahin नहीं|neeche नीचे|nipta निपटा|naya नया|nayi नई|
paya पाया|pehla पहला|pehle पहले|poora पूरा|pura पूरा|puri पूरी|poori पूरी|raat रात|raha रहा|rahe रहे|rahi रही|rakho रखो|rakh रख|rasta रास्ता|rukiye रुकिए|ruk रुक|ruko रुको|
saka सका|sakta सकता|sakte सकते|sakti सकती|sab सब|sabr सब्र|sahi सही|saath साथ|samajh समझ|samjha समझा|shaam शाम|shuru शुरू|shukriya शुक्रिया|sirf सिर्फ़|subah सुबह|suno सुनो|sunao सुनाओ|
taaki ताकि|tab तब|tak तक|tayyar तैयार|theek ठीक|thik ठीक|thoda थोड़ा|thodi थोड़ी|toh तो|tujhe तुझे|tumhara तुम्हारा|tha था|thi थी|umeed उम्मीद|unka उनका|uska उसका|uske उसके|usko उसको|
wahan वहाँ|yahan यहाँ|wala वाला|wali वाली|wale वाले|waqt वक़्त|yaar यार|yeh यह|ye ये|woh वो|zaroor ज़रूर|zaroorat ज़रूरत|zyada ज़्यादा|ghata घटा|ho हो|ki की|ko को|ka का|ke के|ne ने|pe पे|
"""

# Spelled like English words or names, so they change only inside a sentence already known to be Hinglish.
_AMBIGUOUS = """
main मैं|me में|to तो|par पर|do दो|se से|hi ही|is इस|us उस|na ना|le ले|lo लो|de दे|ya या|the थे|tu तू|tum तुम|jo जो|si सी|sa सा|boss बॉस|teen तीन|char चार|meeting मीटिंग|ja जा
"""


def _table(raw: str) -> dict[str, str]:
    return dict(pair.split() for pair in raw.replace("\n", "").split("|") if pair.strip())


_HINDI = _table(_HINDI_ONLY)
_SHARED = _table(_AMBIGUOUS)
_WORD_RE = re.compile(r"[A-Za-z]+")


def hinglish_to_devanagari(text: str) -> str:
    """Return `text` with Hindi words in Devanagari; English sentences come back unchanged."""
    out: list[str] = []
    for sentence in re.split(r"(?<=[.!?।\n])", text or ""):
        words = [w.lower() for w in _WORD_RE.findall(sentence)]
        hits = sum(1 for w in words if w in _HINDI)
        if hits >= 2 or (hits == 1 and len(words) <= 4):
            sentence = _WORD_RE.sub(
                lambda m: _HINDI.get(m.group().lower()) or _SHARED.get(m.group().lower()) or m.group(), sentence
            )
        out.append(sentence)
    return "".join(out)
