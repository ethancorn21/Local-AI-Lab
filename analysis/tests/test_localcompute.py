#!/usr/bin/env python3
"""The local-compute service end to end, no model and no GPU: lcd.py runs with a stub lc-setup that starts stub
OpenAI servers (one per setup) answering with scripted tool calls. Checked: tokens, the GPU hold while the bench
runs, the idle setup, the OpenAI door (plain and streamed) and its switch to another setup and back, chat jobs, a
swarm job with the 27B's check, the implementation agent (a protected test file, finish refused before the tests
pass, the patch), the sandbox (no /home, no /opt, no network), GrokBot's approval rule and the owner's ping, job
privacy, cancel, a setup that stops on its own (held until resume), priority, batching and backfill with the queue's
expected order, a switch's own job going first when high work arrives during it, the image lane on the 5060 Ti (a
stub ComfyUI: started on the first image job and never by a switch, ComfyUI's workflow with the job's settings, the
PNG back, the card given back after idle, cancel interrupts, the image scope), the public swarm page's view (no
text of a job not marked public ever reaches it, public jobs show theirs, hidden callers are left out, sessions end),
and the MCP server over stdio.

Needs bwrap (the AI box has it). usage: python3 analysis/tests/test_localcompute.py [path/to/server/localcompute]
"""
import http.server, io, json, os, socket, subprocess, sys, tarfile, tempfile, threading, time, urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
LC = os.path.realpath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "..", "server", "localcompute"))

STUB = r'''
import http.server, json, re, sys, time
SETUP, PORT = sys.argv[1], int(sys.argv[2])

def calls(*cs):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"id": f"c{i}", "type": "function", "function": {"name": n, "arguments": json.dumps(a)}} for i, (n, a) in enumerate(cs)]}

class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, code, data, ctype="application/json"):
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(data)))
        self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        if self.path == "/health": return self.send(200, b"{}")
        if self.path == "/metrics":
            return self.send(200, b'vllm:cache_config_info{engine="0",kv_cache_size_tokens="400000"} 1.0\n', "text/plain")
        self.send(404, b"{}")
    def do_POST(self):
        b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert b["model"] == SETUP, (b["model"], SETUP)
        if isinstance(b.get("priority"), str):   # lcd takes its own field out before the server sees it
            return self.send(400, b'{"error": "priority"}')
        ms = b["messages"]; turn = 1 + sum(m["role"] == "assistant" for m in ms)
        text = "\n".join(str(m.get("content") or "") for m in ms)
        if b.get("tools") and "one pass of a loop" in ms[0]["content"]:
            n = int(re.search(r"This is pass (\d+) of", text)[1])
            if "LOOPCHECK" in text:   # pass 1 only looks and leaves a note; pass 2 acts on it only if it got it
                if n == 1:
                    msg = calls(("note", {"text": "NOTECANARY look at calc.py next"}), ("finish", {"summary": "looked around"}))
                elif "NOTECANARY" in text and "pass 1: looked around (check failed)" in text:
                    msg = (calls(("edit_file", {"path": "calc.py", "old": "return a - b", "new": "return a + b"}), ("run_tests", {}))
                           if turn == 1 else calls(("finish", {"summary": "fixed add"})))
                else:
                    msg = calls(("finish", {"summary": "lost its notes"}))
            elif "LOOPDONE" in text:
                if n == 1:
                    msg = calls(("write_file", {"path": "progress.txt", "content": "step 1\n"}), ("note", {"text": "step 1 written"}),
                                ("finish", {"summary": "step 1", "done": False}))
                elif "step 1 written" in text and "pass 1: step 1" in text:
                    msg = calls(("edit_file", {"path": "progress.txt", "old": "step 1", "new": "step 2"}),
                                ("finish", {"summary": "step 2", "done": True}))
                else:
                    msg = calls(("finish", {"summary": "lost", "done": False}))
            elif "LOOPSTEER" in text:   # pass 1 takes a moment (the test steers meanwhile); pass 2 says if it was told
                if n == 1:
                    time.sleep(2)
                    msg = calls(("finish", {"summary": "first"}))
                else:
                    msg = calls(("finish", {"summary": "steered" if ms[1]["content"].startswith("From the person running this loop")
                                            and "STEERCANARY" in ms[1]["content"] else "unsteered"}))
            elif "LOOPBUDGET" in text:   # reads until it is told its turns are nearly out, then notes and finishes
                if "Four turns are left in this pass" in text:
                    msg = calls(("note", {"text": "read calc.py"}),
                                ("finish", {"summary": "budget told" if "A pass has 8 turns" in ms[0]["content"] else "no budget"}))
                else:
                    msg = calls(("read_file", {"path": "calc.py"}))
            elif "LOOPMUTE" in text:   # never leaves notes; the second pass says whether it got the fallback ones
                if n == 1:
                    msg = calls(("read_file", {"path": "calc.py"}))
                else:
                    msg = calls(("finish", {"summary": "got its reads" if "Pass 1 ended (max_turns) without notes. It read: calc.py" in text
                                            else "got nothing"}))
            else:
                if "LOOPSLOW" in text:
                    time.sleep(1.5)
                msg = calls(("finish", {"summary": f"pass {n} done"}))
        elif b.get("tools") and "implementation agent" in ms[0]["content"]:
            if "SANDBOXCHECK" in text or "SLOWIMPL" in text:
                if "SLOWIMPL" in text and turn == 1:
                    time.sleep(12)
                msg = calls(("run_tests", {})) if turn == 1 else calls(("finish", {"summary": "checked"}))
            elif turn == 1:
                msg = calls(("read_file", {"path": "calc.py"}))
            elif turn == 2:   # a protected file, and finish before any test passed: both refused
                msg = calls(("write_file", {"path": "tests/test_calc.py", "content": "x"}), ("finish", {"summary": "early"}))
            elif turn == 3:
                msg = calls(("edit_file", {"path": "calc.py", "old": "return a - b", "new": "return a + b"}), ("run_tests", {}))
            else:
                msg = calls(("finish", {"summary": "add fixed"}))
        elif b.get("tools"):   # a scout
            path = text.split("YOUR AREA thoroughly:\n")[1].splitlines()[0].lstrip("- ").split(" lines ")[0]
            msg = (calls(("read_file", {"path": path, "start": 1, "lines": 150})) if turn == 1 else
                   calls(("report", {"path": path, "line": 2, "finding": "wrong operator"}),
                         ("report", {"path": path, "line": 7, "finding": "maybe off by one"}), ("finish", {"summary": "done"})))
        elif "Answer with BUG or NOT A BUG" in text:
            msg = {"role": "assistant", "content": "BUG\nit subtracts" if "at line 2:" in text else "NOT A BUG\nfine"}
        else:
            time.sleep(6 if "SLOWCHAT" in text else 0.2)
            msg = {"role": "assistant", "content": f"echo {SETUP}"}
        if b.get("stream"):
            self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
            for piece in ("echo ", SETUP):
                self.wfile.write(f"data: {json.dumps({'choices': [{'delta': {'content': piece}}]})}\n\n".encode()); self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n"); return
        self.send(200, json.dumps({"choices": [{"message": msg, "finish_reason": "stop"}],
                                   "usage": {"prompt_tokens": 1000 * turn, "completion_tokens": 30}}).encode())

http.server.ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
'''

