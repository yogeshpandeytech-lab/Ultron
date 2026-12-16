import asyncio, json, time, jwt, struct
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request
from fastapi.middleware.cors import CORSMiddleware
SECRET="s"
app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
def tok(uid, typ, ttl): 
    return jwt.encode({"sub":str(uid),"UserId":str(uid),"role":2,"typ":typ,"exp":int(time.time())+ttl}, SECRET, algorithm="HS256")
refreshes=set()
DEBUG={}
TINY="/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////wgALCAABAAEBAREA/8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABPxA="
@app.post("/api/v1/auth/login")
async def login(r: Request):
    b = await r.json()
    if b["password"]!="Passw0rd!": 
        return __import__("fastapi").responses.JSONResponse({"success":False,"message":"Invalid email or password"}, status_code=401)
    rt = tok(7,"refresh",3600); refreshes.add(rt)
    return {"success":True,"message":"ok","access_token":tok(7,"access",3600),"refresh_token":rt,"token_type":"bearer",
            "user":{"id":7,"email":b["email"],"name":"Tester","unique_identity":"u","is_guest":False,"role":4 if b["email"].startswith("admin") else 2}}
@app.post("/api/v1/auth/logout")
async def lo(): return Response(status_code=204)
@app.get("/api/v1/health/live")
async def live(): return {"status":"ok"}
@app.get("/api/v1/chat/history")
async def history(r: Request):
    return {"success":True,"message":"ok","status_code":200,"data":{"total":2,"page":1,"page_size":30,"total_pages":1,"items":[
      {"id":2,"user_id":7,"msg":"Hello from history bot","sender_chatRole_id":3,"receiver_chatRole_id":2,"sended_at":"2026-10-29T10:00:05"},
      {"id":1,"user_id":7,"msg":"Hello from history user","sender_chatRole_id":2,"receiver_chatRole_id":3,"sended_at":"2026-10-29T10:00:00"}]}}
def valid(ws):
    t = ws.query_params.get("access_token")
    try: return jwt.decode(t, SECRET, algorithms=["HS256"])
    except Exception: return None
@app.websocket("/api/v1/chat/ws/messages")
async def chat(ws: WebSocket):
    claims = valid(ws)
    if not claims: await ws.close(code=1008, reason="Invalid token"); return
    await ws.accept()
    try:
        while True:
            p = await ws.receive_json()
            DEBUG["chat_image"] = bool(p.get("image_base64"))
            if str(p["user_id"])!=claims["UserId"]:
                await ws.send_json({"type":"error","success":False,"status":"failed","step":"authorization","message":"User identity does not match","error_code":"USER_ID_MISMATCH"}); continue
            await ws.send_json({"type":"status","success":True,"status":"processing","step":"retrieval","message":"Searching the knowledge base."})
            note = "A payment card or auth code was masked before storage." if any(w in p["query"].lower() for w in ["card", "secret", "otp", "4532"]) else None
            q_clean = p["query"].strip().lower()
            if any(w in q_clean for w in ["yaad rakh", "remember", "note:"]):
                confirm_payload = {
                    "type": "remember",
                    "name": "Mom",
                    "event_type": "birthday",
                    "display_date": "14 March",
                }
                await ws.send_json({
                    "type": "result",
                    "success": True,
                    "status": "completed",
                    "step": "complete",
                    "message": "x",
                    "data": {
                        "query": p["query"],
                        "answer": "Confirm Memory Entry:\n- Contact: Mom\n- Event: Birthday\n- Date: 14 March",
                        "media": {"confirm_card": confirm_payload, "images": [], "videos": []},
                        "masking_note": None,
                    },
                })
            elif q_clean in ("haan", "yes"):
                await ws.send_json({
                    "type": "result",
                    "success": True,
                    "status": "completed",
                    "step": "complete",
                    "message": "x",
                    "data": {
                        "query": p["query"],
                        "answer": "Ho gaya Boss! Memory entry saved.",
                        "media": {"images": [], "videos": []},
                        "masking_note": None,
                    },
                })
            else:
                await ws.send_json({"type":"result","success":True,"status":"completed","step":"complete","message":"x","data":{"query":p["query"],"answer":"Echo: "+p["query"]+"\n```py\nprint(1)\n```\nhttps://example.com/x","media":{"images":[],"videos":[]},"masking_note":note}})
    except WebSocketDisconnect: pass
