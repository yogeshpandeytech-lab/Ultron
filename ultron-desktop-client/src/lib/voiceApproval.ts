/**
 * Read a spoken or typed answer to an open "Approve this step?" prompt.
 * Same rules as BotBackend/app/nexus/application/voice_approval.py: only a whole
 * utterance that is clearly an answer counts.
 */

const NAME = "(?:(?:hey )?(?:ultron|अल्ट्रॉन) )?";
const YES_PREFIX = "(?:(?:haan|han|ha|yes|ok|okay|theek hai|thik hai|हाँ|हां|ठीक है) )?";
const APPROVE = "(?:approve|approved|confirm|confirmed|manzoor|अप्रूव|अप्रूवड|कन्फर्म|कंफर्म|मंजूर|मंज़ूर)";
const DO = "(?: (?:it|this|kar do|kardo|kar de|karo|kijiye|kar dijiye|hai|कर दो|करो|कर दे|कीजिए|है))?";
const TAIL = "(?: (?:please|ultron|प्लीज))?";

const APPROVE_RE = new RegExp(`^${NAME}${YES_PREFIX}${APPROVE}${DO}${TAIL}$`);
const DENY_RE = new RegExp(
  `^${NAME}(?:(?:no|nahi|nahin|नहीं) )?` +
    "(?:no|nahi|nahin|नहीं|cancel|cancel kar do|cancel karo|reject|reject kar do|deny|mat karo|mat bhejo|" +
    "rehne do|do not approve|dont approve|approve mat karo|कैंसल|कैंसल कर दो|रिजेक्ट|मत करो|रहने दो)" +
    `${TAIL}$`,
);

/** true = approve, false = decline, null = not an answer to the prompt. */
export function parseDecision(text: string): boolean | null {
  const cleaned = text
    .toLowerCase()
    .replace(/don't/g, "dont")
    .replace(/[.,!?।'’-]+/g, " ")
    .split(/\s+/)
    .filter(Boolean)
    .join(" ");
  if (DENY_RE.test(cleaned)) return false;
  if (APPROVE_RE.test(cleaned)) return true;
  return null;
}