SETUP_SH = r'''#!/usr/bin/env bash
D=$(dirname "$0")
case $1 in
  start) [ -f "$D/cards-taken" ] && exit 75
         [ -f "$D/no-memory" ] && { rm "$D/no-memory"; echo "torch: CUDA error: out of memory" >&2; exit 1; }
         "$0" stop; [ -f "$D/slow-start" ] && sleep 4
         python3 "$D/stub.py" "$2" "$3" >/dev/null 2>&1 & echo "$! $2" > "$D/running"
         for _ in $(seq 50); do curl -sf "http://127.0.0.1:$3/health" >/dev/null && exit 0; sleep 0.1; done; exit 1 ;;
  stop) [ -f "$D/running" ] && kill "$(cut -d' ' -f1 "$D/running")" 2>/dev/null; rm -f "$D/running"; exit 0 ;;
  running) [ -f "$D/running" ] && kill -0 "$(cut -d' ' -f1 "$D/running")" 2>/dev/null && cut -d' ' -f2 "$D/running"; exit 0 ;;
  gpu-busy) if [ "${2:-}" = qwen4 ]; then [ -f "$D/gpu-busy-3090" ]; else [ -f "$D/gpu-busy" ] || [ -f "$D/gpu-busy-3090" ]; fi ;;
  gpu-wanted) [ -f "$D/gpu-wanted" ] ;;
esac
'''

COMFY = r'''
import base64, http.server, json, os, sys, time, urllib.parse
D, PORT = sys.argv[1], int(sys.argv[2])
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGD4DwABBAEAwS2OUAAAAABJRU5ErkJggg==")
jobs = {}

class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, code, data, ctype="application/json"):
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(data)))
        self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/system_stats":
            return self.send(200, b"{}")
        if u.path.startswith("/history/"):
            pid = u.path.split("/")[2]
            t = jobs.get(pid)
            if t is None or time.time() - t < 0.5 or os.path.exists(os.path.join(D, "comfy-slow")):
                return self.send(200, b"{}")
            return self.send(200, json.dumps({pid: {"status": {"status_str": "success", "completed": True}, "outputs": {
                "9": {"images": [{"filename": f"{pid}.png", "subfolder": "", "type": "output"}]}}}}).encode())
        if u.path == "/view":
            return self.send(200, PNG, "image/png")
        self.send(404, b"{}")
    def do_POST(self):
        b = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if self.path == "/prompt":
            pid = f"p{len(jobs) + 1}"; jobs[pid] = time.time()
            open(os.path.join(D, "prompts.jsonl"), "a").write(json.dumps(b) + "\n")
            return self.send(200, json.dumps({"prompt_id": pid, "number": len(jobs)}).encode())
        if self.path == "/interrupt":
            open(os.path.join(D, "image-events"), "a").write("interrupt\n")
            return self.send(200, b"{}")
        self.send(404, b"{}")

http.server.ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
'''