@app.websocket("/ws/nexus")
async def nexus(ws: WebSocket):
    if not valid(ws): await ws.close(code=1008, reason="Authentication required"); return
    await ws.accept(); await ws.send_json({"type":"nexus.connected"})
    got=0; rec=False
    try:
        while True:
            m = await ws.receive()
            if m["type"]=="websocket.disconnect": break
            if m.get("bytes") is not None: got+=len(m["bytes"]); continue
            d = json.loads(m["text"])
            if d["type"]=="audio.start": got=0; rec=True; await ws.send_json({"type":"nexus.voice.status","status":"listening","message":"Listening..."})
            elif d["type"]=="audio.end":
                await ws.send_json({"type":"nexus.voice.status","status":"processing","message":"t"})
                await ws.send_json({"type":"nexus.voice.transcript","text":f"heard {got>0} bytes, mime ok={d is not None}"})
                await ws.send_json({"type":"nexus.voice.response","text":"voice reply","masking_note":"A payment card or auth code was masked before storage."})
                wav = b"RIFF"+struct.pack("<I",36)+b"WAVEfmt "+struct.pack("<IHHIIHH",16,1,1,8000,16000,2,16)+b"data"+struct.pack("<I",0)
                await ws.send_bytes(wav)
                await ws.send_json({"type":"nexus.voice.status","status":"idle","message":"idle"})
            elif d["type"]=="nexus.task":
                q = d["query"]
                if q == "gui test":
                    await ws.send_json({"type":"nexus.screen.request","request_id":"r1","task_id":"p1"})
                    fr = json.loads((await ws.receive())["text"]); DEBUG["frame"] = {k:v for k,v in fr.items() if k!="image_base64"}
                    await ws.send_json({"type":"task.progress","task_id":"p1","mode":"gui","step":"Click Save","thought":"the save button","progress":50,"banter":"Kaam chal raha hai Boss...","screenshot_base64":TINY,"target_coords":{"x":1550,"y":925,"x_norm":807,"y_norm":856},"grounding":"ui_element","ui_elements_seen":len(fr.get("ui_elements",[]))})
                    await ws.send_json({"type":"nexus.command.requested","command_id":"c1","action":"input.mouse_click","parameters":{"x":1550,"y":925},"requires_screenshot":True})
                    while True:
                        m = json.loads((await ws.receive())["text"])
                        if m["type"]=="nexus.command.result": DEBUG["result"]={"success":m["success"],"n_elements":len((m.get("screenshot") or {}).get("ui_elements",[]))}; break
                    await asyncio.sleep(0.5)
                    await ws.send_json({"type":"nexus.task.completed","plan_id":"p1","summary":"Ho gaya Boss!\n\nGUI done","plan":{"segments":[{"title":"Click Save","status":"completed"}]}})
                elif q == "blocked gui test":
                    await ws.send_json({"type":"nexus.screen.request","request_id":"r_blocked","task_id":"p_blocked"})
                    fr = json.loads((await ws.receive())["text"])
                    DEBUG["blocked_frame"] = {k:v for k,v in fr.items() if k!="image_base64"}
                    DEBUG["blocked_frame_raw"] = fr
                    await ws.send_json({"type":"nexus.command.requested","command_id":"c_shot","action":"system.screenshot","parameters":{},"requires_screenshot":True})
                    while True:
                        m = json.loads((await ws.receive())["text"])
                        if m["type"]=="nexus.command.result":
                            DEBUG["blocked_command_result"] = m
                            break
                    await ws.send_json({"type":"nexus.task.completed","plan_id":"p_blocked","summary":"Blocked test complete"})
                elif q == "close notepad":
                    await ws.send_json({"type":"nexus.task.waiting_confirmation","plan_id":"p2","segment_id":"s1","action":"app.close","parameters":{"app":"notepad"},"risk":"sensitive","message":"needs confirmation"})
                    c = json.loads((await ws.receive())["text"]); DEBUG["confirm"]=c
                    if c.get("approved"):
                        await ws.send_json({"type":"nexus.command.requested","command_id":"c2","action":"app.close","parameters":{"app":"notepad"},"requires_screenshot":False})
                        while json.loads((await ws.receive())["text"])["type"]!="nexus.command.result": pass
                        await ws.send_json({"type":"nexus.task.completed","plan_id":"p2","summary":"Kaam nipat gaya Boss.\n\nClosed notepad"})
                    else:
                        await ws.send_json({"type":"nexus.task.cancelled","plan_id":"p2","message":"Cancelled: you declined app.close."})
                elif q == "clarify me":
                    await ws.send_json({"type":"nexus.task.clarification","plan_id":"p3","question":"Missing info","evaluation":{"missing_parameters":[{"name":"recipient","description":"Who is the recipient?"}]}})
                    c = json.loads((await ws.receive())["text"]); DEBUG["clar"]=c
                    await ws.send_json({"type":"nexus.task.completed","plan_id":"p3","summary":"Lijiye Boss.\n\nSent to "+c["answers"]["recipient"]})
                elif q == "abort test":
                    await ws.send_json({"type":"task.progress","task_id":"p_abort_test","mode":"cmd","step":"Long running step","progress":30,"banter":"Kaam chal raha hai Boss..."})
                    while True:
                        msg = json.loads((await ws.receive())["text"])
                        if msg["type"] == "nexus.task.abort":
                            DEBUG["aborted"] = True
                            await ws.send_json({
                                "type": "nexus.task.cancelled",
                                "plan_id": "p_abort_test",
                                "message": "Task cancelled by user instruction, Boss.",
                                "facts_message": "Cancelled: emergency stop triggered.",
                            })
                            break
                elif q == "error test":
                    await ws.send_json({"type":"nexus.error","error_code":"TEST_ERR","message":"Server rejection test message"})
                else:
                    await ws.send_json({"type":"task.progress","task_id":"p1","step":"Opening app","progress":40})
                    await ws.send_json({"type":"nexus.task.completed","plan_id":"p1","summary":"Ho gaya Boss.\n\nTask finished ok"})
            elif d["type"]=="nexus.heartbeat": await ws.send_json({"type":"nexus.heartbeat.ack"})
    except WebSocketDisconnect: pass

