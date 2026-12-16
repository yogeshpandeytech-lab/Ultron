import asyncio, json, os, requests
from playwright.async_api import async_playwright

R=[]
def ck(name, ok, extra=""): R.append(bool(ok)); print(("PASS" if ok else "FAIL"), name, extra)

FORBIDDEN = ["remove-item","rmdir","del ","erase ","format ","stop-computer","restart-computer","shutdown","set-executionpolicy","net user","diskpart","reg delete","invoke-expression","iex "]

FAKE_TAURI = """
window.__cmds = [];
window.__shell = [];
window.__fg_override = null;
const TINY = "/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////wgALCAABAAEBAREA/8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABPxA=";
const UIA = JSON.stringify({sw:1536,sh:864,fg:"Untitled - Notepad",proc:"notepad",ms:420,els:[
  {n:"Save",t:"Button",x:1200,y:720,w:80,h:40,e:true,a:"btnSave"},
  {n:"Text editor",t:"Edit",x:10,y:60,w:1500,h:700,e:true,a:""},
  {n:"Tiny",t:"Button",x:5,y:5,w:2,h:2,e:true,a:""}]});
window.__TAURI_INTERNALS__ = {
  metadata: { currentWindow: { label: "main" }, currentWebview: { windowLabel: "main", label: "main" } },
  transformCallback: (cb) => 1,
  invoke: async (cmd, args) => {
    if (cmd === "computer_observe") return { primaryBase64: TINY, primaryPhysicalWidth: 1920, primaryPhysicalHeight: 1080, primaryScaleFactor: 1.25, primaryLlmWidth: 1280, primaryLlmHeight: 720 };
    if (cmd === "safe_shell_exec") {
      window.__shell.push(args.command);
      if (args.command.includes("UIAutomationClient") || args.command.includes("FocusedElement")) {
        if (window.__fg_override) {
          return "WARNING noise\\n" + JSON.stringify(window.__fg_override);
        }
        return "WARNING noise\\n" + UIA;
      }
      return "OK";
    }
    if (cmd === "execute_desktop_action") { window.__cmds.push({ action: args.action, parameters: args.parameters }); return { status: "success", action: args.action }; }
    if (cmd === "system_info") return { os: "Windows" };
    if (cmd === "release_inputs" || cmd === "trigger_emergency_stop") return "OK";
    return null;
  },
};
"""

