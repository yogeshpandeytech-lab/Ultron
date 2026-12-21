import assert from "node:assert/strict";
import { buildYouTubeTabScript, describeTabResult, parseTabResult, youTubeTarget } from "../src/desktop/youtubeTab.ts";

const search = "https://www.youtube.com/results?search_query=chamma+chamma";
assert.deepEqual(youTubeTarget(search), { url: search, home: false, isSearch: true });
assert.equal(youTubeTarget("https://youtube.com").home, true);
assert.equal(youTubeTarget("https://www.youtube.com/watch?v=abc").isSearch, false);
assert.equal(youTubeTarget("https://notyoutube.com/results?search_query=a"), null);
assert.equal(youTubeTarget("https://example.com/?u=youtube.com"), null);
assert.equal(youTubeTarget("not a url"), null);

const script = buildYouTubeTabScript("$u", { home: false, play: true });
// The desktop app refuses any shell command holding one of these (os_exec.rs FORBIDDEN_SHELL_PATTERNS).
for (const banned of ["remove-item", "rmdir", "del ", "erase ", "format ", "shutdown", "invoke-expression", "iex ", "net user"]) {
  assert.ok(!script.toLowerCase().includes(banned), `script contains "${banned}"`);
}
assert.ok(script.indexOf("focusIsOn $win $bar") < script.indexOf("SendWait('{ENTER}')"), "Enter only after the focus check");

assert.equal(parseTabResult("PLAYING\r\n"), "PLAYING");
assert.equal(parseTabResult(null), "NONE");
assert.equal(parseTabResult("some error text"), "NONE");
assert.ok(!describeTabResult("NOPLAY", search).startsWith("Started"));

console.log("youtubeTab tests passed");