from fastapi import Response
@app.get("/debug")
async def debug(): return DEBUG
@app.get("/api/v1/admin/users")
async def users(): return [{"id":7,"email":"admin@x.com","name":"Admin","unique_identity":"u","is_guest":False,"role":4},{"id":8,"email":"bob@x.com","name":"Bob","unique_identity":"b","is_guest":True,"role":2}]
@app.get("/api/v1/admin/users/{uid}/features")
async def ufeat(uid:int): return {"success":True,"message":"ok","data":[{"feature_name":"nexus.chat","is_active":True},{"feature_name":"nexus.realtime","is_active":False}]}
@app.get("/api/v1/features/getAllfeatures")
async def feats(): return {"success":True,"message":"ok","data":[{"feature_id":1,"feature_name":"nexus.chat","is_active":True}]}
@app.get("/api/v1/documents/collection/{name}/chunks")
async def chunks(name:str): return {"collection_name":name,"total_items":2,"items":[
  {"type":"chunk","doc_id":"doc-1","chunk_id":"c1","chunk_serial_no":1,"text":"Hello chunk text","char_count":16,"word_count":3,"page_start":1,"page_end":1,"is_deleted":False},
  {"type":"chunk","doc_id":"doc-1","chunk_id":"c2","chunk_serial_no":2,"text":"Second chunk","char_count":12,"word_count":2,"page_start":2,"page_end":2,"is_deleted":False}]}
@app.get("/api/v1/email/getClientDetectionEmails")
async def emails(): return {"success":True,"message":"ok","data":{"total":1,"page":1,"page_size":10,"total_pages":1,"items":[{"id":1,"email_text":"Lead body text","user_id":8,"email_to":"sales@x.com","email_from":"bot@x.com","is_review":False,"email_status":"sent","intent":"Website build","created_at":"2026-10-29T10:00:00","created_by":"bot"}]}}
@app.get("/api/v1/client/getClientDetailsByUserIdAndDatetime")
async def client(): return {"success":True,"message":"ok","data":{"id":1,"name":"Acme Corp","contact":"acme@x.com","requirement":"A site","user_id":8,"created_at":"2026-10-29T10:00:00"}}

DEFAULT_PERSONA = {
    "enabled": True,
    "roast_level": 1,
    "opt_in_roast_2_3": False,
    "primary_language": "hinglish",
    "banter_while_working": True,
    "owner_nickname": "Boss",
}
persona_store = dict(DEFAULT_PERSONA)

@app.get("/api/v1/owner/persona")
async def get_persona():
    return persona_store

