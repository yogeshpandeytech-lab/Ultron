import asyncio
import json
import os
import sys
import time
import httpx
import websockets
from playwright.async_api import async_playwright

TINY = "/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////wgALCAABAAEBAREA/8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABPxA="
UIA = json.dumps({
    "sw": 1536, "sh": 864, "fg": "Untitled - Notepad", "proc": "notepad", "ms": 420,
    "els": [
        {"n": "Save", "t": "Button", "x": 1200, "y": 720, "w": 80, "h": 40, "e": True, "a": "btnSave"},
        {"n": "Text editor", "t": "Edit", "x": 10, "y": 60, "w": 1500, "h": 700, "e": True, "a": ""},
        {"n": "Tiny", "t": "Button", "x": 5, "y": 5, "w": 2, "h": 2, "e": True, "a": ""}
    ]
})

FAKE_TAURI = f"""
window.__cmds = [];
window.__shell = [];
const TINY = "{TINY}";
const UIA = {json.dumps(UIA)};
window.__TAURI_INTERNALS__ = {{
  metadata: {{ currentWindow: {{ label: "main" }}, currentWebview: {{ windowLabel: "main", label: "main" }} }},
  transformCallback: (cb) => 1,
  invoke: async (cmd, args) => {{
    window.__cmds.push({{ cmd, args }});
    if (cmd === "computer_observe") {{
      return {{ primaryBase64: TINY, primaryPhysicalWidth: 1920, primaryPhysicalHeight: 1080, primaryScaleFactor: 1.25, primaryLlmWidth: 1280, primaryLlmHeight: 720 }};
    }}
    if (cmd === "safe_shell_exec") {{
      window.__shell.push(args?.command);
      return "WARNING noise\\n" + UIA;
    }}
    if (cmd === "execute_desktop_action") {{
      return {{ status: "success", action: args?.action }};
    }}
    if (cmd === "system_info") return {{ os: "Windows" }};
    if (cmd === "release_inputs" || cmd === "trigger_emergency_stop" || cmd === "restore_nexus") return "OK";
    if (cmd === "get_device_secret") {{
      const id = args?.deviceId || args?.device_id;
      return (id && localStorage.getItem("__secret_" + id)) || localStorage.getItem("__test_device_secret") || window.__device_secret || null;
    }}
    if (cmd === "set_device_secret") {{
      const id = args?.deviceId || args?.device_id;
      if (id) localStorage.setItem("__secret_" + id, args?.secret || "");
      localStorage.setItem("__test_device_secret", args?.secret || "");
      window.__device_secret = args?.secret;
      return "OK";
    }}
    if (cmd === "delete_device_secret") {{
      const id = args?.deviceId || args?.device_id;
      if (id) localStorage.removeItem("__secret_" + id);
      localStorage.removeItem("__test_device_secret");
      window.__device_secret = null;
      return "OK";
    }}
    if (cmd === "get_local_device_id") {{
      let id = localStorage.getItem("__test_local_device_id");
      if (!id) {{
        id = "jarvis-win-" + Date.now();
        localStorage.setItem("__test_local_device_id", id);
      }}
      return id;
    }}
    if (cmd === "set_local_device_id") {{ localStorage.setItem("__test_local_device_id", args?.deviceId || "jarvis-win-e2etest"); return "OK"; }}
    if (cmd === "get_controller_device_id") return localStorage.getItem("__test_ctrl_device_id") || "jarvis-ctrl-e2etest";
    if (cmd === "set_controller_device_id") {{ localStorage.setItem("__test_ctrl_device_id", args?.deviceId || ""); return "OK"; }}
    return null;
  }},
}};
"""

