import assert from "node:assert";
import fs from "node:fs";
import path from "node:path";
import {
  defaultGreetingBody,
  defaultGreetingChannel,
  defaultGreetingSubject,
  fromUpcomingDate,
} from "../src/lib/greetingHelpers.ts";

console.log("Running greeting & clarification UI tests in tests/greetingAndClarificationUi.test.mjs...");

// 1. Greeting helpers produce accurate email subjects/bodies and pick email first when available
{
  const targetEmail = fromUpcomingDate({
    contact_id: 10,
    contact_name: "Rajendra",
    relationship: "Friend",
    primary_email: "raxioncomedian@gmail.com",
    phone: "9760306051",
    has_email: true,
    has_phone: true,
    date_type: "birthday",
    date_value: "2007-12-18",
    event_date: "2026-12-18",
    days_until: 1,
  });

  assert.strictEqual(defaultGreetingChannel(targetEmail), "email");
  assert.strictEqual(defaultGreetingSubject(targetEmail.contact_name, targetEmail.date_type), "Happy Birthday, Rajendra!");
  assert.ok(defaultGreetingBody(targetEmail.contact_name, targetEmail.date_type).includes("Happy birthday Rajendra!"));

  const targetPhoneOnly = fromUpcomingDate({
    contact_id: 11,
    contact_name: "Maa",
    date_type: "anniversary",
    date_value: "1995-12-18",
    event_date: "2026-12-18",
    phone: "+91-98114-99001",
    days_until: 1,
  });
  assert.strictEqual(defaultGreetingChannel(targetPhoneOnly), "whatsapp");
  assert.strictEqual(defaultGreetingSubject(targetPhoneOnly.contact_name, "anniversary"), "Happy Anniversary, Maa!");
}

// 2. Regression check: Home.tsx must no longer fire fake "Sent greeting" toast via runTask(rawGreeting)
{
  const homeSrc = fs.readFileSync(path.resolve("src/pages/Home.tsx"), "utf8");
  assert.ok(homeSrc.includes("GreetingModal"), "Home.tsx must mount GreetingModal");
  assert.ok(!homeSrc.includes("n.runTask(greeting)"), "Home.tsx must not send un-actionable raw greeting text");
  assert.ok(!homeSrc.includes("toast.push(\"info\", `Sent greeting"), "Home.tsx must never claim sent before delivery");
}

// 3. Layout mounts global TaskPromptModal so clarification/confirmation prompts appear outside /console
{
  const layoutSrc = fs.readFileSync(path.resolve("src/components/Layout.tsx"), "utf8");
  assert.ok(layoutSrc.includes("<TaskPromptModal />"), "Layout.tsx must mount global TaskPromptModal");
}

console.log("All greeting & clarification UI checks passed!");