@app.put("/api/v1/owner/persona")
async def update_persona(r: Request):
    b = await r.json()
    if b.get("roast_level", 0) in (2, 3) and not b.get("opt_in_roast_2_3", False):
        return __import__("fastapi").responses.JSONResponse(
            {"detail": "Roast levels 2 and 3 require opt_in_roast_2_3 to be enabled explicitly."},
            status_code=400,
        )
    persona_store.update(b)
    return {"status": "ok", "settings": persona_store}

@app.post("/api/v1/owner/persona/reset-tone")
async def reset_tone():
    persona_store["roast_level"] = 0
    return {"status": "ok", "roast_level": 0, "message": "Tone reset to serious (roast 0)."}

# Mock Vault & Contacts state
vault_state = {"unlocked": True}
mock_contacts = [
    {
        "id": 1,
        "user_id": 7,
        "name": "Mom",
        "relationship": "Family",
        "primary_email": "mom@family.org",
        "phone": "+1 555-1234",
        "notes": "Loves lavender tea and gardening.",
        "notes_locked": False,
        "last_contact_date": "2026-11-01T10:00:00",
        "created_at": "2026-11-01T10:00:00",
        "updated_at": "2026-11-01T10:00:00",
        "dates": [
            {
                "id": 1,
                "contact_id": 1,
                "date_type": "birthday",
                "date_value": "1970-11-10",
                "label": None,
                "reminder_days_before": 7,
            }
        ],
    }
]

@app.get("/api/v1/owner/status")
async def owner_status():
    return {
        "owner_configured": True,
        "is_unlocked": vault_state["unlocked"],
        "idle_timeout_seconds": 900,
    }

@app.post("/api/v1/owner/unlock")
async def owner_unlock(r: Request):
    b = await r.json()
    if b.get("passphrase") == "WrongPass!":
        return __import__("fastapi").responses.JSONResponse(
            {"detail": "Invalid master passphrase."}, status_code=401
        )
    vault_state["unlocked"] = True
    return {"success": True, "message": "Owner vault unlocked successfully.", "is_unlocked": True}

@app.post("/api/v1/owner/lock")
async def owner_lock():
    vault_state["unlocked"] = False
    return {"success": True, "message": "Owner vault locked successfully.", "is_unlocked": False}

@app.get("/api/v1/contacts")
async def get_contacts(query: str = None):
    res = []
    for c in mock_contacts:
        item = dict(c)
        if not vault_state["unlocked"]:
            item["notes"] = None
            item["notes_locked"] = True
        else:
            item["notes_locked"] = False
        if query:
            q = query.lower()
            if not (q in item["name"].lower() or (item["phone"] and q in item["phone"].lower()) or (item["primary_email"] and q in item["primary_email"].lower())):
                continue
        res.append(item)
    return res

@app.get("/api/v1/contacts/upcoming")
async def upcoming_contacts(days: int = 14):
    return [
        {
            "contact_id": 1,
            "contact_name": "Mom",
            "relationship": "Family",
            "date_type": "birthday",
            "date_value": "1970-11-10",
            "event_date": "2026-11-10",
            "label": None,
            "days_until": 5,
        }
    ]

@app.post("/api/v1/contacts")
async def create_contact_endpoint(r: Request):
    b = await r.json()
    if b.get("notes") and not vault_state["unlocked"]:
        return __import__("fastapi").responses.JSONResponse(
            {"detail": "Memory vault is locked. Unlock the vault to encrypt personal notes."},
            status_code=423,
        )
    new_id = len(mock_contacts) + 1
    new_contact = {
        "id": new_id,
        "user_id": 7,
        "name": b["name"],
        "relationship": b.get("relationship"),
        "primary_email": b.get("primary_email"),
        "phone": b.get("phone"),
        "notes": b.get("notes"),
        "notes_locked": False,
        "last_contact_date": b.get("last_contact_date"),
        "created_at": "2026-11-05T10:00:00",
        "updated_at": "2026-11-05T10:00:00",
        "dates": b.get("dates", []),
    }
    mock_contacts.append(new_contact)
    return new_contact

@app.delete("/api/v1/contacts/{cid}")
async def delete_contact_endpoint(cid: int):
    global mock_contacts
    mock_contacts = [c for c in mock_contacts if c["id"] != cid]
    return {"success": True}


if __name__ == "__main__":

    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)

