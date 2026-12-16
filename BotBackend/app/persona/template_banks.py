from __future__ import annotations

from collections import deque
import re
import time
from datetime import UTC, datetime
from typing import Final

# ============================================================================
# Pronoun switch constant: "tum" (default) or "tu" for Hinglish Roast 1-3
# Roast 0 strictly uses polite spoken "aap" (plain everyday spoken style).
# ============================================================================
HINGLISH_PRONOUN: Final[str] = "tum"  # Switch to "tu" if desired

# Supported roast levels per language:
# Hindi is supported at Roast 0; Roast >= 1 falls back to Hinglish.
SUPPORTED_ROAST_LEVELS: Final[dict[str, set[int]]] = {
    "hinglish": {0, 1, 2, 3},
    "english": {0, 1, 2, 3},
    "hindi": {0},  # Roast >= 1 falls back to Hinglish
}

# Recency ring buffer: tracks the last 3 chosen indices per (lang, category, roast)
_RECENCY_BUFFER: dict[tuple[str, str, int], deque[int]] = {}

# Cooldown tracking for clock-driven part_of_day teasing (once per session / 2 hours)
_LAST_PART_OF_DAY_TIMESTAMP: dict[str, float] = {}
PART_OF_DAY_COOLDOWN_SECONDS: Final[float] = 7200.0  # 2 hours

_TUM_TO_TU_MAP: Final[list[tuple[re.Pattern, str]]] = [
    (re.compile(r"\bTumhara\b"), "Tera"),
    (re.compile(r"\btumhara\b"), "tera"),
    (re.compile(r"\bTumhare\b"), "Tere"),
    (re.compile(r"\btumhare\b"), "tere"),
    (re.compile(r"\bTumhari\b"), "Teri"),
    (re.compile(r"\btumhari\b"), "teri"),
    (re.compile(r"\bTumhein\b"), "Tujhe"),
    (re.compile(r"\btumhein\b"), "tujhe"),
    (re.compile(r"\bTumhe\b"), "Tujhe"),
    (re.compile(r"\btumhe\b"), "tujhe"),
    (re.compile(r"\bTumko\b"), "Tujhko"),
    (re.compile(r"\btumko\b"), "tujhko"),
    (re.compile(r"\bTum\b"), "Tu"),
    (re.compile(r"\btum\b"), "tu"),
    (re.compile(r"\bkaro\b"), "kar"),
    (re.compile(r"\bkaroge\b"), "karega"),
    (re.compile(r"\bKaroge\b"), "Karega"),
    (re.compile(r"\bbatao\b"), "bata"),
    (re.compile(r"\bBatao\b"), "Bata"),
    (re.compile(r"\bbataoge\b"), "batayega"),
    (re.compile(r"\bBataoge\b"), "Batayega"),
    (re.compile(r"\bdoge\b"), "dega"),
    (re.compile(r"\bDoge\b"), "Dega"),
    (re.compile(r"\bbolo\b"), "bol"),
    (re.compile(r"\bdekho\b"), "dekh"),
    (re.compile(r"\bbaitho\b"), "baith"),
    (re.compile(r"\broko\b"), "rok"),
    (re.compile(r"\blena\b"), "le"),
    (re.compile(r"\bdena\b"), "de"),
]


def apply_hinglish_pronoun(line_text: str, pronoun: str = HINGLISH_PRONOUN) -> str:
    """Applies pronoun conversion to Hinglish text. If pronoun == 'tu', converts tum -> tu forms."""
    if pronoun != "tu":
        return line_text
    res = line_text
    for pat, rep in _TUM_TO_TU_MAP:
        res = pat.sub(rep, res)
    return res


def get_part_of_day(hour: int | None = None) -> str:
    """Returns 'late_night', 'morning', 'afternoon', or 'evening' based on clock hour."""
    if hour is None:
        hour = datetime.now(UTC).hour
    if 0 <= hour < 5:
        return "late_night"
    elif 5 <= hour < 12:
        return "morning"
    elif 12 <= hour < 17:
        return "afternoon"
    elif 17 <= hour < 23:
        return "evening"
    else:
        return "late_night"