async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(channel="chrome", args=["--use-fake-device-for-media-stream","--use-fake-ui-for-media-stream","--autoplay-policy=no-user-gesture-required"])
        ctx = await b.new_context(permissions=["microphone"], viewport={"width":1280,"height":820})
        await ctx.add_init_script(FAKE_TAURI)
        pg = await ctx.new_page()
        errs=[]; pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto("http://127.0.0.1:1420/login")
        await pg.fill("input[type=email]","admin@x.com"); await pg.fill("input[type=password]","Passw0rd!"); await pg.click("button.primary")
        await pg.wait_for_url("http://127.0.0.1:1420/"); ck("login lands on Home", True)
        await pg.wait_for_selector("text=Core online", timeout=1) if False else None
        await pg.wait_for_selector(".stat .pill-ok", timeout=8000); ck("dashboard status cards ok", True)

        # --- UI-tree diagnostics on Home ---
        await pg.click("button:has-text('Run check')")
        await pg.wait_for_selector("text=2 elements", timeout=8000)
        ck("UI scan parsed: 2 valid elements (tiny one dropped)", True)
        ck("overlay boxes drawn", await pg.locator(".live-frame .box").count()==2)
        ck("foreground window shown", "Untitled - Notepad" in await pg.inner_text(".page"))
        left = await pg.locator(".live-frame .box").first.evaluate("e=>e.style.left")
        ck("DPI rescale: Save x 1200*1.25=1500 of 1920", abs(float(left.strip('%'))-1500/1920*100)<0.2, left)

        # --- GUI task: frame carries ui_elements, click executes, result carries tree ---
        await pg.click("nav >> text=Voice & Tasks"); await pg.wait_for_selector("text=Core online", timeout=8000)
        await pg.fill("input[placeholder^='e.g.']","gui test"); await pg.click("button:has-text('Run')")
        await pg.wait_for_selector(".task-banter", timeout=8000)
        ck("progress banter rendered on Voice & Tasks", "Kaam chal raha hai" in await pg.inner_text(".task-banter"))
        await pg.wait_for_selector("text=GUI done", timeout=15000)
        d = requests.get("http://127.0.0.1:8000/debug").json()
        fr = d["frame"]
        ck("screen frame sent UI elements", len(fr["ui_elements"])==2 and fr["foreground"]=="Untitled - Notepad", str(len(fr["ui_elements"])))
        ck("screen frame carries process_name and blocked status", fr.get("process_name")=="notepad" and fr.get("blocked") in (None, False), str(fr.get("process_name")))
        save = [e for e in fr["ui_elements"] if e["name"]=="Save"][0]
        ck("element rect is physical pixels", (save["x"],save["y"],save["w"],save["h"])==(1500,900,100,50), str((save["x"],save["y"],save["w"],save["h"])))
        ck("frame has physical size + image", fr["physical_width"]==1920 and fr["physical_height"]==1080)
        ck("click executed through execute_desktop_action", await pg.evaluate("window.__cmds.some(c=>c.action==='input.mouse_click' && c.parameters.x===1550)"))
        ck("command result carried screenshot + UI tree", d["result"]["success"] and d["result"]["n_elements"]==2, str(d["result"]))
        ck("live view shows marker + grounding badge", await pg.locator(".live .target").count()==1 and 'Exact UI element' in await pg.inner_text('.live'))
        ck("task summary + plan step shown", "GUI done" in await pg.inner_text(".task") and "Click Save" in await pg.inner_text(".task"))
        await pg.click("button:has-text('Clear')", timeout=3000) if await pg.locator(".task button:has-text('Clear')").count() else None

        # --- H4: sensitive window (Chase Online) blocks frame, system.screenshot, and chat attachment ---
        await pg.evaluate("window.__fg_override = { sw: 1920, sh: 1080, fg: 'Chase Online - Accounts', proc: 'chrome', ms: 80, els: [{n:'Account Summary',t:'Text',x:100,y:100,w:200,h:50,e:true,a:''}] }")
        await pg.fill("input[placeholder^='e.g.']", "blocked gui test"); await pg.click("button:has-text('Run')")
        await pg.wait_for_selector("text=Blocked test complete", timeout=12000)
        d_blocked = requests.get("http://127.0.0.1:8000/debug").json()
        b_fr = d_blocked.get("blocked_frame_raw", {})
        ck("screen frame is blocked for sensitive Chase window", b_fr.get("blocked") == "sensitive_window" and b_fr.get("image_base64") == "" and len(b_fr.get("ui_elements", [])) == 0)
        b_res = d_blocked.get("blocked_command_result", {})
        ck("system.screenshot result is blocked for sensitive window", b_res.get("screenshot", {}).get("blocked") == "sensitive_window" and b_res.get("screenshot", {}).get("image_base64") == "")
        await pg.click("button:has-text('Clear')", timeout=3000) if await pg.locator(".task button:has-text('Clear')").count() else None

        # --- confirmation: approve ---
        await pg.fill("input[placeholder^='e.g.']","close notepad"); await pg.click("button:has-text('Run')")
        await pg.wait_for_selector("text=Approve this step?", timeout=8000); ck("confirmation card shown", True)
        await pg.click("button:has-text('Approve')")
        await pg.wait_for_selector("text=Closed notepad", timeout=10000)
        d = requests.get("http://127.0.0.1:8000/debug").json()
        ck("approval sent plan/segment ids", d["confirm"]["type"]=="nexus.task.confirm" and d["confirm"]["approved"] is True and d["confirm"]["segment_id"]=="s1")
        ck("app.close ran Stop-Process for notepad", await pg.evaluate("window.__shell.some(c=>c.startsWith(\"Stop-Process -Name 'notepad'\"))"))
        await pg.click(".task button:has-text('Clear')")

        # --- confirmation: decline ---
        await pg.fill("input[placeholder^='e.g.']","close notepad"); await pg.click("button:has-text('Run')")
        await pg.wait_for_selector("text=Approve this step?"); await pg.click("button:has-text('Decline')")
        await pg.wait_for_selector("text=you declined", timeout=8000)
        ck("decline cancels the task", requests.get("http://127.0.0.1:8000/debug").json()["confirm"]["approved"] is False)
        await pg.click(".task button:has-text('Clear')")

        # --- clarification form ---
        await pg.fill("input[placeholder^='e.g.']","clarify me"); await pg.click("button:has-text('Run')")
        await pg.wait_for_selector("text=Who is the recipient?", timeout=8000)
        await pg.fill(".callout input", "Sam"); await pg.click("button:has-text('Continue')")
        await pg.wait_for_selector("text=Sent to Sam", timeout=8000)
        ck("clarification answers sent by parameter name", requests.get("http://127.0.0.1:8000/debug").json()["clar"]["answers"]=={"recipient":"Sam"})

        await pg.click(".task button:has-text('Clear')") if await pg.locator(".task button:has-text('Clear')").count() else None



        # --- Emergency Stop: STOP button aborts running task in mock ---
        await pg.fill("input[placeholder^='e.g.']", "abort test"); await pg.click("button:has-text('Run')")
        await pg.wait_for_selector("text=Long running step", timeout=8000)
        ck("emergency stop button visible in header", await pg.locator(".btn-emergency-stop").count() == 1)
        await pg.click(".btn-emergency-stop")
        await pg.wait_for_selector("text=Stopped", timeout=8000)
        d_abort = requests.get("http://127.0.0.1:8000/debug").json()
        ck("emergency stop sends nexus.task.abort to backend", d_abort.get("aborted") is True)
        page_content = await pg.inner_text(".shell")
        ck("UI displays Stopped after emergency abort", "Stopped" in page_content)
        await pg.click("button:has-text('Clear')", timeout=3000) if await pg.locator(".task button:has-text('Clear')").count() else None

        # --- nexus.error carries message field and renders in workspace ---

        await pg.fill("input[placeholder^='e.g.']","error test"); await pg.click("button:has-text('Run')")

        await pg.wait_for_selector("text=Server rejection test message", timeout=8000)

        ck("nexus.error message rendered in status", True)

        await pg.click("button:has-text('Clear')", timeout=3000) if await pg.locator(".task button:has-text('Clear')").count() else None

        # --- voice interaction and masking_note ---
        mic = pg.locator("button.mic")
        await mic.scroll_into_view_if_needed()
        box = await mic.bounding_box()
        if box:
            await pg.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            await pg.mouse.down()
            await asyncio.sleep(0.6)
            await pg.mouse.up()
            await pg.wait_for_selector(".turns .masking-note", timeout=8000)
            ck("voice turn displays masking_note", "masked before storage" in await pg.inner_text(".turns .masking-note"))

        # --- security: every shell command passed the Rust forbidden-token policy and the UIA script is well formed ---
        shell = await pg.evaluate("window.__shell")
        low = [s.lower() for s in shell]
        bad = [t for t in FORBIDDEN for s in low if t in s]
        ck("no shell command contains a forbidden token", not bad, str(set(bad)))
        uia = [s for s in shell if "UIAutomationClient" in s][0]
        bal = all(uia.count(a)==uia.count(c) for a,c in ["()","{}","[]"]) and uia.count("'")%2==0 and '"' not in uia and "\n" not in uia
        ck("UIA script balanced, single-line, no double quotes", bal, f"len={len(uia)}")

        # --- chat with image ---
        await pg.click("nav a[href='/chat']"); await pg.wait_for_selector(".page-head >> text=Connected")
        await pg.locator("input[type=file]").set_input_files({"name":"a.png","mimeType":"image/png","buffer":bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082")})
        await pg.wait_for_selector(".attach-preview img"); await pg.fill("textarea","what is this"); await pg.keyboard.press("Enter")
        await pg.wait_for_selector("text=Echo: what is this", timeout=8000)
        ck("chat sent image_base64", requests.get("http://127.0.0.1:8000/debug").json()["chat_image"] is True)
        ck("attached image shown in bubble", await pg.locator(".bubble.user img.attached").count()==1)
        ck("screenshot button visible in desktop mode", await pg.locator("button[title='Attach a screenshot']").count()==1)

        # H4: Chat Attach screenshot blocked with visible message for sensitive window
        await pg.click("button[title='Attach a screenshot']")
        await pg.wait_for_selector("text=Screenshot blocked: A sensitive window is in the foreground", timeout=8000)
        ck("chat Attach screenshot blocked with visible message", True)
        ck("attachment not added when blocked", await pg.locator(".attach-preview img").count() == 0)

        # H4: Allow-listed app is sent (structured allowlist with exact process match)
        await pg.evaluate("window.localStorage.setItem('jarvis_privacy_allowlist', JSON.stringify([{process: 'chrome', title_regex: 'chase'}]))")
        await pg.click("button[title='Attach a screenshot']")
        await pg.wait_for_selector(".attach-preview img", timeout=8000)
        ck("allow-listed app screenshot attaches successfully", True)
        await pg.evaluate("window.__fg_override = null; window.localStorage.removeItem('jarvis_privacy_allowlist')")

        # --- chat with masked secret shows masking_note ---
        await pg.fill("textarea", "my card is 4532 0150 0000 0000 please keep safe")
        await pg.keyboard.press("Enter")
        await pg.wait_for_selector(".msg.assistant .masking-note", timeout=8000)
        ck("chat bubble displays masking_note", "masked before storage" in await pg.inner_text(".msg.assistant .masking-note"))

        # --- chat confirm card interactive buttons ---
        await pg.fill("textarea", "Mom ka birthday 14 March yaad rakh")
        await pg.keyboard.press("Enter")
        await pg.wait_for_selector(".confirm-card", timeout=8000)
        ck("chat assistant displays interactive confirm card", await pg.locator(".confirm-card").count() >= 1)
        ck("confirm card has Yes and No buttons", await pg.locator(".btn-confirm-yes").count() >= 1 and await pg.locator(".btn-confirm-no").count() >= 1)
        await pg.click(".btn-confirm-yes")
        await pg.wait_for_selector("text=Ho gaya Boss! Memory entry saved.", timeout=8000)
        ck("clicking Yes button sends haan and confirms action", True)

        # --- personal pages + redirects ---
        await pg.click("nav a[href='/files']"); await pg.click("button:has-text('View documents')")
        await pg.wait_for_selector("text=doc-1"); await pg.click("text=doc-1"); await pg.wait_for_selector("text=Hello chunk text"); ck("My Files lists docs and chunks", True)
        await pg.evaluate("window.history.pushState(null, '', '/knowledge'); window.dispatchEvent(new PopStateEvent('popstate'));")
        await asyncio.sleep(0.3)
        ck("redirect /knowledge -> /files works", pg.url.endswith("/files"))

        await pg.click("nav a[href='/inbox']")
        await pg.wait_for_selector("text=Inbox & Tasks (Placeholder)"); ck("inbox placeholder loaded", True)
        await pg.evaluate("window.history.pushState(null, '', '/leads'); window.dispatchEvent(new PopStateEvent('popstate'));")
        await asyncio.sleep(0.3)
        ck("redirect /leads -> /inbox works", pg.url.endswith("/inbox"))

        await pg.click("nav a[href='/owner']"); await pg.wait_for_selector("text=bob@x.com"); ck("Owner Settings users table", True)
        await pg.click("button:has-text('Features')"); await pg.wait_for_selector("text=nexus.chat"); ck("global features tab", True)
        await pg.evaluate("window.history.pushState(null, '', '/admin'); window.dispatchEvent(new PopStateEvent('popstate'));")
        await asyncio.sleep(0.3)
        ck("redirect /admin -> /owner works", pg.url.endswith("/owner"))

        # --- Home: Upcoming Birthdays Card ---
        await pg.click("nav a[href='/']")
        await pg.wait_for_selector("text=Upcoming Birthdays & Anniversaries", timeout=8000)
        ck("Home displays upcoming birthdays card", True)
        ck("Home shows upcoming event for Mom", "Mom" in await pg.inner_text(".page") and "Birthday" in await pg.inner_text(".page"))

        # --- Contacts Page: List, Create, Lock, Unlock, Delete ---
        await pg.click("nav a[href='/contacts']")
        await pg.wait_for_selector("text=Personal Contacts", timeout=8000)
        ck("Contacts page loads from sidebar", True)
        ck("Contacts list shows seeded contact", "Mom" in await pg.inner_text(".page"))
        ck("Mom notes readable when vault is unlocked", "Loves lavender tea" in await pg.inner_text(".page"))

        # Add new contact with private notes
        await pg.click("button:has-text('+ Add Contact')")
        await pg.wait_for_selector("text=Add Personal Contact", timeout=5000)
        await pg.fill("input[placeholder='Full name or nickname']", "Alice Walker")
        await pg.fill("input[placeholder='email@example.com']", "alice@example.com")
        await pg.fill("input[placeholder='+1 555-0100']", "+1 555-9876")
        await pg.fill("textarea[placeholder*='Personal notes']", "Secret allergy: peanuts and shellfish.")
        await pg.click("button:has-text('Save Contact')")
        await pg.wait_for_selector("text=Contact created", timeout=8000)
        ck("New contact created with notes", "Alice Walker" in await pg.inner_text(".page"))
        ck("Alice notes visible when unlocked", "Secret allergy: peanuts" in await pg.inner_text(".page"))

        # Lock vault via Header Lock button
        await pg.click("header .app-header-right button:has-text('Vault Unlocked')")
        await asyncio.sleep(0.5)
        await pg.wait_for_selector("text=Vault Locked", timeout=8000)
        ck("Vault status changes to Vault Locked in header", True)
        ck("Notes display locked banner", "Unlock vault to view/edit notes" in await pg.inner_text(".page"))

        # Click locked notes banner to open unlock modal
        await pg.click("text=Unlock vault to view/edit notes")
        await pg.wait_for_selector("text=Unlock Memory Vault", timeout=5000)
        ck("Unlock modal opens on clicking locked note banner", True)
        await pg.fill("input[placeholder='Owner master passphrase']", "Passw0rd!")
        await pg.click("button:has-text('Unlock Vault')")
        await pg.wait_for_selector("text=Vault unlocked successfully", timeout=8000)
        ck("Vault unlocked successfully via modal", True)
        await pg.wait_for_selector("text=Secret allergy: peanuts", timeout=8000)
        ck("Decrypted notes readable again after unlocking", True)

        # Delete contact with confirmation
        await pg.click(".contact-card:has-text('Alice Walker') button:has-text('Delete')")
        await pg.wait_for_selector("text=Confirm Deletion", timeout=5000)
        await pg.click(".modal-card button:has-text('Delete Contact')")
        await pg.wait_for_selector("text=Contact deleted", timeout=8000)
        ck("Contact deleted via confirmation modal", "Alice Walker" not in await pg.inner_text(".page"))

        # Switch to Upcoming tab
        await pg.click("button:has-text('Upcoming Events')")
        await pg.wait_for_selector("text=Upcoming Birthdays & Anniversaries (Next 14 Days)", timeout=5000)
        ck("Upcoming events tab displays upcoming birthdays table", "Mom" in await pg.inner_text(".page"))


        # --- theme ---
        await pg.click("nav a[href='/settings']"); await pg.click("button:has-text('Light')")
        ck("light theme applied", await pg.evaluate("document.documentElement.dataset.theme")=="light")
        await pg.reload(); await pg.wait_for_selector(".sidebar")
        ck("theme persists + session intact after reload", await pg.evaluate("document.documentElement.dataset.theme")=="light" and await pg.locator(".sidebar").count()==1)
        await pg.screenshot(path="/tmp/e2e/settings_light.png")
        await pg.click("button:has-text('Dark')")

        # --- persona settings (Step D) ---
        await pg.click("button:has-text('Persona')")
        await pg.wait_for_selector("text=JARVIS Persona & Tone", timeout=8000)
        ck("persona settings tab loads", True)
        page_text = await pg.inner_text(".page")
        ck("safe-word hint visible", "bas kar" in page_text and "serious ho ja" in page_text)

        # Test nickname regex validation
        nick_input = pg.locator("input[placeholder*='e.g. Boss']")
        await nick_input.fill("Invalid#Nickname!")
        await pg.wait_for_selector("text=1-32 alphanumeric characters", timeout=3000)
        ck("nickname regex validation blocks invalid characters", await pg.locator("button:has-text('Save Persona')").is_disabled())
        await nick_input.fill("Tony Stark")
        ck("valid nickname enables save button", not await pg.locator("button:has-text('Save Persona')").is_disabled())

        # Test roast slider level 2 opt-in modal
        slider = pg.locator("input[type=range]")
        await slider.evaluate("el => { const s = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set; s.call(el, '2'); el.dispatchEvent(new Event('input', { bubbles: true })); }")
        await pg.wait_for_selector("text=Unlock Roast Levels 2 (Witty) & 3 (Savage but friendly)?", timeout=5000)
        ck("roast level 2 triggers explicit opt-in confirmation modal", True)
        await pg.click("button:has-text('I Agree & Unlock')")
        await pg.wait_for_selector("text=Spicy Unlocked", timeout=5000)
        ck("spicy unlocked badge displayed after explicit opt-in", True)

        # Change language and save
        await pg.select_option("select", "english")
        await pg.click("button:has-text('Save Persona')")
        await pg.wait_for_selector("text=Persona settings saved", timeout=5000)
        ck("persona settings save successfully", True)

        # Verify backend received saved settings
        d_p = requests.get("http://127.0.0.1:8000/api/v1/owner/persona").json()
        ck("backend updated with saved persona settings", d_p["owner_nickname"] == "Tony Stark" and d_p["primary_language"] == "english" and d_p["roast_level"] == 2 and d_p["opt_in_roast_2_3"] is True)

        # Test Reset Tone button
        await pg.click("button:has-text('Reset Tone')")
        await pg.wait_for_selector("text=Tone reset to serious", timeout=5000)
        ck("reset tone drops roast level to 0 (serious)", requests.get("http://127.0.0.1:8000/api/v1/owner/persona").json()["roast_level"] == 0)

        await pg.click("nav >> text=Voice & Tasks"); await pg.screenshot(path="/tmp/e2e/console_dark.png")
        ck("no uncaught page errors", not errs, str(errs[:3]))
        await b.close()
asyncio.run(main())
print("RESULT", sum(R), "/", len(R))