async def run_audit():
    os.makedirs("evidence/screenshots", exist_ok=True)
    os.makedirs("BotBackend/evidence/screenshots", exist_ok=True)
    results = []
    page_errors = []
    console_logs = []

    def record(name, passed, detail=""):
        results.append({"name": name, "passed": passed, "detail": detail})
        status = "PASS" if passed else "FAIL"
        print(f"[{status}] {name} {detail}")

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            channel="chrome",
            headless=True,
            args=[
                "--use-fake-device-for-media-stream",
                "--use-fake-ui-for-media-stream",
                "--autoplay-policy=no-user-gesture-required",
            ]
        )
        ctx = await browser.new_context(
            permissions=["microphone", "clipboard-read", "clipboard-write"],
            viewport={"width": 1280, "height": 820}
        )
        await ctx.add_init_script(FAKE_TAURI)
        pg = await ctx.new_page()

        pg.on("pageerror", lambda e: page_errors.append(str(e)))
        pg.on("console", lambda msg: console_logs.append(f"[{msg.type}] {msg.text}"))

        print("\n--- 1. Testing Login Page & Validation ---")
        await pg.goto("http://127.0.0.1:1420/login")
        await pg.wait_for_selector("form.auth")
        record("Login page renders", True)

        # Test invalid login
        await pg.fill("input[type=email]", "wrong@jarvis.ai")
        await pg.fill("input[type=password]", "WrongPass@123")
        await pg.click("button.primary")
        try:
            await pg.wait_for_selector(".alert", timeout=4000)
            err_text = await pg.inner_text(".alert")
            record("Invalid login shows error alert", bool(err_text), err_text)
        except Exception as e:
            record("Invalid login shows error alert", False, str(e))

        # Test valid login with Owner
        await pg.fill("input[type=email]", "admin@jarvis.ai")
        await pg.fill("input[type=password]", "Admin@123456")
        await pg.click("button.primary")
        token = ""
        try:
            await pg.wait_for_url("http://127.0.0.1:1420/", timeout=6000)
            record("Valid login redirects to Home (/)", True)
            token = await pg.evaluate("() => localStorage.getItem('nexus_token')") or ""
            assert token, "Login succeeded but nexus_token is missing in localStorage"
        except Exception as e:
            record("Valid login redirects to Home (/)", False, str(e))

        print("\n--- 2. Testing Home Page (/) ---")
        try:
            await pg.wait_for_selector(".stat", timeout=5000)
            stats = await pg.locator(".stat").count()
            record("Home stats cards rendered", stats >= 4, f"Found {stats} cards")

            # Check Run check diagnostic
            run_check_btn = pg.locator("button:has-text('Run check')")
            if await run_check_btn.count() > 0:
                await run_check_btn.click()
                await pg.wait_for_selector(".live-frame", timeout=6000)
                record("Home Run check diagnostic executes UIA scan", True)
            else:
                record("Home Run check button present", False, "Button not found")
        except Exception as e:
            record("Home page check", False, str(e))

        print("\n--- 3. Testing Chat Page (/chat) ---")
        await pg.goto("http://127.0.0.1:1420/chat")
        try:
            await pg.wait_for_selector(".messages", timeout=5000)
            await asyncio.sleep(2.0)
            record("Chat page messages container loaded", True)
            # Check for either existing messages OR valid cold-start empty state (.empty)
            empty_count = await pg.locator(".empty").count()
            msg_count = await pg.locator(".msg").count()
            valid_state = (msg_count > 0) or (empty_count > 0)
            record("Chat history messages or cold-start empty state rendered", valid_state, f"Messages: {msg_count}, Empty states: {empty_count}")

            # Count initial assistant bubbles and capture previous text
            initial_assistant_count = await pg.locator(".bubble.assistant:not(.pending)").count()
            prev_bot_text = (await pg.locator(".bubble.assistant:not(.pending)").last.inner_text()).strip() if initial_assistant_count > 0 else ""

            # Test sending a message
            textarea = pg.locator("textarea")
            await textarea.fill("Hello Jarvis, this is an automated UI audit test.")
            await pg.wait_for_selector("button.round-send:not([disabled])", timeout=10000)
            await pg.click("button.round-send")

            # Wait for assistant response bubble count to increment by 1
            for _ in range(90):
                if await pg.locator(".bubble.assistant:not(.pending)").count() >= initial_assistant_count + 1:
                    break
                await asyncio.sleep(0.5)

            new_assistant_count = await pg.locator(".bubble.assistant:not(.pending)").count()
            assert new_assistant_count >= initial_assistant_count + 1, f"Expected assistant count at least {initial_assistant_count + 1}, got {new_assistant_count}"
            last_bot_text = (await pg.locator(".bubble.assistant:not(.pending)").last.inner_text()).strip()
            assert bool(last_bot_text), "New assistant reply text is empty"
            assert last_bot_text != prev_bot_text, "New assistant reply text must differ from previous"
            record("Chat message sent and assistant reply received", bool(last_bot_text), f"Count {initial_assistant_count}->{new_assistant_count}: " + last_bot_text[:60] + "...")

            # Test reload and assert that the seeded message persists and appears
            await pg.reload()
            await pg.wait_for_selector(".messages", timeout=10000)
            await pg.wait_for_selector(".msg", timeout=10000)
            reloaded_msg_count = await pg.locator(".msg").count()
            record(
                "Seeded chat message persists and appears after reload",
                reloaded_msg_count > 0,
                f"Rendered {reloaded_msg_count} messages after reload",
            )

            # Check that user bubble is on user side and reply is on assistant side
            user_msg = pg.locator(".msg.user").last
            bot_msg = pg.locator(".msg.assistant").last
            has_user_side = await user_msg.count() > 0
            has_bot_side = await bot_msg.count() > 0
            user_avatar = (await user_msg.locator(".avatar").inner_text()).strip() if has_user_side else ""
            bot_avatar = (await bot_msg.locator(".avatar").inner_text()).strip() if has_bot_side else ""
            bubble_aligned = has_user_side and has_bot_side and "You" in user_avatar and "N" in bot_avatar
            record(
                "Chat bubble alignment: user on right ('You') and assistant on left ('N')",
                bubble_aligned,
                f"User avatar='{user_avatar}', Assistant avatar='{bot_avatar}'",
            )
        except Exception as e:
            record("Chat flow test", False, f"{e} (last logs: {console_logs[-5:] if console_logs else []})")

        print("\n--- 4. Testing Console (Voice & Tasks: /console) ---")
        await pg.goto("http://127.0.0.1:1420/console")
        try:
            await pg.wait_for_selector(".orb-wrap", timeout=5000)
            record("Console Orb visualizer rendered", True)
            mic_btn = pg.locator("button.mic")
            record("Voice hold-to-talk button present", await mic_btn.count() > 0)
            task_input = pg.locator("input[placeholder*='notepad']")
            record("Desktop task input field present", await task_input.count() > 0)
            slash_search = pg.locator("button:has-text('/search')")
            record("Console quick slash search chip present", await slash_search.count() > 0)
            handsfree_btn = pg.locator("button:has-text('Hands-Free')")
            record("Console hands-free toggle present", await handsfree_btn.count() > 0)
        except Exception as e:
            record("Console page check", False, str(e))

        print("\n--- 5. Testing Vault Unlock & Lock ---")
        try:
            vault_btn = pg.locator("button:has-text('Vault')")
            if await vault_btn.count() > 0:
                btn_text = await vault_btn.first.inner_text()
                record("Layout Vault button present", True, f"State: {btn_text}")
                if "Locked" in btn_text:
                    await vault_btn.first.click()
                    await pg.wait_for_selector(".modal-card", timeout=3000)
                    record("VaultUnlockModal opens on click", True)
                    # Enter wrong passphrase
                    await pg.fill(".modal-card input[type=password]", "WrongPass")
                    await pg.click(".modal-card button.primary")
                    await asyncio.sleep(1)
                    # Now enter correct passphrase
                    await pg.fill(".modal-card input[type=password]", "Admin@123456")
                    await pg.click(".modal-card button.primary")
                    await asyncio.sleep(1.5)
                    new_btn_text = await vault_btn.first.inner_text()
                    record("Vault unlocks with correct passphrase", "Unlocked" in new_btn_text, new_btn_text)
                else:
                    record("Vault already in unlocked state", True, btn_text)
            else:
                record("Layout Vault button present", False)
        except Exception as e:
            record("Vault unlock test", False, str(e))

        print("\n--- 6. Testing Contacts Page (/contacts) ---")
        await pg.goto("http://127.0.0.1:1420/contacts")
        try:
            await pg.wait_for_selector(".page", timeout=5000)
            record("Contacts page loaded", True)
            tabs = await pg.locator("button:has-text('Upcoming'), button:has-text('All Contacts')").count()
            record("Contacts tabs present", tabs > 0, f"Found {tabs} tab buttons")
        except Exception as e:
            record("Contacts page test", False, str(e))

        print("\n--- 7. Testing Files / Knowledge Page (/files) ---")
        await pg.goto("http://127.0.0.1:1420/files")
        try:
            await pg.wait_for_selector(".page", timeout=5000)
            record("Files / Knowledge page loaded", True)
            file_input = pg.locator("input[type=file]")
            record("PDF upload file input present", await file_input.count() > 0)
            view_btn = pg.locator("button:has-text('View documents')")
            record("View documents button present", await view_btn.count() > 0)
        except Exception as e:
            record("Files page test", False, str(e))

        print("\n--- 8. Testing Admin / Owner Page (/owner) ---")
        await pg.goto("http://127.0.0.1:1420/owner")
        try:
            await pg.wait_for_selector(".page", timeout=5000)
            record("Owner/Admin page loaded", True)
            tabs = await pg.locator("button:has-text('Users'), button:has-text('Global features'), button:has-text('Chat logs')").count()
            record("Admin tabs rendered", tabs >= 2, f"Found {tabs} tabs")
        except Exception as e:
            record("Admin page test", False, str(e))

        print("\n--- 9. Testing Settings Page (/settings) ---")
        await pg.goto("http://127.0.0.1:1420/settings")
        try:
            await pg.wait_for_selector(".page", timeout=5000)
            record("Settings page loaded", True)
            # Switch to Persona tab
            persona_tab_btn = pg.locator("button:has-text('Persona')")
            if await persona_tab_btn.count() > 0:
                await persona_tab_btn.click()
                record("Persona settings tab opened", True)
                await pg.wait_for_selector("input[type=range], .slider", timeout=3000)
                record("Roast level slider rendered", True)
        except Exception as e:
            record("Settings page test", False, str(e))

        print("\n--- 10. Testing Devices Page (/devices) ---")
        try:
            await pg.goto("http://127.0.0.1:1420/devices")
            await pg.wait_for_selector(".devices-page", timeout=5000)
            record("Devices page loaded", True)

            # Wait for local device id to be resolved from async storage
            await pg.wait_for_function("() => !document.querySelector('.mono-badge')?.innerText?.includes('Generating')", timeout=5000)

            # Check this device card rendered
            this_card = pg.locator(".device-card-this")
            record("This device card rendered", await this_card.count() > 0)

            # Check register button or rotate secret button
            reg_btn = pg.locator(".device-card-this button:has-text('Register This Device')")
            rotate_btn = pg.locator(".device-card-this button:has-text('Rotate Secret')")
            if await reg_btn.count() > 0:
                await pg.wait_for_selector(".device-card-this button:has-text('Register This Device'):not([disabled])", timeout=5000)
                await reg_btn.click()
                record("Clicked Register This Device", True)
            elif await rotate_btn.count() > 0:
                await rotate_btn.click()
                record("Clicked Rotate Secret", True)
            else:
                record("Device register/rotate button found", False, "No button")

            try:
                for _ in range(40):
                    if await pg.locator(".secret-dialog").count() > 0:
                        break
                    if await pg.locator(".toast-error, .toast").count() > 0:
                        toast_text = await pg.locator(".toast-error, .toast").first.inner_text()
                        if "failed" in toast_text.lower() or "error" in toast_text.lower():
                            raise RuntimeError(f"Registration toast error: {toast_text}")
                    await asyncio.sleep(0.2)

                await pg.wait_for_selector(".secret-dialog", timeout=4000)
                record("One-time secret display modal opened", True)
                await pg.screenshot(path="evidence/screenshots/secret_dialog.png")
                try:
                    await pg.screenshot(path="BotBackend/evidence/screenshots/secret_dialog.png")
                except Exception:
                    pass

                # Confirm secret checkbox and close
                checkbox = pg.locator(".confirm-checkbox input[type=checkbox]")
                await checkbox.check()
                i_saved_btn = pg.locator("button:has-text('I Saved It')")
                record("I Saved It button enabled on check", await i_saved_btn.is_enabled())
                await i_saved_btn.click()
                await pg.wait_for_selector(".secret-dialog", state="detached", timeout=3000)
                record("Secret modal closed safely", True)
            except Exception as ex:
                record("Secret modal interaction", False, str(ex))

            # Screenshot devices page initial state
            await pg.screenshot(path="evidence/screenshots/devices_page.png")
            try:
                await pg.screenshot(path="BotBackend/evidence/screenshots/devices_page.png")
            except Exception:
                pass

            # Test generate pairing code
            pair_btn = pg.locator("button:has-text('Generate Pairing Code')")
            if await pair_btn.count() > 0:
                await pair_btn.click()
                await pg.wait_for_selector(".code-display-value", timeout=5000)
                code_text = (await pg.inner_text(".code-display-value")).strip()
                record("Pairing code generated (8-digit)", len(code_text.replace(" ", "")) == 8, f"Code: {code_text}")
                countdown_text = await pg.inner_text(".code-countdown")
                record("Countdown timer running", "Expires in" in countdown_text, countdown_text)
                await pg.screenshot(path="evidence/screenshots/pairing_code.png")
                try:
                    await pg.screenshot(path="BotBackend/evidence/screenshots/pairing_code.png")
                except Exception:
                    pass

            # Verify permissions warning banner
            perm_warning = pg.locator(".permission-warning-banner")
            if await perm_warning.count() > 0:
                warning_text = await perm_warning.inner_text()
                has_rule = "Control ON = the other device can use your mouse and keyboard" in warning_text
                record("Control switch warning text rendered verbatim", has_rule)

                # Granular permission switches rendered
                switches = pg.locator(".perm-toggle-row input[type=checkbox]")
                record("Granular permission switches rendered", await switches.count() >= 3)

            # Check Device Fleet Table and Security Activity Table
            tables = await pg.locator(".data-table").count()
            record("Device fleet and security audit tables rendered", tables >= 2, f"Found {tables} tables")

            # Test Screen Viewing Banner (triggered by external controller over real WS)
            try:
                local_dev_id = ""
                badge_elem = pg.locator(".device-card-this .mono-badge")
                if await badge_elem.count() > 0:
                    raw_badge = (await badge_elem.first.inner_text()).strip()
                    local_dev_id = raw_badge.replace("ID:", "").strip()

                if local_dev_id:
                    local_target_secret = await pg.evaluate(f"() => localStorage.getItem('__secret_{local_dev_id}') || localStorage.getItem('__test_device_secret')")
                    ext_ctrl_id = f"auditor-ctrl-{int(time.time())}"
                    ext_ctrl_secret = ""

                    async with httpx.AsyncClient() as client:
                        c_reg = await client.post(
                            "http://127.0.0.1:8000/api/v1/devices/register",
                            headers={"Authorization": f"Bearer {token}"},
                            json={
                                "device_id": ext_ctrl_id,
                                "device_name": "Auditor Mobile Controller",
                                "platform": "android",
                                "role": "controller",
                            },
                        )
                        if c_reg.status_code == 200:
                            ext_ctrl_secret = c_reg.json().get("device_secret", "")

                        devs_res = await client.get("http://127.0.0.1:8000/api/v1/devices", headers={"Authorization": f"Bearer {token}"})
                        target_row = next((d for d in devs_res.json() if d["device_id"] == local_dev_id), None)
                        target_db_id = target_row["id"] if target_row else None

                        active_code = ""
                        code_val_elem = pg.locator(".code-display-value")
                        if await code_val_elem.count() > 0:
                            active_code = (await code_val_elem.inner_text()).replace(" ", "").strip()
                        else:
                            pair_res = await client.post(
                                "http://127.0.0.1:8000/api/v1/devices/pair/start",
                                headers={"Authorization": f"Bearer {token}", "X-Device-Secret": local_target_secret},
                                json={"device_id": local_dev_id},
                            )
                            if pair_res.status_code == 200:
                                active_code = pair_res.json()["code"]

                        if active_code and ext_ctrl_id:
                            await client.post(
                                "http://127.0.0.1:8000/api/v1/devices/pair/confirm",
                                headers={"Authorization": f"Bearer {token}"},
                                json={"controller_device_id": ext_ctrl_id, "code": active_code},
                            )
                            await client.post(
                                "http://127.0.0.1:8000/api/v1/devices/pair/approve",
                                headers={"Authorization": f"Bearer {token}", "X-Device-Secret": local_target_secret},
                                json={"controller_device_id": ext_ctrl_id},
                            )
                            if target_db_id:
                                await client.patch(
                                    f"http://127.0.0.1:8000/api/v1/devices/{target_db_id}/permissions",
                                    headers={"Authorization": f"Bearer {token}", "X-Device-Secret": local_target_secret},
                                    json={"permissions": {"view_screen": True, "control": True, "files": False}},
                                )

                    await pg.evaluate("() => window.dispatchEvent(new CustomEvent('nexus-reconnect'))")
                    await asyncio.sleep(1.0)

                    ctrl_ws = await websockets.connect(
                        f"ws://127.0.0.1:8000/ws/nexus?access_token={token}&client_id=ext_auditor_{int(time.time())}&platform=android&device_id={ext_ctrl_id}"
                    )
                    await ctrl_ws.send(json.dumps({
                        "type": "nexus.device.auth",
                        "device_id": ext_ctrl_id,
                        "device_secret": ext_ctrl_secret,
                    }))
                    await ctrl_ws.send(json.dumps({"type": "nexus.heartbeat"}))
                    await asyncio.sleep(0.5)

                    await ctrl_ws.send(json.dumps({
                        "type": "remote.view.start",
                        "target_device_id": local_dev_id,
                    }))

                    # Wait for desktop client to render active banner
                    await pg.wait_for_selector(".remote-view-banner", timeout=6000)
                    record("Screen viewing banner rendered on active viewing", True)
                    await pg.screenshot(path="evidence/screenshots/screen_viewing_banner.png")
                    try:
                        await pg.screenshot(path="BotBackend/evidence/screenshots/screen_viewing_banner.png")
                    except Exception:
                        pass

                    # Stop view from external controller
                    await ctrl_ws.send(json.dumps({
                        "type": "remote.view.stop",
                        "target_device_id": local_dev_id,
                    }))
                    await pg.wait_for_selector(".remote-view-banner", state="detached", timeout=4000)
                    record("Screen viewing banner dismissed on stop view", True)
                    await ctrl_ws.close()
            except Exception as banner_err:
                record("Screen viewing banner test", False, str(banner_err))

        except Exception as e:
            record("Devices page test", False, str(e))

        print("\n--- 11. Testing Floating Widget (nexus-widget) ---")
        widget_ctx = await browser.new_context(viewport={"width": 150, "height": 150})
        await widget_ctx.add_init_script("""
window.__cmds = [];
window.__TAURI_INTERNALS__ = {
  metadata: { currentWindow: { label: "nexus-widget" }, currentWebview: { windowLabel: "nexus-widget", label: "nexus-widget" } },
  transformCallback: (cb) => 1,
  invoke: async (cmd, args) => {
    window.__cmds.push({ cmd, args });
    return "OK";
  },
};
""")
        widget_pg = await widget_ctx.new_page()
        await widget_pg.goto("http://127.0.0.1:1420/")
        try:
            await widget_pg.wait_for_selector(".orb, .widget-stop-btn", timeout=5000)
            stop_btn = widget_pg.locator(".widget-stop-btn")
            record("Widget overlay rendered with emergency STOP button", await stop_btn.count() > 0)
            await stop_btn.click()
            stop_cmd = await widget_pg.evaluate("window.__cmds")
            has_stop = any(c.get("cmd") == "trigger_emergency_stop" for c in stop_cmd)
            record("Widget STOP button invokes trigger_emergency_stop", has_stop)
        except Exception as e:
            record("Widget test", False, str(e))

        print("\n--- 12. Testing Remote Controller Page (/remote) with Fake Target ---")
        try:
            fake_target_id = f"fake-target-{int(time.time())}"
            fake_target_secret = ""
            fake_target_db_id = None
            ctrl_dev_id = f"jarvis-ctrl-{int(time.time())}"
            ctrl_secret = ""
            ctrl_db_id = None

            async with httpx.AsyncClient() as client:
                # 1. Register fake target device
                t_resp = await client.post(
                    "http://127.0.0.1:8000/api/v1/devices/register",
                    headers={"Authorization": f"Bearer {token}"},
                    json={
                        "device_id": fake_target_id,
                        "device_name": "Target Laptop Lab",
                        "platform": "desktop",
                        "role": "target",
                    },
                )
                assert t_resp.status_code == 200, f"Fake target reg failed: {t_resp.text}"
                t_data = t_resp.json()
                fake_target_secret = t_data["device_secret"]
                fake_target_db_id = t_data["id"]

                # 2. Register controller device
                c_resp = await client.post(
                    "http://127.0.0.1:8000/api/v1/devices/register",
                    headers={"Authorization": f"Bearer {token}"},
                    json={
                        "device_id": ctrl_dev_id,
                        "device_name": "Web Remote Controller",
                        "platform": "browser",
                        "role": "controller",
                    },
                )
                assert c_resp.status_code == 200, f"Controller reg failed: {c_resp.text}"
                c_data = c_resp.json()
                ctrl_secret = c_data["device_secret"]
                ctrl_db_id = c_data["id"]

                # 3. Pair fake target and controller
                p_start = await client.post(
                    "http://127.0.0.1:8000/api/v1/devices/pair/start",
                    headers={"Authorization": f"Bearer {token}", "X-Device-Secret": fake_target_secret},
                    json={"device_id": fake_target_id},
                )
                p_code = p_start.json()["code"]

                await client.post(
                    "http://127.0.0.1:8000/api/v1/devices/pair/confirm",
                    headers={"Authorization": f"Bearer {token}"},
                    json={"controller_device_id": ctrl_dev_id, "code": p_code},
                )

                await client.post(
                    "http://127.0.0.1:8000/api/v1/devices/pair/approve",
                    headers={"Authorization": f"Bearer {token}", "X-Device-Secret": fake_target_secret},
                    json={"controller_device_id": ctrl_dev_id},
                )

                # 4. Set target permissions: view_screen=true, control=true, files=false
                await client.patch(
                    f"http://127.0.0.1:8000/api/v1/devices/{fake_target_db_id}/permissions",
                    headers={
                        "Authorization": f"Bearer {token}",
                        "X-Device-Secret": fake_target_secret,
                    },
                    json={"permissions": {"view_screen": True, "control": True, "files": False}},
                )

            # Store controller credentials in localStorage so browser on /remote uses them
            await pg.evaluate(f"""() => {{
                localStorage.setItem('__test_ctrl_device_id', '{ctrl_dev_id}');
                localStorage.setItem('__secret_{ctrl_dev_id}', '{ctrl_secret}');
            }}""")

            target_ws = await websockets.connect(
                f"ws://127.0.0.1:8000/ws/nexus?access_token={token}&client_id=target_runner_{int(time.time())}&platform=desktop&device_id={fake_target_id}"
            )
            await target_ws.send(json.dumps({
                "type": "nexus.device.auth",
                "device_id": fake_target_id,
                "device_secret": fake_target_secret,
            }))
            await target_ws.send(json.dumps({"type": "nexus.heartbeat"}))
            try:
                await asyncio.wait_for(target_ws.recv(), timeout=3.0)
            except Exception:
                pass

            # Desktop viewport test
            await pg.set_viewport_size({"width": 1280, "height": 800})
            await pg.goto("http://127.0.0.1:1420/remote")
            await pg.wait_for_selector(".remote-page", timeout=5000)
            record("Remote controller page loaded", True)

            # Select target
            await pg.select_option("#target-select", fake_target_id)
            record("Target device selected", True)

            # Connect controller
            connect_btn = pg.locator(".remote-btn-primary:has-text('Connect Controller')")
            if await connect_btn.count() > 0:
                await connect_btn.click()
                await pg.wait_for_selector(".remote-btn-primary:has-text('Start View')", timeout=6000)
            record("Controller connected to NEXUS channel", True)

            # Click Start View
            await pg.click(".remote-btn-primary:has-text('Start View')")
            # Wait for fake target to receive remote.viewer.active
            try:
                await asyncio.wait_for(target_ws.recv(), timeout=3.0)
            except Exception:
                pass

            # Fake target sends clear JPEG frame
            await target_ws.send(json.dumps({
                "type": "nexus.screen.frame",
                "data": TINY,
                "foreground": "Visual Studio Code",
                "process_name": "Code.exe",
            }))

            await pg.wait_for_selector(".remote-stream-img", timeout=5000)
            await pg.wait_for_selector(".status-chip:has-text('Viewing')", timeout=5000)
            record("Remote page renders live frame and viewing status chip", True)

            # Desktop screenshot at 1280x800
            await pg.screenshot(path="evidence/screenshots/remote_controller_desktop.png")
            try:
                await pg.screenshot(path="BotBackend/evidence/screenshots/remote_controller_desktop.png")
            except Exception:
                pass

            # Mobile screenshot at 390x844
            await pg.set_viewport_size({"width": 390, "height": 844})
            await pg.screenshot(path="evidence/screenshots/remote_controller_mobile.png")
            try:
                await pg.screenshot(path="BotBackend/evidence/screenshots/remote_controller_mobile.png")
            except Exception:
                pass
            await pg.set_viewport_size({"width": 1280, "height": 800})

            # Sensitive Window Shield: Fake target sends blocked frame
            await target_ws.send(json.dumps({
                "type": "nexus.screen.frame",
                "data": "",
                "foreground": "Password Prompt",
                "process_name": "CredentialUIBroker.exe",
                "blocked": "sensitive_window",
            }))

            await pg.wait_for_selector(".status-chip:has-text('Blocked')", timeout=5000)
            await pg.wait_for_selector(".remote-shield-overlay", timeout=5000)
            record("Remote page renders shield overlay and blocked status chip", True)

            # Resumed state: Fake target sends clean frame
            await asyncio.sleep(0.3)
            await target_ws.send(json.dumps({
                "type": "nexus.screen.frame",
                "data": TINY,
                "foreground": "Notepad",
                "process_name": "notepad.exe",
            }))
            await pg.wait_for_selector(".chip-resumed, .chip-viewing", timeout=5000)
            record("Remote page renders resumed status chip", True)

            # Remote task dispatch with PERMISSION_DENIED (files=false)
            await pg.fill(".remote-task-input", "delete temp cache")

            # Assert NO button or element on /remote has 'Approve', 'Confirm', or 'Allow' in any state
            forbidden_count = await pg.locator("button:has-text('Approve'), button:has-text('Confirm'), button:has-text('Allow')").count()
            record("Remote controller page has NO Approve/Confirm/Allow buttons in any state", forbidden_count == 0)

            await pg.click("button:has-text('Send Task')")

            # Fake target receives remote task and sends it for execution
            try:
                for _ in range(10):
                    raw_msg = await asyncio.wait_for(target_ws.recv(), timeout=6.0)
                    t_task = json.loads(raw_msg)
                    if t_task.get("type") == "nexus.task":
                        await target_ws.send(json.dumps(t_task))
                        break
            except Exception as task_err:
                pass

            await pg.wait_for_selector(".alert-error", timeout=15000)
            err_text = await pg.inner_text(".alert-error")
            print(f"PERMISSION_DENIED producer on /remote: real server (target files=false) via intake echo: {err_text}")
            record("Remote task renders friendly PERMISSION_DENIED error text", "Target device has file operations disabled" in err_text or "Permission Denied" in err_text, err_text)

            # Revocation: delete controller and target device via REST
            async with httpx.AsyncClient() as client:
                if ctrl_db_id:
                    await client.delete(
                        f"http://127.0.0.1:8000/api/v1/devices/{ctrl_db_id}",
                        headers={"Authorization": f"Bearer {token}"},
                    )
                if fake_target_db_id:
                    await client.delete(
                        f"http://127.0.0.1:8000/api/v1/devices/{fake_target_db_id}",
                        headers={"Authorization": f"Bearer {token}"},
                    )
            await pg.wait_for_selector(".status-chip:has-text('Revoked'), .alert-revoked", timeout=10000)
            record("Remote page renders revoked status and termination alert", True)

            await target_ws.close()
        except Exception as e:
            record("Remote controller page test", False, str(e))

        await browser.close()

    print("\n================ AUDIT SUMMARY ================")
    total = len(results)
    passed = sum(1 for r in results if r["passed"])
    failed = total - passed
    print(f"Total Tests: {total} | Passed: {passed} | Failed: {failed}")
    if console_logs:
        print(f"\nCaptured {len(console_logs)} console log(s):")
        for cl in console_logs[-25:]:
            print(f"  {cl}")
    if page_errors:
        print(f"\nCaptured {len(page_errors)} uncaught page error(s):")
        for pe in page_errors:
            print(f"  - {pe}")

    return {"total": total, "passed": passed, "failed": failed, "results": results, "errors": page_errors}

if __name__ == "__main__":
    res = asyncio.run(run_audit())
    sys.exit(0 if res["failed"] == 0 else 1)