LINE_BANKS: Final[dict[str, dict[str, dict[int, list[str]]]]] = {
    "hinglish": {
        "casual": {
            0: [  # Polite everyday spoken style ("aap"), no bureaucratic government words
                "Namaste {nick}, bataiye aaj kya kaam karna hai?",
                "Main taiyyar hoon {nick}. Aap agla command de sakte hain.",
                "Aapki agli request ka intezar hai {nick}.",
                "System active hai {nick}, kahiye kis cheez mein help karoon?",
                "Namaste {nick}, desktop control ready hai. Aapka agla step?",
                "Bataiye {nick}, aaj kaunse tasks line up kiye hain?",
                "Aap jab kahein shuru karte hain {nick}.",
                "Main sun raha hoon {nick}, batayein kya karna hai.",
                "System idle state mein hai {nick}, aap instruction de sakte hain.",
                "All controls operational hain {nick}, aapka order?",
                "Bataiye {nick}, files ya apps mein se kya handle karna hai?",
                "Ready hoon {nick}, aap command batayein.",
            ],
            1: [  # Friendly "tum", light warm wit
                "Haanji {nick}! Sab badhiya? Kaho aaj kya niptana hai?",
                "Arre {nick}, bolo kya plan banaya hai aaj ka?",
                "Hazir hoon {nick}! Aaj kaunsa task niptana hai?",
                "Controls ready hain {nick}, batao kahan se shuru karein.",
                "Chalo {nick}, shuru karte hain. Kya instruction hai?",
                "Hey {nick}! Chai-coffee ho gayi ya seedha kaam pe lagein?",
                "Main toh tayyar baitha hoon {nick}, agla task batao.",
                "Sunte hi aa gaya {nick}, bolo kya madad chahiye?",
                "Haan {nick}, batao aaj kya automate karna hai?",
                "Aapke hukum ka intezar tha {nick}, chalo shuru karein.",
                "Hello {nick}! Aaj screen pe kya chalana hai?",
                "Bolo {nick}, computer ko smoothly chalate hain.",
            ],
            2: [  # Confident, witty teasing
                "Aao {nick}! Aaj kitne tasks mere upar daalne ka plan hai?",
                "Hazir hoon {nick}! Umeed hai aaj koi mazedaar task doge.",
                "Sunte hi dauda chala aaya {nick}. Batao kya storm create karna hai?",
                "Online aate hi bula liya {nick}. Chalo jaldi batao kya scene hai.",
                "Dekho kaun aaya. Boliye sarkar, kya hukum hai?",
                "Main toh subah se wait kar raha tha {nick}. Lao pending kaam do.",
                "Lagta hai aaj full productive mode mein ho {nick}. Kya order hai?",
                "Screen on hui aur main hazir. Batao {nick} kahan se shuru karein?",
                "Aao {nick}, dekhte hain aaj tumhare checklist mein kya naya hai.",
                "Bolo {nick}, aaj computer ke kaunse kone mein safai karni hai?",
                "Hazir janab! Thoda dimaag chalane wala task dena aaj.",
                "Lo main aa gaya {nick}, ab batao aage ka roadmap.",
            ],
            3: [  # Sharp, self-aware witty banter (NO belittling, warm companion)
                "Lo {nick} aa gaye! Aaj fir bina plan ke order doge ya list tayyar hai?",
                "Aao aao {nick}, aakhirkaar laptop ka dhakkan khol hi liya.",
                "Hazir hoon {nick}. Dekhte hain aaj kitna dimaag ghisna padega.",
                "Bolo {nick}, aaj kitne pending tasks niptane hain?",
                "Main ready hoon {nick}, bas instructions thode seedhe dena.",
                "Finally online aa hi gaye {nick}! Chalo ab jaldi se kaam shuru karo.",
                "Dekhte hain aaj hum dono milke kitna kaam nipatate hain, shuru ho jao.",
                "Hukum kijiye {nick}, tab tak main thoda RAM khali kar leta hoon.",
                "Lao {nick}, aaj ke saare complicated tasks mere aage fek do.",
                "Ready hoon {nick}. Umeed hai aaj beech mein browser crash nahi karoge.",
                "Aao {nick}, aaj speedrun maarte hain tasks ka. Command do.",
                "Hazir! Bina break liye kaam karenge ya beech mein phone scroll hoga?",
            ],
        },
        "running": {
            0: [
                "Task execute ho raha hai {nick}, thoda sa intezar karein.",
                "Nirdesh par process chal raha hai {nick}.",
                "Steps sequentially process ho rahe hain.",
                "System aapke diye commands execute kar raha hai.",
                "Background process active hai {nick}.",
                "Workflow commands par kaam chal raha hai.",
                "Steps progress mein hain {nick}, thoda samay lagega.",
                "Task evaluation chal raha hai.",
                "Action sequence execute ho raha hai {nick}.",
                "Agla step initiate ho raha hai.",
                "Data process ho raha hai {nick}, bas kuch pal.",
                "System background mein process kar raha hai.",
            ],
            1: [
                "Nipta raha hoon {nick}, bas ek minute do.",
                "Kaam pe laga hua hoon, thoda sa sabr rakho {nick}.",
                "Steps smoothly chal rahe hain {nick}, screen dekhte raho.",
                "Bas ho hi gaya samajho {nick}, processor line pe hai.",
                "Task queue mein process ho raha hai, jaldi update deta hoon.",
                "Kaam chalu hai {nick}, bina kisi rukawat ke aage badh raha hai.",
                "Gears turn ho rahe hain {nick}, ek second do.",
                "Processing chalu hai {nick}, almost wahan pahunch gaye.",
                "Step-by-step nipta raha hoon {nick}, sab control mein hai.",
                "Execution on track hai {nick}, bas wrap up hone wala hai.",
                "Background mein speed se kaam ho raha hai {nick}.",
                "Chhota sa step bacha hai {nick}, abhi final touch deta hoon.",
            ],
            2: [
                "Ruko zara, sabr karo {nick}... processor garam ho raha hai.",
                "Nipta raha hoon, tab tak aaram se chair pe stretch kar lo {nick}.",
                "Process jaari hai, umeed hai app beech mein nakhre nahi karegi.",
                "Dhyan se kaam kar raha hoon {nick}, palkein mat jhapkao.",
                "Wheel ghoom raha hai full speed mein, bas do second aur {nick}.",
                "Heavy lifting chal rahi hai {nick}, thoda focus lag raha hai.",
                "Bits aur pixels move ho rahe hain {nick}, mouse mat hilao abhi.",
                "Processing chal rahi hai, thoda cooling fan chalne do.",
                "Line by line nipta raha hoon {nick}, gaadi full speed pe hai.",
                "App ko thoda manana pad raha hai {nick}, bas ho hi gaya.",
                "Lag gaya hoon kaam pe, tab tak paani ka sip le lo {nick}.",
                "Speed check karna {nick}, bullet train ki tarah step chal raha hai.",
            ],
            3: [
                "Ruko bhai {nick}, robot hoon jaadugar nahi, do second do.",
                "Chal raha hai kaam, bar-bar click mat karo warna app latak jayegi.",
                "Patience rakho {nick}, rocket nahi uda rahe, steps execute ho rahe hain.",
                "Kaam fast speed mein process ho raha hai {nick}, ek second ruko.",
                "Kaam ho raha hai {nick}, cursor pe ungli thodi der shaant rakho.",
                "Speed run chal raha hai {nick}, steps line mein execute ho rahe hain.",
                "Crunching numbers as fast as I can, bas thoda sa sabr.",
                "Dheere dheere sab steps complete kar raha hoon, tension mat lo.",
                "Processing mode ON hai, beech mein distraction nahi chahiye.",
                "Full power pe chal raha hai task {nick}, bas finishing line samne hai.",
                "Ho raha hai kaam, tab tak deep breath le lo {nick}.",
                "Code apna kaam kar raha hai {nick}, result bas screen pe aane wala hai.",
            ],
        },
        "success": {
            0: [
                "Task poora ho gaya hai {nick}.",
                "Kaam complete ho gaya hai {nick}.",
                "Aapka task finish ho gaya hai {nick}.",
                "Steps complete ho gaye hain {nick}.",
                "Command execute ho gaya hai {nick}.",
                "Task done {nick}, sab theek se chal gaya.",
                "Aapka request process ho gaya hai {nick}.",
                "Action complete ho gaya hai {nick}.",
                "Execution complete ho gaya hai {nick}.",
                "Result ready hai {nick}, task finish ho gaya.",
                "Aapka order complete kar diya gaya hai {nick}.",
                "Kaam theek se complete ho gaya hai {nick}.",
            ],
            1: [
                "Lo {nick}, kaam ekdum time par nipta diya!",
                "Task complete ho gaya {nick}, sab first class hai.",
                "Ho gaya kaam! Check kar lo bilkul perfect hai {nick}.",
                "Done and dusted {nick}! Agla task batao kya hai.",
                "Mission successful {nick}! Aage ka order sunao.",
                "Sab set kar diya hai {nick}, ek baar screen pe dekh lo.",
                "Yeh wala step smoothly finish ho gaya {nick}.",
                "Kaam done {nick}! Agla challenge lao.",
                "Nipta diya {nick}, bina kisi jhanjhat ke.",
                "All done {nick}! Everything is green and clean.",
                "Ekdum time pe wrap up kar diya {nick}.",
                "Task finish ho gaya {nick}, check karke batao.",
            ],
            2: [
                "Dekha? Bina kisi delay ke nipta diya na {nick}!",
                "Kaam khatam! Ab bolo party kab de rahe ho {nick}?",
                "Speed check ki {nick}? Ekdum smooth kaam hua hai.",
                "Ho gaya! Ab thodi tareef banti hai meri {nick}.",
                "Itni aasani se kar diya jaise makhan pe chhuri chala di ho.",
                "Task done {nick}. Agla task thoda aur interesting dena.",
                "Boom! Problem solved before you even blinked {nick}.",
                "Nailed it! Ek hi attempt mein perfect result {nick}.",
                "Lo finish! Ab batao aage kaunsa panga lena hai.",
                "Kaam done {nick}, full accuracy ke sath.",
                "Dekho kitni jaldi sambhal liya, ekdum clean execution.",
                "Task cleared from checklist {nick}, next please!",
            ],
            3: [
                "Lo nipta diya {nick}! Ab agla order sunao bina timepass ke.",
                "Finally done {nick}! Ab coffee break banta hai ya aage badhein?",
                "Sambhal liya maine sab {nick}. Ab aage kya karna hai bolo.",
                "Dekha mera jalwa {nick}? Ek jhatke mein kaam finish.",
                "Done! Agla task thoda tough dena, yeh toh aasan tha.",
                "Finish kar diya {nick}. Checklist se ek aur task gayab.",
                "Wrapped up cleanly! Agle mission ka signal do {nick}.",
                "Kaam over! Ab batao next kya tod-fod karni hai.",
                "Mission accomplished {nick}, fast and furious style mein.",
                "Done deal! Results screen pe hain, aage badho.",
                "Kaam niptane mein humara koi muqabla nahi {nick}, agla bolo.",
                "Poora task wrap up kar diya {nick}, smooth and solid.",
            ],
        },
        "failure": {
            # Invariant: ONE flavor line only (before or after facts), facts verbatim, no repeated "details neeche"
            0: [
                "Task poora nahi ho saka {nick}. Error details neeche di gayi hain.",
                "Execution beech mein ruk gaya {nick}. Technical info neeche hai.",
                "Task execute karte waqt dikkat aayi {nick}. Details neeche check karein.",
                "Kaam poora nahi ho paya {nick}. Error message neeche attached hai.",
                "Process complete nahi ho saka {nick}. Exact details neeche hain.",
                "Command execute nahi ho paya {nick}. Reason neeche likha hai.",
                "Task fail ho gaya {nick}. Technical log neeche dekhein.",
                "Execution mein error aaya {nick}. Details neeche check kar sakte hain.",
                "Request execute nahi ho saka {nick}. Neeche error info di gayi hai.",
                "Task complete karne mein problem aayi {nick}. Full details neeche hain.",
                "Kaam aage nahi badh saka {nick}. Issue ki details neeche hain.",
                "System is task ko poora nahi kar saka {nick}. Neeche error details hain.",
            ],
            1: [
                "Ek choti si dikkat aa gayi {nick}.",
                "Lagta hai yeh step poora nahi ho paya.",
                "Raste mein thoda jhatka laga {nick}.",
                "Yeh task beech mein atak gaya {nick}.",
                "Kuch gadbad ho gayi is step mein.",
                "System ne is step ko hold pe daal diya {nick}.",
                "Yeh command chalte chalte stumble ho gayi.",
                "Thoda sa issue create ho gaya {nick}.",
                "App ne aage badhne se inkaar kar diya.",
                "Is step mein ek roadblock aa gaya {nick}.",
                "Thoda interrupt ho gaya execution {nick}.",
                "Yeh wala action successfully land nahi hua.",
            ],
            2: [
                "Lagta hai PC ne thoda nakhra dikhaya aaj {nick}.",
                "Arey re, yahan aake gaadi atak gayi {nick}.",
                "Window ne coordinate nahi kiya is baar.",
                "Machine bhi lagta hai thoda sa thak gayi hai {nick}.",
                "Yeh app cooperate karne ke mood mein nahi dikh rahi.",
                "Thoda sa panga ho gaya {nick}, step phans gaya.",
                "Lagta hai software ne chhota sa tantrum throw kiya hai.",
                "Roadblock aa gaya {nick}, software turn lene ko tayyar nahi.",
                "Gaadi yahan aake tham gayi {nick}.",
                "Software ka mood thoda off lag raha hai is point pe.",
                "App ne temporary red light dikha di {nick}.",
                "Ek minor glitch ne rasta rok liya {nick}.",
            ],
            3: [
                "Software ne seedha hath khade kar diye {nick}.",
                "System ne googly phek di is step pe {nick}.",
                "Lagta hai app ka mood thoda kharab hai aaj {nick}.",
                "Gadbad ho gayi {nick}, application ne brake maar di.",
                "Plan toh solid tha par app ne saath chhod diya.",
                "Crash landing ho gayi is step pe {nick}.",
                "App ne yahan aake full stop laga diya {nick}.",
                "Ek aur unexpected glitch system ki taraf se.",
                "Software ne yahan aake rasta band kar diya.",
                "Matrix mein chhota sa bug aa gaya lagta hai {nick}.",
                "App ne coordinate karne se saaf mana kar diya.",
                "Yeh step yahan aake freeze ho gaya {nick}.",
            ],
        },
        "serious_confirm": {
            # STRICT INVARIANT: 0 jokes across ALL roast levels (0-3), plain spoken Hinglish
            0: [
                "Dhyan dein: yeh destructive action hai. Aage badhne se pehle please check kar lijiye.",
                "Yeh step files ya settings ko badal sakta hai. Kya aap sure hain {nick}?",
                "Yeh sensitive task hai. Ek baar review kar lijiye, confirm karne par hi chalega.",
                "Rukiye: yeh step system data change karega. Aage badhein ya cancel karein?",
                "Important: yeh command destructive hai {nick}. Ek baar verify kar lijiye.",
                "Dhyan se {nick}: yeh action revert nahi ho sakta. Aage badhne ki permission dein?",
            ],
            1: [
                "Dhyan dein {nick}: yeh destructive action hai. Aage badhne se pehle please check kar lo.",
                "Yeh step files ya settings ko badal sakta hai. Kya tum sure ho {nick}?",
                "Yeh sensitive task hai {nick}. Ek baar review kar lo, confirm karne par hi chalega.",
                "Ruko {nick}: yeh step system data change karega. Aage badhein ya cancel karein?",
                "Important {nick}: yeh command destructive hai. Ek baar verify kar lo.",
                "Dhyan se {nick}: yeh action revert nahi ho sakta. Aage badhne ki permission do?",
            ],
            2: [
                "Dhyan se {nick}: yeh action files ya data ko permanently badal dega. Confirm karo.",
                "Warning {nick}: is step ke baad undo karna mushkil hoga. Confirm karo aage badhein?",
                "Yeh critical step hai {nick}. Ek baar check kar lo, confirm karne par hi run hoga.",
                "Ruko {nick}: data modify hone wala hai. Kya waqai yeh step chalana hai?",
                "Important check {nick}: yeh destructive action hai. Proceed karein ya rok dein?",
                "Dhyan dein {nick}: is action ka rollback nahi hai. Approval do toh badhein.",
            ],
            3: [
                "Important {nick}: yeh operation high-impact aur permanent hai. Approval zaroori hai.",
                "Warning {nick}: yeh action system data modify karega, bina approval ke nahi chalega.",
                "Double check kar lo {nick}: is step ka koi undo nahi hai. Confirm karo.",
                "Yeh critical command hai {nick}. Review karke bolo, aage badhein ya cancel karein?",
                "System alert {nick}: yeh destructive change karega. Approval confirm karo.",
                "Dhyan se {nick}: rollback possible nahi hai. Confirm karo agar execute karna hai.",
            ],
        },
        "empathetic": {
            # STRICT INVARIANT: Respectful, never promises an unstarted action
            0: [
                "Samajh sakta hoon {nick}. Main poore dhyan se aapki sahayata karunga.",
                "Yeh sthiti thodi kathin ho sakti hai {nick}. Hum ise step-by-step dekhenge.",
                "Chinta na karein {nick}, aap jab kahein hum aage badhenge.",
                "Aapki pareshani samajh aati hai {nick}. Main dhyan se nirdesh follow karunga.",
                "Sanyam rakhein {nick}, hum milkar ise theek karne ka rasta nikalenge.",
                "Main yahan aapki sahayata ke liye hazir hoon {nick}.",
            ],
            1: [
                "Tension mat lo {nick}, main sath hoon. Milke isko tackle karenge.",
                "Samajh raha hoon {nick}, thoda frustrating ho sakta hai. Aaram se dekhte hain.",
                "Thoda sa relax karo {nick}, sab sorted tareeqe se manage karenge.",
                "Pareshan mat ho {nick}, technical cheezein hain, hal zaroor nikal aayega.",
                "Main sun raha hoon {nick}, aaram se batao kya step lena hai.",
                "Fikar mat karo {nick}, step-by-step aage badhenge.",
            ],
            2: [
                "Deep breath lo {nick}, itna stress lene ki zaroorat nahi hai.",
                "Thoda heavy lag raha hoga {nick}, par fikar mat karo, hum dekh lenge.",
                "Aaram se baitho {nick}, aisi dikkat aati rehti hai, solution nikaal lenge.",
                "Thoda sa pause lo {nick}, jab ready ho tab agla instruction dena.",
                "Koi baat nahi {nick}, sab theek ho jayega. Hum isse deal kar lenge.",
                "Stress mat lo {nick}, aaram se handle karenge.",
            ],
            3: [
                "Itna load mat lo {nick}, choti si baat hai, theek ho jayegi.",
                "Thoda mind cool rakho {nick}, aaram se sort out karenge.",
                "Gussa hone se problem solve nahi hogi {nick}. Shanti se step decide karo.",
                "Machine ke nakhre hain {nick}, dil pe mat lo. Aage ka socho.",
                "Tension lene se code theek nahi hoga {nick}, relax karo.",
                "Itne chote issue pe pareshan mat ho {nick}, hum manage kar lenge.",
            ],
        },
        "part_of_day": {
            0: [
                "Namaste {nick}, shubh prabhat.",
                "Good afternoon {nick}, system operational hai.",
                "Good evening {nick}, bataiye kya kaam hai.",
                "Raat ke {hour} baj rahe hain {nick}, system ready hai.",
                "Kahiye {nick}, is samay kya instruction hai?",
                "System active hai {nick}, bataiye.",
            ],
            1: [
                "Good morning {nick}! Aaj din ki shuruat kahan se karein?",
                "Good afternoon {nick}! Lunch ho gaya ya kaam mein busy the?",
                "Good evening {nick}! Aaj ka din kaisa raha?",
                "Arre {nick}, raat ke {hour} baj gaye hain! Abhi tak jage ho?",
                "Itni raat ko screen pe kya chal raha hai {nick}?",
                "Subah subah ready ho gaye {nick}! Boliye kya task hai.",
            ],
            2: [
                "Good morning {nick}! Coffee ka cup uthao aur command do.",
                "Afternoon slump ko beat karte hain {nick}, bolo kya task hai.",
                "Evening wrap-up ka time ho gaya {nick}, pending tasks niptayein?",
                "Raat ke {hour} baje coding ya research? Lagta hai sleep schedule hil gaya hai {nick}.",
                "Itni der raat ko jagna sehat ke liye theek nahi {nick}, par bolo kya kaam hai.",
                "Subah subah direct laptop on! Full dedication dikh raha hai {nick}.",
            ],
            3: [
                "Raat ke {hour} baj rahe hain {nick}! Owl mode activate kar liya kya?",
                "Itni raat ko kaam kar rahe ho, ya insomnia ne pakad liya hai {nick}?",
                "Subah {hour} baje bina coffee ke orders de rahe ho {nick}?",
                "Afternoon mein thoda aalas aa raha tha par tum aa gaye {nick}.",
                "Sham dhal gayi {nick}, abhi tak laptop se chipke hue ho?",
                "Midnight grind chalu hai {nick}! Health ka dhyan rakho thoda.",
            ],
        },
        "declined_cancelled": {
            0: [
                "Task cancel kar diya gaya hai {nick}.",
                "Karyavahi rok di gayi hai.",
                "Operation user nirdesh par cancel hua.",
                "Action execute nahi kiya gaya, status cancelled.",
                "Task cancel. System standby par hai.",
                "Command dismiss kar diya gaya hai {nick}.",
            ],
            1: [
                "Theek hai {nick}, task cancel kar diya.",
                "No problem {nick}, step rok diya gaya hai.",
                "Jaisa aap kahein {nick}, yeh step drop kar diya.",
                "Cancel confirmed {nick}. Agla instruction batao.",
                "All good {nick}, action stop kar diya gaya hai.",
                "Order cancel ho gaya {nick}, standing by.",
            ],
            2: [
                "Chalo theek hai, task cancel. Better safe than sorry {nick}!",
                "Step drop kar diya {nick}. Achha hua re-think kar liya.",
                "Hata diya task {nick}, koi badlav nahi hua system mein.",
                "Cancel confirmed! Ab bolo agla kya move hai {nick}?",
                "Order abort kar diya {nick}, bilkul clean.",
                "Done, step rok diya gaya hai {nick}.",
            ],
            3: [
                "Order cancelled! Tumhara mann, tumhari marzi {nick}.",
                "Drop kar diya task {nick}. Mood change ho gaya kya?",
                "Step cancel ho gaya. Chalo aage ka plan batao {nick}.",
                "Aborted! Sahi time pe brake maar di {nick}.",
                "Theek hai, nahi karte. Agla task sunao ab.",
                "Action dismissed {nick}. What's next on your mind?",
            ],
        },
        "asking_clarification": {
            0: [
                "Aage badhne se pehle ek cheez confirm karni hai {nick}:",
                "Kripya nimnlikhit vikalp chunein:",
                "Clarity aavashyak hai, kripya specify karein {nick}:",
                "Action execute karne se pehle kripya batayein:",
                "Instruction thoda sa clarify karein {nick}:",
                "Agla step lene ke liye aapka input chahiye:",
            ],
            1: [
                "Aage badhne se pehle ek baat bata do {nick}:",
                "Thoda sa doubt hai {nick}, kaunsa option pick karein?",
                "Ek second {nick}, yahan thodi clarity chahiye:",
                "Batao {nick}, isme se kaunsa rasta lena hai?",
                "Ek quick clarification chahiye {nick}:",
                "Yeh wala confirm kar do {nick}, fir turant shuru karte hain:",
            ],
            2: [
                "Ruko zara {nick}, yahan do raaste hain. Kaunsa chunoon?",
                "Thoda sa confusion hai {nick}, confirm karo aage kya karein:",
                "Ek chhoti si baat clear kar do {nick}, fir bullet train chalate hain:",
                "Hey {nick}, isme se kaunsa target fix karna hai?",
                "Help me out here {nick}: exact kaunsa option prefer karoge?",
                "Thoda hint do {nick}, kaunsa path follow karna hai:",
            ],
            3: [
                "Arre {nick}, thoda clarify toh karo, mind reader thodi na hoon:",
                "Batao kaunsa option select karna hai, guess work nahi chalega {nick}:",
                "Instructions thode vague hain {nick}, confirm karo kya chahiye:",
                "Yahan aake gaadi ruki hai {nick}, clarify karo kaunsa step lein:",
                "Ek option chuno jaldi se {nick}, fir aage badhein:",
                "Doubt clear karo {nick}, tabhi agla move chalunga:",
            ],
        },
        "blocked_sensitive_window": {
            # STRICT INVARIANT: SERIOUS, 0 jokes across ALL roast levels (Plain spoken Hinglish)
            0: [
                "Ye window sensitive lag rahi hai, isliye screenshot cloud ko nahi bheja.",
                "Foreground app sensitive hai, isliye screen capture cloud ko nahi bheja gaya.",
                "Ye application private lag rahi hai, maine screen send nahi ki.",
                "Sensitive screen detect hui hai, frame cloud ko bhejna safely skip kar diya.",
                "Ye window private category mein aati hai, iska screenshot nahi liya gaya.",
                "Screen capture rok diya gaya hai kyunki foreground window sensitive hai.",
            ],
            1: [
                "Ye window sensitive lag rahi hai {nick}, isliye screenshot cloud ko nahi bheja.",
                "Foreground app sensitive hai {nick}, isliye screen capture cloud ko nahi bheja gaya.",
                "Ye application private lag rahi hai {nick}, maine screen send nahi ki.",
                "Sensitive screen detect hui hai {nick}, frame cloud ko bhejna safely skip kar diya.",
                "Ye window private category mein aati hai {nick}, iska screenshot nahi liya gaya.",
                "Screen capture rok diya gaya hai {nick}, kyunki foreground window sensitive hai.",
            ],
            2: [
                "Ye window sensitive lag rahi hai {nick}, isliye screenshot cloud ko nahi bheja.",
                "Foreground app sensitive hai {nick}, isliye screen capture cloud ko nahi bheja gaya.",
                "Ye application private lag rahi hai {nick}, maine screen send nahi ki.",
                "Sensitive screen detect hui hai {nick}, frame cloud ko bhejna safely skip kar diya.",
                "Ye window private category mein aati hai {nick}, iska screenshot nahi liya gaya.",
                "Screen capture rok diya gaya hai {nick}, kyunki foreground window sensitive hai.",
            ],
            3: [
                "Ye window sensitive lag rahi hai {nick}, isliye screenshot cloud ko nahi bheja.",
                "Foreground app sensitive hai {nick}, isliye screen capture cloud ko nahi bheja gaya.",
                "Ye application private lag rahi hai {nick}, maine screen send nahi ki.",
                "Sensitive screen detect hui hai {nick}, frame cloud ko bhejna safely skip kar diya.",
                "Ye window private category mein aati hai {nick}, iska screenshot nahi liya gaya.",
                "Screen capture rok diya gaya hai {nick}, kyunki foreground window sensitive hai.",
            ],
        },
        "masking_note": {
            # STRICT INVARIANT: SERIOUS, plain spoken Hinglish
            0: [
                "Maine card number aur secrets chhupa diye hain, save nahi hue.",
                "Sensitive details (card/OTP) hide kar di hain, safe store hui hain.",
                "Private tokens ko mask kar diya gaya hai, logs ya database mein save nahi hue.",
                "Maine confidential information mask kar di hai, yeh safe hai.",
                "Sensitive information redact kar di gayi hai taaki secure rahe.",
                "Secrets ko hide kar diya gaya hai, safe format mein save kiya hai.",
            ],
            1: [
                "Maine card number aur secrets chhupa diye hain {nick}, save nahi hue.",
                "Sensitive details (card/OTP) hide kar di hain {nick}, safe store hui hain.",
                "Private tokens ko mask kar diya gaya hai {nick}, logs ya database mein save nahi hue.",
                "Maine aapki confidential information mask kar di hai {nick}, yeh safe hai.",
                "Sensitive information redact kar di gayi hai {nick}, taaki secure rahe.",
                "Secrets ko hide kar diya gaya hai {nick}, safe format mein save kiya hai.",
            ],
            2: [
                "Maine card number aur secrets chhupa diye hain {nick}, save nahi hue.",
                "Sensitive details (card/OTP) hide kar di hain {nick}, safe store hui hain.",
                "Private tokens ko mask kar diya gaya hai {nick}, logs ya database mein save nahi hue.",
                "Maine aapki confidential information mask kar di hai {nick}, yeh safe hai.",
                "Sensitive information redact kar di gayi hai {nick}, taaki secure rahe.",
                "Secrets ko hide kar diya gaya hai {nick}, safe format mein save kiya hai.",
            ],
            3: [
                "Maine card number aur secrets chhupa diye hain {nick}, save nahi hue.",
                "Sensitive details (card/OTP) hide kar di hain {nick}, safe store hui hain.",
                "Private tokens ko mask kar diya gaya hai {nick}, logs ya database mein save nahi hue.",
                "Maine aapki confidential information mask kar di hai {nick}, yeh safe hai.",
                "Sensitive information redact kar di gayi hai {nick}, taaki secure rahe.",
                "Secrets ko hide kar diya gaya hai {nick}, safe format mein save kiya hai.",
            ],
        },
        "idle": {
            0: [
                "System idle state mein hai {nick}.",
                "Standing by for instructions.",
                "Services ready hain, aap command de sakte hain.",
                "System active hai aur commands ki pratiksha mein hai.",
                "Awaiting your next request {nick}.",
                "All systems ready.",
            ],
            1: [
                "Main ready hoon {nick}, jab marzi bolo.",
                "Kuch kaam hai toh batao {nick}, standby pe hoon.",
                "Batao {nick}, agla kya task automate karein?",
                "Screen pe nazar hai {nick}, command sunao.",
                "Standing by {nick}, aaram se instruction do.",
                "Ready and waiting {nick}!",
            ],
            2: [
                "Main yahan idle baitha hoon {nick}, kuch kaam dhandha do.",
                "Bolo {nick}, shanti zyada der bardasht nahi hoti.",
                "Ready hoon {nick}, screen dekh ke instruction do.",
                "Standby pe hoon {nick}, laptop ko thoda kaam pe lagao.",
                "Chalo {nick}, koi naya task shuru karein?",
                "Waiting for your signal {nick}!",
            ],
            3: [
                "Main idhar boring mode mein hoon {nick}, lao kuch task do.",
                "Aalas chhod ke agla order do {nick}.",
                "System cooling mode mein hai {nick}, kuch heavy kaam lao.",
                "Hazir hoon {nick}, cursor hila rahe ho ya task doge?",
                "Standing by! Screen dekh ke time mat nikalo {nick}.",
                "Lao agla task, waiting for your instruction {nick}.",
            ],
        },
    },
    "english": {
        "casual": {
            0: [
                "Good day {nick}. How may I assist you today?",
                "System operational. Awaiting your instructions, {nick}.",
                "Standing by for commands, {nick}.",
                "Nexus services are active and ready.",
                "Ready to proceed with your workflow, {nick}.",
                "All systems normal. Please state your task, {nick}.",
                "System idle. Standing by for instructions.",
                "Awaiting your input, {nick}.",
                "Desktop controls are ready to execute commands.",
                "Ready whenever you are, {nick}.",
                "All modules loaded. State your request.",
                "System online and prepared for tasks, {nick}.",
            ],
            1: [
                "Hey {nick}! What are we tackling today?",
                "All systems green, {nick}. What's on the agenda?",
                "Ready when you are, {nick}! Tell me where to start.",
                "Good to see you, {nick}. Let's get things rolling.",
                "Standing by and ready to help, {nick}.",
                "Hey there, {nick}! How can I make things easier right now?",
                "Ready to assist, {nick}. What's first on your list?",
                "Let's get some work done today, {nick}. What's the plan?",
                "Controls ready, {nick}. Give me the word.",
                "Good to have you back, {nick}. Let's dive in.",
                "Reporting for duty, {nick}. What can I do for you?",
                "Ready to roll, {nick}! Tell me what to execute.",
            ],
            2: [
                "Well look who showed up! What's the master plan, {nick}?",
                "Ready and waiting, {nick}. Give me something fun to automate.",
                "I was starting to think you forgot about me, {nick}. What's the mission?",
                "At your service! Ready to power through some tasks, {nick}.",
                "Online and fully caffeinated. What are we optimizing today, {nick}?",
                "Reporting for duty! Let's clear out that backlog, {nick}.",
                "Hey {nick}, got any interesting challenges for me today?",
                "Ready to execute! Keep the commands coming, {nick}.",
                "Let's see what's on today's agenda, {nick}.",
                "Back in action! Give me your next target, {nick}.",
                "Ready to tackle whatever you throw at me, {nick}.",
                "All set, {nick}! Let's make short work of this queue.",
            ],
            3: [
                "Ah, back at your desk finally, {nick}? Let's see the queue.",
                "Ready to execute, {nick}. Clear instructions appreciated.",
                "Here I am, ready to take on the heavy lifting for you, {nick}.",
                "Standing by, {nick}. Let's get down to business.",
                "Present and accounted for. Hit me with your requests, {nick}.",
                "Ready to speed through some tasks, {nick}. What's first?",
                "Online! Let's see if we can finish the checklist early today, {nick}.",
                "Awaiting orders, {nick}. Let's keep the momentum going.",
                "Ready for action! Don't hold back, {nick}.",
                "Back again, {nick}! Let's knock out some work.",
                "Standing by, {nick}. Let's see how much we can automate today.",
                "Ready, {nick}. Give me something that really tests my speed.",
            ],
        },
        "running": {
            0: [
                "Task execution in progress, {nick}. Please wait.",
                "Processing instructed steps.",
                "Executing workflow commands, {nick}.",
                "Action sequence is currently running.",
                "Background processes active, {nick}.",
                "Evaluating task progression.",
                "Sequencing operations, {nick}.",
                "Processing parameters.",
                "Executing desktop actions, {nick}.",
                "Task running smoothly in background.",
                "Processing instructed pipeline, {nick}.",
                "Operation in progress. Awaiting completion.",
            ],
            1: [
                "On it, {nick}! Give me just a second.",
                "Crunching the steps right now, almost there {nick}.",
                "Working through the actions, keep an eye on screen.",
                "Making solid progress, wrap up coming right up, {nick}.",
                "Handling this for you, {nick}. Hang tight.",
                "In motion! Step sequence is executing smoothly, {nick}.",
                "Almost finished, {nick}. Putting things in place.",
                "Processing the request right now, {nick}.",
                "Stepping through the actions, {nick}. Looking good.",
                "Underway, {nick}! Wrapping up the final pieces.",
                "Working the magic, {nick}. One moment.",
                "Running smoothly, {nick}. Results incoming.",
            ],
            2: [
                "Hang tight, cooking up the results right now, {nick}.",
                "Moving bits and pixels around. Don't touch anything yet, {nick}.",
                "Working on it! Fingers crossed the app behaves smoothly.",
                "Hold on, gears are turning at maximum torque, {nick}.",
                "Processing... try not to blink or you might miss it, {nick}.",
                "Heavy lifting underway. You can sit back and relax, {nick}.",
                "Running full throttle, {nick}. Almost across the line.",
                "Processing at speed! Keep your eyes on the screen, {nick}.",
                "Chewing through the steps, {nick}. Won't be long now.",
                "Action sequence underway. Stand by for the green light, {nick}.",
                "Working on this task, {nick}. Fast and clean.",
                "Handling this right now, {nick}. Hold tight.",
            ],
            3: [
                "Executing now, {nick}. Hold on a second.",
                "Patience, {nick}. Crunching numbers as fast as silicon allows.",
                "Working on it! Sit tight and let the machine do its job, {nick}.",
                "Processing sequence engaged. Don't spam the mouse, {nick}.",
                "Pushing processors to full capacity for you, {nick}.",
                "In progress, {nick}. Precision takes a few moments.",
                "Running the steps at speed, {nick}. Almost there.",
                "Working through the checklist, {nick}. Keep calm.",
                "Chewing through the operations right now, {nick}.",
                "Moving fast, {nick}. Wrap up is imminent.",
                "Silicon doing the heavy lifting, {nick}. Stand by.",
                "Task underway, {nick}. Delivering in three, two, one...",
            ],
        },
        "success": {
            0: [
                "Task completed successfully, {nick}.",
                "Operation executed without errors.",
                "All steps verified and complete, {nick}.",
                "Action sequence finished successfully.",
                "Execution finished, {nick}. Ready for next command.",
                "Status: Completed. All parameters satisfied.",
                "Successfully executed, {nick}.",
                "Operation finished with status OK.",
                "Step sequence complete, {nick}.",
                "Task wrapped up cleanly without issues.",
                "Execution verified, {nick}.",
                "All instructed actions completed successfully.",
            ],
            1: [
                "All done, {nick}! Everything executed smoothly.",
                "Wrapped that up for you, clean and fast, {nick}.",
                "Task complete, {nick}! What's next on the list?",
                "Mission accomplished, {nick}. Take a look.",
                "Done and dusted, {nick}! Ready for whatever you have next.",
                "Handled smoothly, {nick}. Everything is in order.",
                "All set, {nick}! That went off without a hitch.",
                "Finished, {nick}! Ready for the next instruction.",
                "Clean execution, {nick}. What do we do next?",
                "Task done, {nick}! Moving right along.",
                "Sorted out cleanly, {nick}. Take a look.",
                "Wrapped up on time, {nick}! On to the next one.",
            ],
            2: [
                "Handled smoothly before you even noticed, {nick}!",
                "Finished! Fast, efficient, and precise as usual, {nick}.",
                "Look at that speed, {nick}! Smooth execution complete.",
                "Nailed it on the first try, {nick}. What's our next conquest?",
                "Boom, done! Consider that problem solved, {nick}.",
                "Done in record time, {nick}. What else you got?",
                "Checked off the list with zero drama, {nick}.",
                "Flawless execution, {nick}! What's the next mission?",
                "Solved cleanly, {nick}. Give me something tougher next time.",
                "Wrapped up like a pro, {nick}. Ready for more.",
                "Fast, clean, and accurate, {nick}. Take a peek.",
                "Done deal, {nick}! Onward to the next task.",
            ],
            3: [
                "Done, {nick}! Try to keep the momentum going.",
                "Managed that for you without breaking a sweat, {nick}.",
                "Wrapped up, {nick}. Next task, please!",
                "Complete! On to the next challenge, {nick}.",
                "Task eliminated from the queue, {nick}.",
                "Handled with precision, {nick}. What's next?",
                "Another task down, {nick}. Keep them coming.",
                "Finished cleanly, {nick}. Let's knock out another one.",
                "Task resolved, {nick}. Ready for the next round.",
                "Cleared from the board, {nick}. Moving forward.",
                "Boom! Handled with speed, {nick}.",
                "All wrapped up, {nick}. Let's keep moving.",
            ],
        },
        "failure": {
            0: [
                "An error occurred during task execution, {nick}.",
                "Step execution failed. Details logged below.",
                "Operation encountered an unexpected failure.",
                "Unable to complete task, {nick}.",
                "Execution terminated with error state.",
                "Action sequence stopped due to an error, {nick}.",
                "Application failed to respond within timeout.",
                "Process halted due to an execution error, {nick}.",
                "Encountered a technical fault during execution.",
                "Operation could not complete as specified, {nick}.",
                "Execution failed to verify target state.",
                "Task sequence interrupted by an error, {nick}.",
            ],
            1: [
                "Hit a small bump on this step, {nick}.",
                "Looks like this action didn't complete, {nick}.",
                "Ran into a minor issue here, {nick}.",
                "That step stumbled a bit, {nick}.",
                "Something interrupted the task, {nick}.",
                "We encountered a hiccup on this step, {nick}.",
                "This action didn't quite make it across the line, {nick}.",
                "A small roadblock stopped this step, {nick}.",
                "The application paused execution on this step, {nick}.",
                "Ran into a snag with this command, {nick}.",
                "Step interrupted before finishing, {nick}.",
                "Encountered an obstacle on this operation, {nick}.",
            ],
            2: [
                "Seems like the application refused to cooperate, {nick}.",
                "Ran into a roadblock here, {nick}.",
                "Well, that was unexpected. The app decided not to play along.",
                "The system hit a snag on this action, {nick}.",
                "Looks like the software took an unscheduled pause, {nick}.",
                "A minor setback, {nick}. The app stalled.",
                "Encountered some software friction here, {nick}.",
                "The window decided to be stubborn on this step, {nick}.",
                "Stumbled on a stubborn interface element, {nick}.",
                "The target application threw a wrench in the gears, {nick}.",
                "Action stalled due to application hesitation, {nick}.",
                "Hit a minor software wall on this step, {nick}.",
            ],
            3: [
                "Well, the application threw a fit and refused to move, {nick}.",
                "Crash landing on this step, {nick}.",
                "The computer threw a googly on this one, {nick}.",
                "Glitch in the software matrix, {nick}.",
                "That step flatlined unexpectedly, {nick}.",
                "The target app threw up an obstacle, {nick}.",
                "Stalled out on this step, {nick}.",
                "Hit a hard stop with this window, {nick}.",
                "Software resistance encountered, {nick}.",
                "The application put the brakes on this command, {nick}.",
                "Interrupted by an uncooperative UI element, {nick}.",
                "Execution got tripped up on this action, {nick}.",
            ],
        },
        "serious_confirm": {
            0: [
                "Attention: This action modifies system state. Do you want to proceed, {nick}?",
                "Confirmation required: This operation will alter files or processes.",
                "Caution: This step is potentially irreversible. Please confirm execution.",
                "Security check: Explicit user authorization is required for this action, {nick}.",
                "Critical action: Confirming this will permanently update system resources.",
                "Warning: Please review the parameters carefully before confirming, {nick}.",
            ],
            1: [
                "Attention {nick}: This action makes changes to your computer. Please confirm.",
                "Caution {nick}: This operation affects sensitive processes or files. Proceed?",
                "Confirmation needed, {nick}: This step cannot be easily undone. Please verify.",
                "Please check, {nick}: Do you want to authorize this system modification?",
                "Hold on {nick}: This is a critical step. Please approve to continue.",
                "Safety checkpoint: Review the step details and confirm your intent, {nick}.",
            ],
            2: [
                "Warning {nick}: This action will permanently modify system state. Confirm?",
                "Critical review needed: This is a high-impact operation. Do you authorize, {nick}?",
                "Caution {nick}: Irreversible step detected. Please confirm before execution.",
                "Safety lock active: Explicit approval is mandatory for this operation, {nick}.",
                "Important notice: Changes made in this step cannot be rolled back. Approve, {nick}?",
                "Security warning: Inspect the target parameters and confirm execution, {nick}.",
            ],
            3: [
                "Critical security alert: High-impact action with permanent consequences, {nick}. Approval mandatory.",
                "Explicit confirmation required: This action will destroy or overwrite data if approved.",
                "Safety halt: System cannot proceed with this destructive action without explicit consent, {nick}.",
                "Warning {nick}: Irreversible action. Double check before granting authorization.",
                "Confirmation mandatory: Review the affected resources and state your decision, {nick}.",
                "Security gate: This action bypasses standard safeguards. Explicit confirmation required, {nick}.",
            ],
        },
        "empathetic": {
            0: [
                "I understand this can be difficult, {nick}. I will assist in resolving it.",
                "Please do not worry, {nick}. We will work through this step by step.",
                "Acknowledged. I am here to assist and ensure this is handled smoothly.",
                "I recognize the inconvenience, {nick}. Let us address the situation systematically.",
                "Standing by to support you through this, {nick}. Let me know how to proceed.",
                "Understood, {nick}. Tell me how you would like to tackle this.",
            ],
            1: [
                "Take it easy, {nick}! I'm right here with you on this.",
                "I know it's frustrating, {nick}. Let's sort it out together.",
                "Don't worry {nick}, we'll work through this without any hassle.",
                "Take a breath, {nick}. I'm here to help you get this organized.",
                "It's going to be okay, {nick}. Let's take it one step at a time.",
                "I hear you, {nick}. Let me know what step you'd like to take next.",
            ],
            2: [
                "Deep breath, {nick}! No need to stress over this, we can manage it.",
                "Sounds like a rough stretch, {nick}. Take a moment to reset.",
                "Don't sweat the small stuff, {nick}. We'll figure out a way forward.",
                "Step back and relax for a second, {nick}. We will tackle it calmly.",
                "It happens to the best of us, {nick}. We will sort it out.",
                "No stress allowed here, {nick}. Tell me where to start.",
            ],
            3: [
                "Take a breath, {nick}. Getting upset won't fix it, but calm steps will.",
                "Don't let this ruin your momentum, {nick}. Take a quick pause.",
                "No need to stress out, {nick}. Let's look at the next move calmly.",
                "Deep breaths, {nick}. We will get things back on track.",
                "I know it's annoying, {nick}, but we'll work it out. What's the plan?",
                "Hang in there, {nick}. We'll navigate through this.",
            ],
        },
        "part_of_day": {
            0: [
                "Good morning {nick}. Systems operational.",
                "Good afternoon {nick}. Ready for instructions.",
                "Good evening {nick}. Standing by.",
                "It is currently {hour}:00, {nick}. System ready.",
                "Standing by at {hour}:00, {nick}.",
                "Operational status normal, {nick}.",
            ],
            1: [
                "Good morning {nick}! Ready to start the day's tasks?",
                "Good afternoon {nick}! How is the day progressing?",
                "Good evening {nick}! Wrapping up the day or diving into more?",
                "Working late at {hour}:00, {nick}? What can I help with?",
                "Late hours tonight, {nick}. Let's get these tasks wrapped up.",
                "Bright and early, {nick}! What's on the morning agenda?",
            ],
            2: [
                "Morning {nick}! Grab your coffee and let's get rolling.",
                "Beating the afternoon slump, {nick}? Let's knock out some work.",
                "Evening hours, {nick}. Let's finish the checklist so you can relax.",
                "It's {hour}:00, {nick}! Midnight oil burning bright tonight.",
                "Working past midnight, {nick}? Don't forget to sleep eventually.",
                "Early start today, {nick}! Let's make it productive.",
            ],
            3: [
                "It's {hour}:00, {nick}! Are you nocturnal now or what?",
                "Still up at this hour, {nick}? Sleep is not optional, you know.",
                "Early morning grind at {hour}:00, {nick}? Full dedication.",
                "Afternoon already, {nick}! Let's see what got done today.",
                "Evening shift, {nick}! What's keeping you at the desk?",
                "Late night grind, {nick}! Let's wrap this up before sunrise.",
            ],
        },
        "declined_cancelled": {
            0: [
                "Task cancelled by user instruction, {nick}.",
                "Operation terminated.",
                "Action cancelled. Standing by for next command.",
                "Command dismissed, {nick}.",
                "Task cancelled. No state changes made.",
                "Execution aborted as requested, {nick}.",
            ],
            1: [
                "Cancelled as requested, {nick}.",
                "No problem {nick}, task has been stopped.",
                "Understood, {nick}. Dropped that task cleanly.",
                "Cancelled, {nick}. Ready for your next instruction.",
                "All good {nick}, action has been aborted.",
                "Task dismissed, {nick}. What's next?",
            ],
            2: [
                "Cancelled! Better safe than sorry, {nick}.",
                "Dropped that step, {nick}. Good call to double check.",
                "Task cleared from queue, {nick}. What's the new plan?",
                "Aborted cleanly, {nick}! System state unchanged.",
                "Done, {nick}. Scrapped that action.",
                "Cancelled! Standing by for your next move, {nick}.",
            ],
            3: [
                "Order cancelled, {nick}. Your call entirely.",
                "Dropped! Changed your mind, {nick}?",
                "Action scrapped, {nick}. Moving on to the next idea.",
                "Brakes applied, {nick}! Nothing was touched.",
                "Task dismissed! What's next on your agenda, {nick}?",
                "Aborted, {nick}. Tell me what we're actually doing next.",
            ],
        },
        "asking_clarification": {
            0: [
                "Clarification required before proceeding, {nick}:",
                "Please specify your preferred option:",
                "Additional parameter required, {nick}:",
                "Please select an option to continue:",
                "Clarification needed to proceed with this task, {nick}:",
                "Please confirm the desired parameter:",
            ],
            1: [
                "One quick thing before we proceed, {nick}:",
                "Could you clarify this detail for me, {nick}?",
                "Just need a quick confirmation from you, {nick}:",
                "Which option would you prefer here, {nick}?",
                "Help me narrow this down, {nick}:",
                "Quick check before I continue, {nick}:",
            ],
            2: [
                "Hold on {nick}, there are two ways to do this. Which one?",
                "Quick question before I run this, {nick}:",
                "Give me a hint here, {nick}: which option do you want?",
                "Need your input on this step, {nick}:",
                "Which target should I pick here, {nick}?",
                "Help me choose the right path, {nick}:",
            ],
            3: [
                "Clarify this for me first, {nick}:",
                "I need a clear pick from you here, {nick}:",
                "Instructions are a bit ambiguous, {nick}. Which one?",
                "Pick an option so we can keep moving, {nick}:",
                "Which way are we going with this, {nick}?",
                "Need a quick decision on this parameter, {nick}:",
            ],
        },
        "blocked_sensitive_window": {
            # STRICT INVARIANT: SERIOUS, 0 jokes across ALL roast levels
            0: [
                "Screen observation paused: Foreground window is categorized as sensitive.",
                "Security lock: Sensitive window detected. Frame transmission withheld.",
                "Privacy protection: Capturing this application window is restricted.",
                "Security alert: Sensitive application detected in foreground. Vision input blocked.",
                "Privacy shield active: Screen capture restricted for this window.",
                "Observation blocked: Foreground process is not on security allowlist.",
            ],
            1: [
                "Screen observation paused, {nick}: Sensitive window detected in foreground.",
                "Privacy Shield active, {nick}: Sensitive window detected, frame held locally.",
                "Security lock: Capturing this window is restricted by privacy policy, {nick}.",
                "Privacy alert, {nick}: Sensitive window active. Observation paused for safety.",
                "Security stop: Frame capture blocked for this sensitive application, {nick}.",
                "Protection active, {nick}: Privacy shield guarded this window from cloud vision.",
            ],
            2: [
                "Screen observation paused, {nick}: Sensitive window detected in foreground.",
                "Privacy Shield active, {nick}: Sensitive window detected, frame held locally.",
                "Security lock: Capturing this window is restricted by privacy policy, {nick}.",
                "Privacy alert, {nick}: Sensitive window active. Observation paused for safety.",
                "Security stop: Frame capture blocked for this sensitive application, {nick}.",
                "Protection active, {nick}: Privacy shield guarded this window from cloud vision.",
            ],
            3: [
                "Screen observation paused, {nick}: Sensitive window detected in foreground.",
                "Privacy Shield active, {nick}: Sensitive window detected, frame held locally.",
                "Security lock: Capturing this window is restricted by privacy policy, {nick}.",
                "Privacy alert, {nick}: Sensitive window active. Observation paused for safety.",
                "Security stop: Frame capture blocked for this sensitive application, {nick}.",
                "Protection active, {nick}: Privacy shield guarded this window from cloud vision.",
            ],
        },
        "masking_note": {
            # STRICT INVARIANT: SERIOUS, informative
            0: [
                "Note: Sensitive data (cards/passwords/tokens) was masked prior to storage.",
                "Security note: Query spans matching confidential patterns were redacted at ingress.",
                "Privacy note: Confidential information was replaced with secure placeholder tags.",
                "Data protection: Ingress sanitization masked secret credentials.",
                "Security confirmation: Secrets redacted before history persistence.",
                "Privacy note: Identified sensitive tokens were sanitized at ingress.",
            ],
            1: [
                "Notice {nick}: Sensitive data was securely masked before storage.",
                "Security notice {nick}: Card/OTP/token details were redacted at ingress.",
                "Privacy note {nick}: Confidential tokens were replaced with [REDACTED] tags.",
                "Safe storage: Secrets were sanitized before entering system logs, {nick}.",
                "Privacy notice {nick}: Confidential spans were filtered out safely.",
                "Security note: Sensitive credentials sanitized at ingress, {nick}.",
            ],
            2: [
                "Notice {nick}: Sensitive data was securely masked before storage.",
                "Security notice {nick}: Card/OTP/token details were redacted at ingress.",
                "Privacy note {nick}: Confidential tokens were replaced with [REDACTED] tags.",
                "Safe storage: Secrets were sanitized before entering system logs, {nick}.",
                "Privacy notice {nick}: Confidential spans were filtered out safely.",
                "Security note: Sensitive credentials sanitized at ingress, {nick}.",
            ],
            3: [
                "Notice {nick}: Sensitive data was securely masked before storage.",
                "Security notice {nick}: Card/OTP/token details were redacted at ingress.",
                "Privacy note {nick}: Confidential tokens were replaced with [REDACTED] tags.",
                "Safe storage: Secrets were sanitized before entering system logs, {nick}.",
                "Privacy notice {nick}: Confidential spans were filtered out safely.",
                "Security note: Sensitive credentials sanitized at ingress, {nick}.",
            ],
        },
        "idle": {
            0: [
                "System idle, {nick}.",
                "Standing by for instructions.",
                "Services ready, awaiting commands.",
                "System active and waiting for tasks, {nick}.",
                "Awaiting your next request.",
                "All systems ready.",
            ],
            1: [
                "Ready when you are, {nick}.",
                "Standing by, {nick}. Let me know what you need.",
                "Awaiting instructions, {nick}.",
                "Screen monitoring ready, {nick}.",
                "Standing by, {nick}. Take your time.",
                "Ready for the next task, {nick}!",
            ],
            2: [
                "Standing by, {nick}. Ready for the next challenge.",
                "All quiet here, {nick}. Give me something to work on.",
                "Ready and waiting, {nick}.",
                "Standing by, {nick}. Let's get things moving.",
                "Ready whenever you're set, {nick}.",
                "Awaiting your signal, {nick}!",
            ],
            3: [
                "Standing by, {nick}. What's next on the board?",
                "Idle and waiting, {nick}. Hit me with a task.",
                "Ready for action, {nick}.",
                "Standing by, {nick}. Let's get to work.",
                "Awaiting your orders, {nick}.",
                "Ready when you are, {nick}!",
            ],
        },
    },
    "hindi": {
        # Hindi is fully supported at Roast 0 in clean, natural spoken Hindi.
        # Roast >= 1 falls back to Hinglish as specified in SUPPORTED_ROAST_LEVELS.
        "casual": {
            0: [
                "नमस्ते {nick}, बताइए आज क्या काम करना है?",
                "प्रणाली तैयार है {nick}। आप अपना निर्देश दे सकते हैं।",
                "अगले आदेश की प्रतीक्षा में हूँ {nick}।",
                "डेस्कटॉप नियंत्रण सक्रिय है {nick}। क्या सहायता करूँ?",
                "प्रणाम {nick}, निर्देश देने के लिए तैयार हूँ।",
                "बताइए {nick}, आज कौन सा कार्य संभालना है?",
                "सिस्टम पूरी तरह सक्रिय है {nick}।",
                "नमस्ते {nick}, आज की योजना क्या है?",
                "आपके आदेश की प्रतीक्षा है {nick}।",
                "सभी सेवाएँ सुचारू रूप से चल रही हैं {nick}।",
                "बताइए {nick}, कहाँ से शुरू करें?",
                "तैयार हूँ {nick}, अगला काम बताइए।",
            ],
        },
        "running": {
            0: [
                "कार्य निष्पादन जारी है {nick}, कृपया प्रतीक्षा करें।",
                "निर्देशों पर प्रक्रिया चल रही है {nick}।",
                "कदम क्रमानुसार पूरे किए जा रहे हैं।",
                "सिस्टम आपके आदेश का पालन कर रहा है {nick}।",
                "प्रक्रिया पृष्ठभूमि में चल रही है।",
                "कार्य प्रगति पर है {nick}।",
                "कदम निष्पादित हो रहे हैं, थोड़ा समय लगेगा।",
                "निर्देशों पर कार्य जारी है {nick}।",
                "प्रक्रिया चल रही है, परिणाम शीघ्र आएगा।",
                "कदम आगे बढ़ रहे हैं {nick}।",
                "कार्य निष्पादित किया जा रहा है।",
                "सिस्टम प्रक्रिया पूरी कर रहा है {nick}।",
            ],
        },
        "success": {
            0: [
                "कार्य सफलतापूर्वक पूरा हो गया है {nick}।",
                "प्रक्रिया बिना किसी रुकावट के पूरी हुई।",
                "सभी चरण सफलतापूर्वक संपन्न हुए {nick}।",
                "निर्देशों का निष्पादन समाप्त हुआ।",
                "कार्य पूर्ण हुआ {nick}। सिस्टम अगले आदेश के लिए तैयार है।",
                "सफलतापूर्वक संपन्न {nick}। परिणाम सत्यापित है।",
                "कार्य समाप्त हुआ {nick}।",
                "सभी कदम पूरे हो चुके हैं।",
                "सफलतापूर्वक संपन्न हुआ {nick}।",
                "निर्देश पूरा कर दिया गया है।",
                "प्रक्रिया समाप्त हुई {nick}।",
                "कार्य सुचारू रूप से पूरा हुआ {nick}।",
            ],
        },
        "failure": {
            0: [
                "कार्य निष्पादन के दौरान समस्या आई है {nick}।",
                "यह कदम पूरा नहीं हो सका।",
                "प्रक्रिया में रुकावट आई है {nick}।",
                "सिस्टम निर्देश पूरा करने में असमर्थ रहा।",
                "निष्पादन में बाधा उत्पन्न हुई है {nick}।",
                "चरण पूरा नहीं हो पाया।",
                "एप्लिकेशन ने समय पर उत्तर नहीं दिया {nick}।",
                "कार्य रुक गया है।",
                "प्रक्रिया पूरी नहीं हो सकी {nick}।",
                "कदम निष्पादित करते समय बाधा आई।",
                "कार्य में त्रुटि दर्ज की गई है {nick}।",
                "निर्देश निष्पादन अधूरा रहा।",
            ],
        },
        "serious_confirm": {
            0: [
                "ध्यान दें: यह एक संवेदनशील कार्य है। क्या आप इसे चलाना चाहते हैं {nick}?",
                "पुष्टि आवश्यक है: यह कदम सिस्टम फ़ाइलों या प्रक्रियाओं में बदलाव करेगा।",
                "कृपया ध्यान दें: इस क्रिया के परिणाम अपरिवर्तनीय हो सकते हैं {nick}।",
                "चेतावनी: कार्रवाई से पहले आपकी स्वीकृति आवश्यक है {nick}।",
                "महत्वपूर्ण चरण: इसे पुष्ट करने के बाद वापस नहीं लौटा जा सकता।",
                "सुरक्षा सूचना: कृपया विवरण जांचकर पुष्टि करें {nick}।",
            ],
        },
        "empathetic": {
            0: [
                "मैं समझ सकता हूँ {nick}। मैं पूरी सहायता करूँगा।",
                "कृपया चिंता न करें {nick}। हम इसे आराम से सुलझा लेंगे।",
                "चिंता की बात नहीं {nick}, जब आप कहें हम आगे बढ़ेंगे।",
                "आपकी परेशानी समझ में आती है {nick}। मैं ध्यानपूर्वक काम करूँगा।",
                "धैर्य रखें {nick}, हम मिलकर इसका समाधान निकालेंगे।",
                "मैं आपकी सहायता के लिए उपस्थित हूँ {nick}।",
            ],
        },
        "part_of_day": {
            0: [
                "नमस्ते {nick}, शुभ प्रभात।",
                "शुभ दोपहर {nick}, सिस्टम तैयार है।",
                "शुभ संध्या {nick}, बताइए क्या कार्य है।",
                "रात के {hour} बज रहे हैं {nick}, सिस्टम सक्रिय है।",
                "इस समय क्या निर्देश है {nick}?",
                "प्रणाली सक्रिय है {nick}।",
            ],
        },
        "declined_cancelled": {
            0: [
                "कार्य रद्द कर दिया गया है {nick}।",
                "कार्रवाई रोक दी गई है।",
                "आदेश रद्द हुआ, सिस्टम तैयार है {nick}।",
                "कमांड निरस्त कर दिया गया है।",
                "कार्य रद्द। कोई बदलाव नहीं किया गया {nick}।",
                "प्रक्रिया रोक दी गई है {nick}।",
            ],
        },
        "asking_clarification": {
            0: [
                "आगे बढ़ने से पहले एक बात स्पष्ट करनी है {nick}:",
                "कृपया अपना पसंदीदा विकल्प चुनें:",
                "निर्देश स्पष्ट करें {nick}:",
                "आगे की कार्रवाई के लिए आपका इनपुट आवश्यक है:",
                "कृपया पुष्टि करें कि कौन सा विकल्प चुनना है {nick}:",
                "एक स्पष्टीकरण आवश्यक है {nick}:",
            ],
        },
        "blocked_sensitive_window": {
            0: [
                "स्क्रीन अवलोकन रोका गया: सक्रिय विंडो संवेदनशील श्रेणी में है।",
                "सुरक्षा ताला: संवेदनशील विंडो मिली, स्क्रीन फ्रेम नहीं भेजा गया।",
                "गोपनीयता सुरक्षा: इस एप्लिकेशन का स्क्रीनशॉट लेना प्रतिबंधित है।",
                "सुरक्षा सूचना: संवेदनशील एप्लिकेशन सामने है, अवलोकन सुरक्षित रूप से रुका है।",
                "गोपनीयता ढाल सक्रिय: इस विंडो का डेटा कैप्चर रोका गया है।",
                "अवलोकन अवरुद्ध: सक्रिय प्रक्रिया सुरक्षा अनुमति सूची में नहीं है।",
            ],
        },
        "masking_note": {
            0: [
                "सूचना: इनपुट में से संवेदनशील जानकारी (कार्ड/पासवर्ड/टोकन) सुरक्षित रूप से मास्क कर दी गई है।",
                "सुरक्षा सूचना: गोपनीय विवरणों को सहेजने से पहले हटा दिया गया है।",
                "गोपनीयता सूचना: संवेदनशील शब्दों को [REDACTED] से बदल दिया गया है।",
                "सुरक्षित भंडारण: गोपनीय जानकारी को सुरक्षित रूप से फ़िल्टर किया गया है।",
                "डेटा सुरक्षा: पहचान किए गए टोकन मास्क किए जा चुके हैं।",
                "सुरक्षा पुष्टि: गोपनीय जानकारी सुरक्षित कर दी गई है।",
            ],
        },
        "idle": {
            0: [
                "सिस्टम तैयार है {nick}।",
                "निर्देश की प्रतीक्षा में।",
                "सेवाएँ सक्रिय हैं, आदेश दें।",
                "कार्य के लिए उपस्थित हूँ {nick}।",
                "अगले निर्देश की प्रतीक्षा है।",
                "प्रणाली पूरी तरह सक्रिय है।",
            ],
        },
    },
}


