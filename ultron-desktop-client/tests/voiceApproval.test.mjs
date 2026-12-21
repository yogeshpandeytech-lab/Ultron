import assert from "node:assert/strict";
import { parseDecision } from "../src/lib/voiceApproval.ts";

for (const t of ["Approve.", "haan approve kar do", "ok confirm", "Ultron approve it", "हाँ अप्रूव कर दो"]) assert.equal(parseDecision(t), true, t);
for (const t of ["cancel", "Nahi.", "approve mat karo", "don't approve", "रहने दो"]) assert.equal(parseDecision(t), false, t);
for (const t of ["haan", "ok", "", "approve the leave request in teams", "open notepad"]) assert.equal(parseDecision(t), null, t);

console.log("voiceApproval tests passed");