IMAGE_SH = r'''#!/usr/bin/env bash
D=$(dirname "$0")
case $1 in
  start) echo start >> "$D/image-events"
         python3 "$D/comfy.py" "$D" "$2" >/dev/null 2>&1 & echo $! > "$D/image-running"
         for _ in $(seq 50); do curl -sf "http://127.0.0.1:$2/system_stats" >/dev/null && exit 0; sleep 0.1; done; exit 1 ;;
  stop) echo stop >> "$D/image-events"
        [ -f "$D/image-running" ] && kill "$(cat "$D/image-running")" 2>/dev/null; rm -f "$D/image-running"; exit 0 ;;
  running) [ -f "$D/image-running" ] && kill -0 "$(cat "$D/image-running")" 2>/dev/null && echo image; exit 0 ;;
esac
'''


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def targz(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for name, text in files.items():
            data = text.encode(); ti = tarfile.TarInfo(name); ti.size = len(data); t.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def main():
    ok, failed = 0, []

    def check(cond, what):
        nonlocal ok
        print(("ok   " if cond else "FAIL ") + what, flush=True)
        if cond:
            ok += 1
        else:
            failed.append(what)

    with tempfile.TemporaryDirectory() as d:
        stubd = os.path.join(d, "stub"); os.makedirs(stubd)
        open(os.path.join(stubd, "stub.py"), "w").write(STUB)
        setup = os.path.join(stubd, "lc-setup"); open(setup, "w").write(SETUP_SH); os.chmod(setup, 0o755)
        open(os.path.join(stubd, "comfy.py"), "w").write(COMFY)
        image_sh = os.path.join(stubd, "lc-image"); open(image_sh, "w").write(IMAGE_SH); os.chmod(image_sh, 0o755)
        open(os.path.join(stubd, "gpu-busy"), "w").close()
        port, pings = free_port(), os.path.join(d, "pings")
        ports = {s: free_port() for s in ("main", "swarm", "big", "uncensored", "qwen4")}
        env = {**os.environ, "LC_STATE": os.path.join(d, "state"), "LC_TOKENS": os.path.join(d, "tokens.json"),
               "LC_SETUP": setup, "GPU_ROOT": d, "LC_PORTS": str(port), "LC_SETUP_PORTS": ",".join(f"{k}={v}" for k, v in ports.items()),
               "LC_CHECK_EVERY": "1", "LC_IDLE_RETURN": "3", "LC_MAX_WAIT": "60", "LC_LINGER": "6", "LC_PING": f"tee -a {pings}",
               "LC_SANDBOX_SCOPE": os.environ.get("LC_SANDBOX_SCOPE", "0"), "LC_VIEW_GAP": "3", "LC_VIEW_LINGER": "4",
               "LC_IMAGE": image_sh, "LC_IMAGE_PORT": str(free_port()), "LC_IMAGE_IDLE": "3"}
        lcd = os.path.join(LC, "lcd.py")
        tok = {n: subprocess.run([sys.executable, lcd, "token", "add", n, *extra], env=env, capture_output=True, text=True,
                                 check=True).stdout.strip()
               for n, extra in (("claude", ["--high", "--public", "--show-as", "Claude"]),
                                ("grok", ["--approve", "swarm,implement"]), ("owner", ["--admin"]), ("feed", ["--scopes", "view"]),
                                ("textonly", ["--scopes", "chat,swarm,implement"]), ("webchat", ["--scopes", "chat"]))}
        subprocess.run([sys.executable, lcd, "token", "set", "webchat", "--high", "--door-high"], env=env, check=True)
        proc = subprocess.Popen([sys.executable, lcd, "serve"], env=env, stderr=open(os.path.join(d, "lcd.log"), "w"))
        base = f"http://127.0.0.1:{port}"

        def call(method, path, body=None, who="claude", raw=None, timeout=60, headers=None):
            data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
            h = {"Content-Type": "application/json", **(headers or {})}
            if who:
                h["Authorization"] = f"Bearer {tok.get(who, who)}"
            req = urllib.request.Request(base + path, data=data, method=method, headers=h)
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    body = r.read()
                    return r.status, (json.loads(body) if body.startswith(b"{") else body.decode())
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read() or b"{}")

        def until(cond, secs=20):
            end = time.time() + secs
            while time.time() < end:
                try:
                    if cond():
                        return True
                except Exception:
                    pass
                time.sleep(0.2)
            return False

        def status():
            return call("GET", "/status")[1]

        seen, frames, stop_poll = [], [], threading.Event()

        def poll():
            since = pv = 0
            while not stop_poll.is_set():
                try:
                    req = urllib.request.Request(f"{base}/view?since={since}&pv={pv}", headers={"Authorization": f"Bearer {tok['feed']}"})
                    raw = urllib.request.urlopen(req, timeout=10).read().decode()
                    fr = json.loads(raw); since, pv = fr["seq"], fr["pv"]
                    seen.append(raw); frames.append(fr)
                except Exception:
                    pass
                time.sleep(0.25)

        def events(**match):
            return [e for fr in frames for e in fr["events"] if all(e.get(k) == v for k, v in match.items())]

        try:
            check(until(lambda: call("GET", "/health", who=None)[0] == 200), "the daemon answers /health without a token")
            threading.Thread(target=poll, daemon=True).start()
            check(call("GET", "/status", who=None)[0] == 401 and call("GET", "/status", who="lc_wrong")[0] == 401,
                  "no token or a wrong one: 401")
            time.sleep(2.5)
            st = status()
            check(st["loaded"] is None and st["gpu_busy_with_bench"], f"while the bench holds the GPUs nothing loads: {st['loaded']}")
            os.remove(os.path.join(stubd, "gpu-busy"))
            check(until(lambda: status()["loaded"] == "main"), "once the bench is gone, the idle setup (main) loads")

            code, r = call("POST", "/v1/chat/completions", {"model": "gpt-4", "messages": [{"role": "user", "content": "hi"}]})
            check(code == 200 and r["choices"][0]["message"]["content"] == "echo main", f"OpenAI door, unknown model -> main: {code}")
            code, r = call("POST", "/v1/chat/completions", {"model": "main", "stream": True, "messages": [{"role": "user", "content": "hi"}]})
            check(code == 200 and "data: [DONE]" in r and '"echo "' in r, "a streamed answer passes through")
            code, r = call("POST", "/v1/chat/completions", {"model": "big", "messages": [{"role": "user", "content": "hi"}]})
            check(code == 200 and r["choices"][0]["message"]["content"] == "echo big", "model big: the service switches to big and answers")
            check(until(lambda: status()["loaded"] == "main", 15), "idle on big past LC_IDLE_RETURN: back to main")
            code, r = call("GET", "/v1/models")
            check([m["id"] for m in r["data"]] == ["main", "swarm", "big", "uncensored", "qwen4"], "models list the setups")

            def flag(name, on):
                path = os.path.join(stubd, name)
                open(path, "w").close() if on else os.remove(path)

            def chat_for_main():
                got = {}
                th = threading.Thread(target=lambda: got.update(r=call("POST", "/v1/chat/completions", {
                    "model": "main", "messages": [{"role": "user", "content": "hi"}]})))
                th.start()
                return th, got

            flag("gpu-wanted", True)
            check(until(lambda: status()["loaded"] is None, 15) and not status()["held"],
                  "a GPU job waits for the 3090s and main is idle: main is stopped, the service is not held")
            time.sleep(3)
            check(status()["loaded"] is None, "while that job still waits the idle setup does not come back")
            flag("gpu-busy", True); flag("gpu-wanted", False)
            th, got = chat_for_main()
            time.sleep(3)
            check(th.is_alive() and status()["loaded"] is None, "a chat for main waits while a GPU job holds a 3090")
            code, r = call("POST", "/v1/chat/completions", {"model": "qwen4", "messages": [{"role": "user", "content": "hi"}]})
            check(code == 200 and r["choices"][0]["message"]["content"] == "echo qwen4" and th.is_alive(),
                  "a job on the 3090 Ti alone: qwen4 (the 3090 alone) loads and answers while main's chat still waits")
            flag("gpu-busy", False)
            th.join(30)
            check(got.get("r", (0,))[0] == 200 and status()["loaded"] == "main", "the job ends: main loads and the chat is answered")
            flag("gpu-busy-3090", True)
            time.sleep(1.5)
            q4 = {}
            th = threading.Thread(target=lambda: q4.update(r=call("POST", "/v1/chat/completions", {
                "model": "qwen4", "messages": [{"role": "user", "content": "hi"}]})))
            th.start()
            time.sleep(4)
            check(th.is_alive() and status()["loaded"] == "main", "a job on the 3090: a chat for qwen4 waits too")
            flag("gpu-busy-3090", False)
            th.join(30)
            check(q4.get("r", (0,))[0] == 200 and status()["loaded"] == "qwen4", "that job ends: qwen4 loads and answers")
            check(until(lambda: status()["loaded"] == "main", 20), "idle on qwen4 past LC_IDLE_RETURN: back to main")
            flag("gpu-wanted", True)
            until(lambda: status()["loaded"] is None, 15)
            flag("cards-taken", True); flag("gpu-wanted", False)
            th, got = chat_for_main()
            time.sleep(4)
            check(th.is_alive() and not status()["held"] and not os.path.exists(pings),
                  "a job took a 3090 just before the load: the load is put off, with no hold and no ping")
            flag("cards-taken", False)
            th.join(30)
            check(got.get("r", (0,))[0] == 200, "and main loads once the card is back")

            slow = {}
            th = threading.Thread(target=lambda: slow.update(r=call("POST", "/v1/chat/completions", {
                "model": "main", "messages": [{"role": "user", "content": "SLOWCHAT"}]})))
            th.start(); time.sleep(1)
            t0 = time.time()
            code, r = call("POST", "/v1/chat/completions", {"model": "uncensored", "messages": [{"role": "user", "content": "hi"}]},
                           who="webchat")
            waited = time.time() - t0
            check(code == 200 and r["choices"][0]["message"]["content"] == "echo uncensored" and waited < 30,
                  f"a door_high chat drains main at once (not after LC_MAX_WAIT 60 s): {waited:.1f} s")
            th.join()
            check(slow["r"][0] == 200 and slow["r"][1]["choices"][0]["message"]["content"] == "echo main",
                  "the main chat running when it came finishes on main")
            t0 = time.time()
            code, r = call("POST", "/v1/chat/completions", {"model": "main", "messages": [{"role": "user", "content": "hi"}]})
            waited = time.time() - t0
            check(code == 200 and r["choices"][0]["message"]["content"] == "echo main" and 4 <= waited < 30,
                  f"main work right after waits out the linger (6 s), then main comes back: {waited:.1f} s")

            code, j = call("POST", "/jobs", {"kind": "chat", "messages": [{"role": "user", "content": "hello"}], "thinking": False})
            code, j = call("GET", f"/jobs/{j['id']}?wait=20")
            check(j["state"] == "done" and j["result"]["content"] == "echo main", f"a chat job: {j['state']}")

            proj = {"pkg/a.py": "".join(f"x{i} = {i}\n" for i in range(30)), "pkg/b.py": "".join(f"y{i} = {i}\n" for i in range(30)),
                    "README.md": "not python\n"}
            code, up = call("POST", "/uploads", raw=targz(proj))
            check(code == 200 and up["files"] == 3, f"an upload: {up}")
            code, j = call("POST", "/jobs", {"kind": "swarm", "upload": up["upload"], "areas": 2, "verify": True})
            check(code == 200 and j["state"] == "queued", "a swarm job with the check queues")
            code, j = call("GET", f"/jobs/{j['id']}?wait=60", timeout=90)
            r = j.get("result") or {}
            check(j["state"] == "done" and r.get("verified") is True and r.get("areas") == 2 and r.get("files") == 2,
                  f"the swarm ran on swarm, then main checked it: {j['state']} {j.get('error')}")
            fs = r.get("findings", [])
            check(len(fs) == 4 and r.get("kept") == 2 and all(f["verdict"] == ("yes" if f["line"] == 2 else "no") for f in fs),
                  f"findings clustered and judged: {[(f['path'], f['line'], f.get('verdict')) for f in fs]}")
            code, tr = call("GET", f"/jobs/{j['id']}/agents")
            evs = tr.get("events", []) if code == 200 else []
            check(any(e["ev"] == "start" and e["role"] == "scout" and any("pkg/" in a for a in e.get("area") or []) for e in evs)
                  and any(e["ev"] == "read" and e.get("path") in ("pkg/a.py", "pkg/b.py") and e.get("end") for e in evs)
                  and any(e["ev"] == "report" and e.get("finding") == "wrong operator" for e in evs),
                  f"its caller reads its own agents at work: areas, real paths, findings ({[e['ev'] for e in evs][:12]})")
            check(sorted(e["verdict"] for e in evs if e["ev"] == "check") == ["no", "no", "yes", "yes"]
                  and any(e["ev"] == "check" and "subtracts" in (e.get("why") or "") for e in evs),
                  "and the 27B's checks with their reasons (the check job's events come with its swarm's)")
            code, again = call("GET", f"/jobs/{j['id']}/agents?since={tr.get('seq', 0)}")
            check(code == 200 and again["events"] == [] and again["seq"] == tr.get("seq"), "since: only what is new")
            check(call("GET", f"/jobs/{j['id']}/agents", who="owner")[0] == 404 and call("GET", f"/jobs/{j['id']}/agents", who="grok")[0] == 404,
                  "nobody else reads them, not even the owner's admin token")
            sw = [(s["from"], s["to"]) for s in status()["switches"]]
            check(("main", "swarm") in sw and ("swarm", "main") in sw, f"switches main -> swarm -> main: {sw}")
            time.sleep(0.6)
            check(call("GET", "/view")[0] == 403 and call("GET", "/view", who="owner")[0] == 200,
                  "the view: Claude's token may not read it, the owner's may")
            reads = events(ev="read")
            check(reads and all(e["job"].startswith("swarm ") and e["ln"] and "text" not in e
                                and e["path"].startswith(e["job"] + "/d01/f") for e in reads),
                  f"the page sees the scouts read line ranges of numbered files, no text: {reads[:1]}")
            checks = events(ev="check")
            check(sorted(e["verdict"] for e in checks) == ["no", "no", "yes", "yes"] and not any("text" in e for e in checks),
                  f"and the 27B's verdicts without its reasons: {[e.get('verdict') for e in checks]}")
            check(any(fr["snap"]["lab"]["jobs"].get(reads[0]["job"], {}).get("caller") == "Claude" for fr in frames),
                  "a job goes by its caller's shown name (token --show-as)")
            code, up2 = call("POST", "/uploads", raw=targz(proj))
            code, j2 = call("POST", "/jobs", {"kind": "swarm", "upload": up2["upload"], "glob": "*.md"})
            code, j2 = call("GET", f"/jobs/{j2['id']}?wait=60", timeout=90)
            check(j2["state"] == "done" and j2["result"]["files"] == 1 and j2["result"]["areas"] == 1, "glob picks the files: one .md area")

            msg0 = [{"role": "user", "content": "x"}]
            calc = {"calc.py": "def add(a, b):\n    return a - b\n",
                    "tests/test_calc.py": "import sys, unittest\nsys.path.insert(0, '.')\nfrom calc import add\n\n"
                                          "class T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n"}
            code, up = call("POST", "/uploads", raw=targz(calc))
            code, j = call("POST", "/jobs", {"kind": "implement", "upload": up["upload"], "spec": "add must add",
                                             "test_command": "python3 -m unittest discover -s tests -q"})
            code, j = call("GET", f"/jobs/{j['id']}?wait=60", timeout=90)
            r = j.get("result") or {}
            check(j["state"] == "done" and r.get("passed"), f"the implementation agent's tests pass: {j['state']} {j.get('error')} {r.get('attempts')}")
            patch = r.get("patch", "")
            check("+    return a + b" in patch and "-    return a - b" in patch and "test_calc" not in patch,
                  "the patch fixes calc.py and leaves the protected test alone")
            check(r.get("summary") == "add fixed", "finish before a passing run was refused; the later finish ends it")
            with tempfile.TemporaryDirectory() as g:
                for n, t in calc.items():
                    os.makedirs(os.path.dirname(os.path.join(g, n)) or g, exist_ok=True); open(os.path.join(g, n), "w").write(t)
                pf = os.path.join(g, "p.patch"); open(pf, "w").write(patch)
                ap = subprocess.run(["patch", "-p1", "-d", g, "-i", pf], capture_output=True, text=True)
                check(ap.returncode == 0 and "a + b" in open(os.path.join(g, "calc.py")).read(), "patch -p1 applies it")
            time.sleep(0.6)
            ed, ts = events(ev="edit"), events(ev="test")
            check(ed and all("text" not in e and e["plus"] == 1 and e["minus"] == 1 for e in ed) and ts and ts[-1]["ok"]
                  and events(ev="end", end="pass"), f"the page sees the attempt edit (+1 -1, no text) and pass its tests: {ed} {ts[-1:]}")

            code, up = call("POST", "/uploads", raw=targz(calc))
            check(call("POST", "/jobs", {"kind": "loop", "upload": up["upload"], "goal": "x", "until": "check"})[0] == 400
                  and call("POST", "/jobs", {"kind": "loop", "upload": up["upload"], "goal": ""})[0] == 400,
                  "a loop needs a goal, and a check to run until it passes")
            code, lj = call("POST", "/jobs", {"kind": "loop", "upload": up["upload"], "goal": "LOOPCHECK make add add",
                                              "check": "python3 -m unittest discover -s tests -q"})
            code, lj = call("GET", f"/jobs/{lj['id']}?wait=90", timeout=120)
            r = lj.get("result") or {}
            hist = r.get("history") or []
            check(lj["state"] == "done" and r.get("reason") == "met" and r.get("passes") == 2
                  and [h["check"] for h in hist] == [False, True] and hist[1]["summary"] == "fixed add",
                  f"until check: the second pass, given the first's notes and summary, fixes it and the check passes: {lj['state']} {r.get('reason')} {[(h['summary'], h['check']) for h in hist]}")
            check("+    return a + b" in r.get("patch", "") and "test_calc" not in r.get("patch", ""),
                  "its patch carries every pass's changes, the check's tests untouched")
            code, tr = call("GET", f"/jobs/{lj['id']}/agents")
            evs = tr.get("events", [])
            check(sorted({e["agent"] for e in evs if e["role"] == "pass"}) == ["p1", "p2"]
                  and any(e["ev"] == "note" and "NOTECANARY" in e.get("text", "") for e in evs)
                  and any(e["ev"] == "finish" and e.get("summary") == "fixed add" for e in evs),
                  "its caller sees each pass at work, with its notes and summary")
            code, ld = call("POST", "/uploads", raw=targz(calc))
            code, ld = call("POST", "/jobs", {"kind": "loop", "upload": ld["upload"], "goal": "LOOPDONE two steps"})
            code, ld = call("GET", f"/jobs/{ld['id']}?wait=90", timeout=120)
            r = ld.get("result") or {}
            check(ld["state"] == "done" and r.get("reason") == "met" and r.get("passes") == 2 and "+step 2" in r.get("patch", ""),
                  f"until done: it stops when a pass says the goal is met, building on the pass before: {r.get('reason')} {r.get('passes')}")
            code, ln = call("POST", "/uploads", raw=targz(calc))
            code, ln = call("POST", "/jobs", {"kind": "loop", "upload": ln["upload"], "goal": "LOOPNEVER", "until": "never", "passes": 3})
            code, ln = call("GET", f"/jobs/{ln['id']}?wait=90", timeout=120)
            r = ln.get("result") or {}
            check(ln["state"] == "done" and r.get("reason") == "passes" and [h["summary"] for h in r.get("history", [])] == [
                "pass 1 done", "pass 2 done", "pass 3 done"], f"until never: it goes on to its passes: {r.get('reason')} {r.get('passes')}")
            code, ls = call("POST", "/uploads", raw=targz(calc))
            code, ls = call("POST", "/jobs", {"kind": "loop", "upload": ls["upload"], "goal": "LOOPSLOW", "until": "never", "passes": 500})
            check(until(lambda: (call("GET", f"/jobs/{ls['id']}")[1].get("progress") or "").startswith("pass 2 of 500"), 30),
                  "a loop says how far it is")
            call("POST", f"/jobs/{ls['id']}/cancel")
            code, ls = call("GET", f"/jobs/{ls['id']}?wait=30", timeout=45)
            r = ls.get("result") or {}
            check(ls["state"] == "cancelled" and r.get("reason") == "cancelled" and r.get("passes", 0) >= 2,
                  f"cancelled, it ends with what it has made: {ls['state']} {r.get('reason')} {r.get('passes')}")
            code, gu = call("POST", "/uploads", raw=targz(calc), who="grok")
            code, gl = call("POST", "/jobs", {"kind": "loop", "upload": gu["upload"], "goal": "x"}, who="grok")
            check(code == 200 and gl["state"] == "awaiting_approval", f"GrokBot's loop waits for approval, as its implement jobs do: {gl.get('state')}")
            call("POST", f"/jobs/{gl['id']}/cancel", who="grok")
            code, lb = call("POST", "/uploads", raw=targz(calc))
            code, lb = call("POST", "/jobs", {"kind": "loop", "upload": lb["upload"], "goal": "LOOPBUDGET", "passes": 1, "max_turns": 8})
            code, lb = call("GET", f"/jobs/{lb['id']}?wait=60", timeout=90)
            h = (lb.get("result") or {}).get("history") or [{}]
            check(h[0].get("end") == "finish" and h[0].get("summary") == "budget told" and h[0].get("turns") == 5,
                  f"a pass is told its turns, and four before its last to note and finish: {h[0]}")
            code, lm = call("POST", "/uploads", raw=targz(calc))
            code, lm = call("POST", "/jobs", {"kind": "loop", "upload": lm["upload"], "goal": "LOOPMUTE", "until": "never",
                                              "passes": 2, "max_turns": 6})
            code, lm = call("GET", f"/jobs/{lm['id']}?wait=60", timeout=90)
            h = (lm.get("result") or {}).get("history") or [{}, {}]
            check(h[0].get("end") == "max_turns" and h[1].get("summary") == "got its reads",
                  f"a pass that leaves no notes still tells the next what it read: {[(x.get('end'), x.get('summary')) for x in h]}")
            code, lt = call("POST", "/uploads", raw=targz(calc))
            code, lt = call("POST", "/jobs", {"kind": "loop", "upload": lt["upload"], "goal": "LOOPSTEER", "until": "never", "passes": 2})
            until(lambda: call("GET", f"/jobs/{lt['id']}")[1]["state"] == "running", 20)
            st1 = call("POST", f"/jobs/{lt['id']}/steer", {"text": "STEERCANARY put it back"})
            check(st1[0] == 200 and call("POST", f"/jobs/{lt['id']}/steer", {"text": "x"}, who="grok")[0] == 404
                  and call("POST", f"/jobs/{lt['id']}/steer", {"text": ""})[0] == 400,
                  f"its caller steers a running loop (nobody else, and not with nothing): {st1}")
            code, lt = call("GET", f"/jobs/{lt['id']}?wait=60", timeout=90)
            h = (lt.get("result") or {}).get("history") or [{}, {}]
            check([x.get("summary") for x in h] == ["first", "steered"], f"the next pass is told it first: {[x.get('summary') for x in h]}")
            check(call("POST", f"/jobs/{lt['id']}/steer", {"text": "late"})[0] == 409, "a loop that has ended cannot be steered")
            time.sleep(0.6)
            check(not any("NOTECANARY" in raw or "STEERCANARY" in raw for raw in seen), "a loop's notes and steering never reach the view")

            sbx = f"test ! -e /home && test ! -e /opt && ! (exec 3<>/dev/tcp/127.0.0.1/{port}) 2>/dev/null && touch made.txt"
            code, up = call("POST", "/uploads", raw=targz({"f.txt": "x\n"}))
            code, j = call("POST", "/jobs", {"kind": "implement", "upload": up["upload"], "spec": "SANDBOXCHECK", "test_command": sbx})
            code, j = call("GET", f"/jobs/{j['id']}?wait=60", timeout=90)
            check(j["state"] == "done" and j["result"]["passed"],
                  f"the tests' sandbox has no /home, no /opt and no network: {(j.get('result') or {}).get('test_output', '')[-300:]}")

            pub = {"lib/pub.py": "".join(f"PUBLICTEXT_{i} = {i}\n" for i in range(20)),
                   "lib/some_long_folder_name_here/and_a_long_module_name.py": "z = 1\n"}
            code, up = call("POST", "/uploads", raw=targz(pub))
            code, pj = call("POST", "/jobs", {"kind": "swarm", "upload": up["upload"], "public": True, "label": "demo/lib"})
            code, pj = call("GET", f"/jobs/{pj['id']}?wait=60", timeout=90)
            time.sleep(0.6)
            pr = events(ev="read", job="demo")
            check(pj["state"] == "done" and pr and pr[0]["path"] == "demo/lib/pub.py" and "PUBLICTEXT_0 = 0" in pr[0]["text"]
                  and any(e.get("text") == "wrong operator" for e in events(ev="report", job="demo"))
                  and any(fr["snap"]["lab"]["jobs"].get("demo", {}).get("label") == "demo/lib" for fr in frames)
                  and any("demo/lib/some_long_folder_name_here/and_a_long_module_name.py" in fr["snap"]["files"] for fr in frames),
                  f"a public job shows its paths, the lines read and the findings: {pr[:1]}")
            sec = {"secret/canary_name.py": "".join(f"SHAPECANARY_{i} = {i}\n" for i in range(20))}
            code, up = call("POST", "/uploads", raw=targz(sec))
            code, sj = call("POST", "/jobs", {"kind": "swarm", "upload": up["upload"], "brief": "BRIEFCANARY"})
            code, sj = call("GET", f"/jobs/{sj['id']}?wait=60", timeout=90)
            code, up = call("POST", "/uploads", who="grok", raw=targz(proj))
            check(call("POST", "/jobs", {"kind": "swarm", "upload": up["upload"], "public": True}, who="grok")[0] == 403,
                  "GrokBot's token may not mark work public")
            check(all(call("POST", p_, b_, who="feed")[0] == 403 for p_, b_ in (
                ("/v1/chat/completions", {"messages": msg0}), ("/jobs", {"kind": "chat", "messages": msg0}), ("/uploads", {}))),
                "the feeder's token (view scope) may not chat, start jobs or upload")
            subprocess.run([sys.executable, lcd, "token", "set", "grok", "--visibility", "hidden"], env=env, check=True)
            mark = len(frames)
            code, hj = call("POST", "/jobs", {"kind": "chat", "messages": [{"role": "user", "content": "HIDDENCANARY"}]}, who="grok")
            code, hj = call("GET", f"/jobs/{hj['id']}?wait=30", who="grok")
            code, hs = call("POST", "/jobs", {"kind": "swarm", "upload": up["upload"]}, who="grok")
            time.sleep(0.8)
            q = frames[-1]["snap"]["lab"]["queue"]
            check(hj["state"] == "done" and not [e for fr in frames[mark:] for e in fr["events"] if e["job"].startswith("chat ")]
                  and any(r["kind"] == "private" and r["state"] == "awaiting_approval" and "job" not in r and "caller" not in r
                          for r in q), f"a hidden caller's jobs never show; in the queue only as a private job: {q}")
            call("POST", f"/jobs/{hs['id']}/cancel", who="grok")
            subprocess.run([sys.executable, lcd, "token", "set", "grok", "--visibility", "shape"], env=env, check=True)
            code, up = call("POST", "/uploads", who="grok", raw=targz(proj))
            code, g = call("POST", "/jobs", {"kind": "swarm", "upload": up["upload"]}, who="grok")
            check(code == 200 and g["state"] == "awaiting_approval", f"GrokBot's swarm job waits for approval: {g.get('state')}")
            check(until(lambda: g["id"] in open(pings).read(), 5), "the owner's phone gets the request with its id")
            check(call("GET", f"/jobs/{g['id']}")[0] == 404, "Claude cannot see GrokBot's job")
            check(call("POST", f"/jobs/{g['id']}/approve", who="grok")[0] == 403, "GrokBot cannot approve its own job")
            code, a = call("POST", f"/jobs/{g['id']}/approve", who="owner")
            check(code == 200 and a["state"] == "queued", "the owner approves it")
            code, g = call("GET", f"/jobs/{g['id']}?wait=60", who="grok", timeout=90)
            check(g["state"] == "done", f"the approved job runs: {g['state']}")
            code, gc = call("POST", "/jobs", {"kind": "chat", "messages": [{"role": "user", "content": "x"}]}, who="grok")
            code, gc = call("GET", f"/jobs/{gc['id']}?wait=30", who="grok")
            check(gc["state"] == "done", "GrokBot's chat needs no approval")
            code, h = call("POST", "/jobs", {"kind": "implement", "upload": up["upload"], "spec": "s", "test_command": "true"}, who="grok")
            code, h = call("POST", f"/jobs/{h['id']}/cancel", who="grok")
            check(h["state"] == "cancelled", "a held job can be cancelled")
            check(call("POST", "/jobs", {"kind": "swarm", "upload": up["upload"]})[0] == 403, "an upload is its owner's only")

            check(until(lambda: status()["loaded"] == "main", 20), "back on main")
            subprocess.run(["bash", "-c", f"kill $(cut -d' ' -f1 {stubd}/running)"])
            check(until(lambda: status()["held"], 10), "a setup that stops on its own (the thermal guard): held")
            check(until(lambda: "stopped without the service" in open(pings).read(), 5), "and the owner is told")
            code, r = call("POST", "/v1/chat/completions", {"model": "main", "messages": [{"role": "user", "content": "hi"}]})
            check(code == 503, f"while held, chat gets 503: {code}")
            check(call("POST", "/admin/resume", {})[0] == 403, "only an admin resumes")
            call("POST", "/admin/resume", {}, who="owner")
            check(until(lambda: status()["loaded"] == "main"), "after resume, main loads again")

            msg = [{"role": "user", "content": "x"}]
            code, r = call("POST", "/jobs", {"kind": "chat", "priority": "high", "messages": msg}, who="grok")
            check(code == 403, f"a token not marked high cannot queue high work: {code}")
            code, r = call("POST", "/v1/chat/completions", {"model": "main", "messages": msg}, who="grok", headers={"X-Priority": "high"})
            check(code == 403, f"nor send a high door chat: {code}")
            subprocess.run([sys.executable, lcd, "token", "set", "grok", "--high"], env=env, check=True)
            code, r = call("POST", "/v1/chat/completions", {"model": "main", "messages": msg}, who="grok", headers={"X-Priority": "high"})
            subprocess.run([sys.executable, lcd, "token", "set", "grok", "--no-high"], env=env, check=True)
            code2, r = call("POST", "/v1/chat/completions", {"model": "main", "messages": msg}, who="grok", headers={"X-Priority": "high"})
            check(code == 200 and code2 == 403, f"token set grants and takes back high, the secret kept: {code} {code2}")
            code, r = call("POST", "/v1/chat/completions", {"model": "main", "priority": "high", "messages": msg})
            check(code == 200 and r["choices"][0]["message"]["content"] == "echo main",
                  f"Claude's token sends a high door chat; the field never reaches the server: {code}")
            code, upi = call("POST", "/uploads", raw=targz({"f.txt": "x\n"}))
            code, i1 = call("POST", "/jobs", {"kind": "implement", "upload": upi["upload"], "spec": "SLOWIMPL", "test_command": "true"})
            check(until(lambda: call("GET", f"/jobs/{i1['id']}")[1]["state"] == "running", 5), "a slow implement job runs on main")
            code, up3 = call("POST", "/uploads", raw=targz(proj))
            code, sn = call("POST", "/jobs", {"kind": "swarm", "upload": up3["upload"], "areas": 1})
            code, c1 = call("POST", "/jobs", {"kind": "chat", "messages": msg, "thinking": False})
            code, c1 = call("GET", f"/jobs/{c1['id']}?wait=10")
            st = status()
            check(c1["state"] == "done" and st["loaded"] == "main" and not st["draining"],
                  "batching: swarm work waiting (under MAX_WAIT) does not stop main taking its own")
            code, bh = call("POST", "/jobs", {"kind": "chat", "setup": "big", "priority": "high", "messages": msg, "thinking": False})
            check(code == 200 and bh["priority"] == "high", "Claude queues high work for big")
            check(until(lambda: status()["draining_for_high"], 5), "high work for another setup: main drains at once, not after MAX_WAIT")
            code, c2 = call("POST", "/jobs", {"kind": "chat", "messages": msg, "thinking": False})
            code, c2 = call("GET", f"/jobs/{c2['id']}?wait=10")
            check(c2["state"] == "done", f"backfill: a short chat job still runs while the slow job holds main: {c2['state']}")
            code, r = call("POST", "/v1/chat/completions", {"model": "main", "messages": msg}, timeout=10)
            check(code == 200, f"backfill: a door chat to main too: {code}")
            code, i2 = call("POST", "/jobs", {"kind": "implement", "upload": upi["upload"], "spec": "SANDBOXCHECK", "test_command": "true"})
            code, n1 = call("POST", "/jobs", {"kind": "chat", "setup": "swarm", "messages": msg, "thinking": False})
            code, h1 = call("POST", "/jobs", {"kind": "chat", "setup": "swarm", "priority": "high", "messages": msg, "thinking": False})
            time.sleep(1.5)
            q = {r.get("id"): r for r in status()["queue"]}
            check(q[i2["id"]]["state"] == "queued", "no backfill for an implement job, expected to outlast the slow one")
            check(q[h1["id"]]["position"] == 1 and q[sn["id"]]["position"] == 2 and q[n1["id"]]["position"] == 3,
                  "in a setup's line high work goes first: swarm's high chat ahead of its older swarm job")
            check(q[bh["id"]]["starts_in_s"] < q[h1["id"]]["starts_in_s"] < q[i2["id"]]["starts_in_s"],
                  f"the plan: big's high chat (oldest high) first, then swarm's line, then main's implement after a switch back: "
                  f"{[q[x['id']].get('starts_in_s') for x in (bh, h1, sn, n1, i2)]}")
            check(q[i1["id"]].get("ends_in_s") is not None and q[i1["id"]]["yours"], "a running job has an expected end")
            gq = call("GET", "/status", who="grok")[1]["queue"]
            check(gq and all("id" not in r and "summary" not in r for r in gq), "GrokBot sees Claude's jobs without id or summary")
            check(any(r.get("caller") == "claude" for r in call("GET", "/status", who="owner")[1]["queue"]), "the owner sees callers")
            code, jv = call("GET", f"/jobs/{i2['id']}")
            check(jv.get("position") == 1 and jv.get("starts_in_s") is not None, f"a queued job's own view: place and expected start {jv}")
            code, bh = call("GET", f"/jobs/{bh['id']}?wait=40", timeout=60)
            code, i1 = call("GET", f"/jobs/{i1['id']}")
            check(bh["state"] == "done" and bh["started"] >= i1["finished"], "big's high chat runs once the slow job ends, not before")
            done = {}
            for x in (h1, sn, n1, i2):
                done[x["id"]] = call("GET", f"/jobs/{x['id']}?wait=60", timeout=90)[1]
            check(all(v["state"] == "done" for v in done.values()), f"then everything runs: {[v['state'] for v in done.values()]}")
            check(done[h1["id"]]["started"] < done[sn["id"]]["started"] < done[n1["id"]]["started"] < done[i2["id"]]["started"],
                  "in the planned order: swarm's high chat, its swarm job, its chat, then main's implement")
            sw = [(s["from"], s["to"]) for s in status()["switches"]]
            check(sw[-3:] == [("main", "big"), ("big", "swarm"), ("swarm", "main")], f"switches main -> big -> swarm -> main: {sw}")
            check(until(lambda: status()["loaded"] == "main" and not any(status()["inflight"].values()), 20), "back on main, idle")
            open(os.path.join(stubd, "slow-start"), "w").close()
            code, sj = call("POST", "/jobs", {"kind": "chat", "setup": "swarm", "messages": msg, "thinking": False})
            check(until(lambda: status()["switching"] == "swarm", 5), "a switch to swarm for a normal job")
            code, hm = call("POST", "/jobs", {"kind": "chat", "priority": "high", "messages": msg, "thinking": False})
            sj = call("GET", f"/jobs/{sj['id']}?wait=30", timeout=40)[1]
            hm = call("GET", f"/jobs/{hm['id']}?wait=30", timeout=40)[1]
            os.remove(os.path.join(stubd, "slow-start"))
            sw = [(s["from"], s["to"]) for s in status()["switches"]]
            check(sj["state"] == hm["state"] == "done" and sj["started"] < hm["started"] and sw[-2:] == [("main", "swarm"), ("swarm", "main")],
                  f"high work arriving during a switch waits for the job the switch was for (no bounce back): {sw[-3:]}")

            events_f = os.path.join(stubd, "image-events")
            img_events = lambda: open(events_f).read().split() if os.path.exists(events_f) else []
            check(status()["image"]["up"] is False and not img_events(), "the image setup is off until image work comes")
            check(call("POST", "/jobs", {"kind": "image", "prompt": "  "})[0] == 400, "an image job needs a prompt")
            check(call("POST", "/jobs", {"kind": "image", "prompt": "x", "width": 1000})[0] == 400,
                  "an image's size is a multiple of 16")
            check(call("POST", "/jobs", {"kind": "image", "prompt": "x"}, who="textonly")[0] == 403,
                  "a token without the image scope may not draw")
            n_sw = len(status()["switches"])
            code, im = call("POST", "/jobs", {"kind": "image", "prompt": "IMAGECANARY a login page with the words \"Sign in\"",
                                              "width": 768, "height": 512, "seed": 7})
            check(code == 200 and im["setup"] == "image", f"an image job queues on the image lane: {code} {im.get('setup')}")
            code, cj = call("POST", "/jobs", {"kind": "chat", "messages": msg, "thinking": False})
            im = call("GET", f"/jobs/{im['id']}?wait=30", timeout=40)[1]
            cj = call("GET", f"/jobs/{cj['id']}?wait=30", timeout=40)[1]
            import base64
            png = base64.b64decode(im.get("result", {}).get("png_b64", ""))
            check(im["state"] == "done" and png.startswith(b"\x89PNG") and im["result"]["seed"] == 7,
                  f"the image comes back as a PNG with its seed: {im['state']} {im.get('error')}")
            check(cj["state"] == "done" and status()["loaded"] == "main" and len(status()["switches"]) == n_sw,
                  "text work goes on beside it: main stays loaded, no switch")
            wf = json.loads(open(os.path.join(stubd, "prompts.jsonl")).read().splitlines()[-1])["prompt"]
            kinds = {n["class_type"]: n["inputs"] for n in wf.values()}
            check(kinds["TextEncodeQwenImage21"]["prompt"].startswith("IMAGECANARY") and kinds["KSampler"]["seed"] == 7
                  and (kinds["EmptyLatentImage"]["width"], kinds["EmptyLatentImage"]["height"]) == (768, 512)
                  and kinds["UNETLoader"]["unet_name"] == "qwen_image_2.1_int8_convrot.safetensors"
                  and kinds["CLIPLoader"]["clip_name"] == "qwen3vl_8b_int8_convrot.safetensors",
                  "ComfyUI gets Qwen-Image-2.1's workflow with the job's prompt, size and seed")
            code, im2 = call("POST", "/jobs", {"kind": "image", "prompt": "a second one"})
            im2 = call("GET", f"/jobs/{im2['id']}?wait=30", timeout=40)[1]
            check(im2["state"] == "done" and img_events() == ["start"] and status()["image"]["up"],
                  f"a second image uses the running setup: {img_events()}")
            check(until(lambda: img_events() == ["start", "stop"] and status()["image"]["up"] is False, 15),
                  f"idle past LC_IMAGE_IDLE: the setup stops and the card goes back: {img_events()}")
            open(os.path.join(stubd, "comfy-slow"), "w").close()
            code, im3 = call("POST", "/jobs", {"kind": "image", "prompt": "never finishes"})
            check(until(lambda: call("GET", f"/jobs/{im3['id']}")[1]["progress"] == "drawing", 15), "a slow image is drawing")
            call("POST", f"/jobs/{im3['id']}/cancel")
            im3 = call("GET", f"/jobs/{im3['id']}?wait=15", timeout=20)[1]
            os.remove(os.path.join(stubd, "comfy-slow"))
            check(im3["state"] == "cancelled" and "interrupt" in img_events(), f"cancel interrupts ComfyUI: {im3['state']}")

            check(until(lambda: frames[-1]["snap"]["run"]["done"] and not frames[-1]["snap"]["scouts"], 20),
                  "idle past the gap: the session ends and its agents leave the page")
            dc = events(job="door", ev="answer")
            check(dc and any(fr["snap"]["scouts"].get(dc[0]["s"], {}).get("role") == "chat" for fr in frames),
                  "door chats show as chat agents")
            sessions = {fr["snap"]["run"]["id"] for fr in frames if fr["snap"]["run"]}
            check(len(sessions) >= 2, f"quiet spells end sessions, new work starts the next: {len(sessions)} sessions")
            corpus = "\n".join(seen)
            leaks = [w for w in ("SHAPECANARY", "canary_name", "secret/", "BRIEFCANARY", "HIDDENCANARY", "x0 = 0", "pkg/a.py",
                                 "return a - b", "return a + b", "add must add", "echo main", "it subtracts", "IMAGECANARY",
                                 tok["claude"], tok["feed"]) if w in corpus]
            check(not leaks and "PUBLICTEXT_0" in corpus, f"no text of a job not marked public ever reached the view: {leaks}")

            mcp = subprocess.Popen([sys.executable, os.path.join(LC, "lc-mcp")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   text=True, env={**env, "LC_URL": base, "LC_TOKEN": tok["claude"], "HOME": d})

            def rpc(i, method, params=None):
                mcp.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}) + "\n")
                mcp.stdin.flush()
                return json.loads(mcp.stdout.readline())

            init = rpc(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}})
            check(init["result"]["serverInfo"]["name"] == "localcompute", "MCP: initialize")
            mcp.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"); mcp.stdin.flush()
            names = [t["name"] for t in rpc(2, "tools/list")["result"]["tools"]]
            check(names == ["ask", "swarm", "implement", "loop", "image", "steer", "job", "status", "warm", "cancel"], f"MCP: the tools {names}")
            outp = os.path.join(d, "pics", "mock.png")
            r = rpc(20, "tools/call", {"name": "image", "arguments": {"prompt": "a mockup", "out": outp}})
            text = r["result"]["content"][0]["text"]
            check(f"image: {outp}" in text and open(outp, "rb").read().startswith(b"\x89PNG"),
                  f"MCP: image saves the PNG where asked and says where: {text[:160]}")
            f = os.path.join(d, "note.txt"); open(f, "w").write("the note\n")
            r = rpc(3, "tools/call", {"name": "ask", "arguments": {"prompt": "what?", "files": [f], "thinking": False}})
            check("echo main" in r["result"]["content"][0]["text"], "MCP: ask answers through a chat job")
            projd = os.path.join(d, "proj"); os.makedirs(os.path.join(projd, "tests"))
            for n, t in calc.items():
                open(os.path.join(projd, n), "w").write(t)
            r = rpc(4, "tools/call", {"name": "implement", "arguments": {"path": projd, "spec": "add must add",
                                                                         "test_command": "python3 -m unittest discover -s tests -q"}})
            text = r["result"]["content"][0]["text"]
            jid = text.split()[2]
            r = rpc(5, "tools/call", {"name": "job", "arguments": {"id": jid, "wait_seconds": 60}})
            text = r["result"]["content"][0]["text"]
            check("tests PASS" in text and "apply: patch -p1 -d" in text, f"MCP: implement, then job gives the patch and how to apply it: {text[:200]}")
            r = rpc(6, "tools/call", {"name": "job", "arguments": {"id": "000000000000"}})
            check(r["result"].get("isError"), "MCP: a bad job id is an error, not a crash")
            r = rpc(7, "tools/call", {"name": "swarm", "arguments": {"path": projd, "public": True}})
            check(r["result"].get("isError") and "not in a git repository" in r["result"]["content"][0]["text"],
                  "MCP: public needs a pushed git repository (here: none)")
            mcp.stdin.close(); mcp.wait(5)

            stop_poll.set()
            proc.terminate(); proc.wait(10)
            subprocess.run([setup, "stop"])
            port = free_port(); base = f"http://127.0.0.1:{port}"
            proc = subprocess.Popen([sys.executable, lcd, "serve"], stderr=open(os.path.join(d, "lcd2.log"), "w"), env={
                **env, "LC_STATE": os.path.join(d, "state2"), "LC_PORTS": str(port), "LC_IDLE_SETUP": "", "LC_IDLE_UNLOAD": "3"})
            until(lambda: call("GET", "/health", who=None)[0] == 200)
            time.sleep(3)
            check(status()["loaded"] is None, "with no idle setup the cards stay empty until something asks")
            code, r = call("POST", "/v1/chat/completions", {"model": "main", "messages": [{"role": "user", "content": "hi"}]})
            check(code == 200 and status()["loaded"] == "main", "a chat loads main and is answered")
            check(until(lambda: status()["loaded"] is None, 15) and not status()["held"],
                  "idle past LC_IDLE_UNLOAD: main is stopped and the cards are empty again")
            code, r = call("POST", "/v1/chat/completions", {"model": "main", "messages": [{"role": "user", "content": "hi"}]})
            check(code == 200, "and the next chat loads it again")
        finally:
            stop_poll.set()
            proc.terminate(); proc.wait(10)
            subprocess.run([setup, "stop"])
            if failed:
                print(open(os.path.join(d, "lcd.log")).read()[-3000:])
    print(f"{ok} passed, {len(failed)} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