def repeated_task_callback(
    task_name: str,
    count: int,
    language: str = "hinglish",
    nickname: str = "Boss",
) -> str:
    """
    Interface stub for repeated task callback.
    Called when a task has been repeated multiple times in the current session.
    """
    if count <= 1:
        return ""
    if language == "hindi":
        return f"यह '{task_name}' आज {count}वीं बार निष्पादित हो रहा है {nickname}।"
    elif language == "english":
        return f"Running '{task_name}' for the {count}th time today, {nickname}."
    else:
        return f"Yeh '{task_name}' aaj {count}th time chala rahe ho {nickname}."


def get_template_line(
    category: str,
    language: str = "hinglish",
    roast_level: int = 1,
    nickname: str = "Boss",
    hour: int | None = None,
    seed: int | None = None,
    banter_while_working: bool = True,
    session_id: str | None = None,
    force_tease: bool = False,
) -> str:
    """
    Retrieves a template line satisfying all invariants:
    1. If category == 'running' and not banter_while_working -> returns empty string immediately.
    2. Hindi falls back to Hinglish for roast >= 1.
    3. Replaces {nick}, {hour}, {part_of_day}.
    4. Never repeats any of the last 3 lines chosen in the category.
    5. Cooldown for part_of_day teasing (once per session / 2 hours).
    6. HINGLISH_PRONOUN switch applies to roast 1-3.
    """
    if category == "running" and not banter_while_working:
        return ""

    lang = language.lower() if language else "hinglish"
    if lang not in LINE_BANKS:
        lang = "hinglish"

    # Hindi fallback for roast >= 1
    if lang == "hindi" and roast_level > 0:
        lang = "hinglish"

    # Cooldown for part_of_day teasing
    actual_category = category
    if category == "part_of_day" and not force_tease:
        s_key = session_id or "default"
        now_ts = time.time()
        last_ts = _LAST_PART_OF_DAY_TIMESTAMP.get(s_key, 0.0)
        if now_ts - last_ts < PART_OF_DAY_COOLDOWN_SECONDS:
            # Fall back to casual during cooldown
            actual_category = "casual"
        else:
            _LAST_PART_OF_DAY_TIMESTAMP[s_key] = now_ts

    cat_banks = LINE_BANKS[lang].get(actual_category, {})
    lines = cat_banks.get(roast_level, [])
    if not lines and roast_level != 0:
        lines = cat_banks.get(0, [])
    if not lines:
        return ""

    # When actual_category is 'part_of_day', filter lines to match current clock time
    now_hour = hour if hour is not None else datetime.now(UTC).hour
    part = get_part_of_day(now_hour)
    if actual_category == "part_of_day":
        if part == "late_night":
            matched = [l for l in lines if any(k in l.lower() for k in ["raat", "night", "midnight", "hour", "sleep", "jage", "insomnia", "der raat", "soye"])]
        elif part == "morning":
            matched = [l for l in lines if any(k in l.lower() for k in ["morning", "subah", "prabhat", "coffee", "shuruat", "din ki shuruat"])]
        elif part == "afternoon":
            matched = [l for l in lines if any(k in l.lower() for k in ["afternoon", "lunch", "dophar", "aalas"])]
        else:
            matched = [l for l in lines if any(k in l.lower() for k in ["evening", "sham", "wrap-up", "din kaisa raha", "dhal"])]
        if matched:
            lines = matched

    # Recency ring buffer: filter out the last 3 chosen indices
    recency_key = (lang, category, roast_level)
    if recency_key not in _RECENCY_BUFFER:
        _RECENCY_BUFFER[recency_key] = deque(maxlen=3)

    recent = _RECENCY_BUFFER[recency_key]
    available_indices = [i for i in range(len(lines)) if i not in recent]
    if not available_indices:
        available_indices = list(range(len(lines)))

    if seed is not None:
        idx = available_indices[seed % len(available_indices)]
    else:
        import random
        idx = random.choice(available_indices)

    _RECENCY_BUFFER[recency_key].append(idx)

    chosen_line = lines[idx]

    # Apply HINGLISH_PRONOUN switch for Hinglish roast 1-3
    if lang == "hinglish" and roast_level >= 1:
        chosen_line = apply_hinglish_pronoun(chosen_line, HINGLISH_PRONOUN)

    # Dynamic token replacement
    now_hour = hour if hour is not None else datetime.now(UTC).hour
    part = get_part_of_day(now_hour)

    return chosen_line.format(
        nick=nickname,
        hour=now_hour,
        part_of_day=part,
    )
