#!/usr/bin/env python3
"""The model service giving its cards back, end to end with stub models: timed warm models, a job that waits, a load
without card memory. usage: python3 analysis/tests/test_warm.py [folder with lcd.py]"""
import json, os, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request

FOLDER = sys.argv.pop(1) if len(sys.argv) > 1 else None
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_localcompute import LC, SETUP_SH, STUB, free_port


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
        stubd = os.path.join(d, "stub")
        os.makedirs(stubd)
        for name, text in (("stub.py", STUB), ("lc-setup", SETUP_SH), ("lc-image", "#!/bin/sh\n")):
            with open(os.path.join(stubd, name), "w") as f:
                f.write(text)
            os.chmod(os.path.join(stubd, name), 0o755)
        port, setup = free_port(), os.path.join(stubd, "lc-setup")
        env = {**os.environ, "LC_STATE": os.path.join(d, "state"), "LC_TOKENS": os.path.join(d, "tokens.json"), "LC_SETUP": setup,
               "LC_IMAGE": os.path.join(stubd, "lc-image"), "LC_PORTS": str(port), "GPU_ROOT": d, "LC_CHECK_EVERY": "1",
               "LC_SETUP_PORTS": ",".join(f"{s}={free_port()}" for s in ("main", "swarm", "big", "uncensored", "qwen4")),
               "LC_IDLE_SETUP": "", "LC_IDLE_UNLOAD": "3", "LC_LINGER": "6", "LC_JOB_PATIENCE": "3", "LC_WARM_IDLE": "8",
               "LC_RETRY_AFTER": "1", "LC_PING": "true", "LC_PIN": "main"}
        lcd = os.path.join(FOLDER or LC, "lcd.py")
        tok = {n: subprocess.run([sys.executable, lcd, "token", "add", n], env=env, capture_output=True, text=True,
                                 check=True).stdout.strip() for n in ("claude", "webchat")}
        with open(os.path.join(d, "lcd.log"), "w") as log:
            proc = subprocess.Popen([sys.executable, lcd, "serve"], env=env, stderr=log)

        def call(method, path, body=None, who="claude"):
            req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, data=json.dumps(body).encode() if body else None,
                                         headers={"Content-Type": "application/json", "Authorization": f"Bearer {tok[who]}"})
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    return r.status, json.loads(r.read())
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

        try:
            until(lambda: status())
            time.sleep(3)
            check(status()["loaded"] is None, "a model can no longer be pinned by a setting (LC_PIN is ignored)")

            def flag(name, on):
                path = os.path.join(stubd, name)
                open(path, "w").close() if on else os.path.exists(path) and os.remove(path)

            def ask(setup="qwen4"):
                return call("POST", "/v1/chat/completions", {"model": setup, "messages": [{"role": "user", "content": "hi"}]})

            until(lambda: status()["loaded"] is None, 15)
            flag("no-memory", True)
            check(ask()[0] == 200 and not status()["held"], "a load that finds no card memory is tried again, and the chat is answered")
            check(all(call("POST", "/warm", {"setup": "qwen4", "minutes": m})[0] == 400 for m in (-1, 241)),
                  "a model cannot be kept warm for ever: more than 240 minutes is refused")
            code, r = call("POST", "/warm", {"setup": "qwen4", "minutes": 0.2})
            check(code == 200 and r["warm"]["by"] == "claude", f"keep qwen4 warm for 12 s: {r}")
            check(call("POST", "/warm", {"setup": "main", "minutes": 5}, who="webchat")[0] == 400, "someone else's warm time is not taken over")
            time.sleep(7)
            check(status()["loaded"] == "qwen4", "kept warm: it stays past the idle limit")
            check(json.load(open(os.path.join(d, "model.json")))["warm_until"], "the queue is told until when")
            check(until(lambda: status()["loaded"] is None, 20) and status()["warm"] is None, "its time is over: it leaves")

            call("POST", "/warm", {"setup": "qwen4", "minutes": 5})
            check(until(lambda: status()["loaded"] == "qwen4"), "a warm time loads the model by itself")
            flag("gpu-wanted", True)
            time.sleep(5)
            check(status()["loaded"] == "qwen4", "a GPU job waits: a warm model stays at first")
            check(until(lambda: status()["loaded"] is None, 12) and status()["warm"] is None, "but not when nobody asks it anything")
            flag("gpu-wanted", False)
            time.sleep(1.5)

            call("POST", "/warm", {"setup": "qwen4", "minutes": 0.1})
            until(lambda: status()["loaded"] == "qwen4")
            flag("gpu-wanted", True)
            time.sleep(4.5)
            ask()
            check(until(lambda: status()["loaded"] is None, 3.5), "a warm time that ends gives the card to a waiting job at once, no lingering")
            flag("gpu-wanted", False)
            time.sleep(1.5)

            check(ask()[0] == 200, "qwen4 is back")
            chatting = threading.Event()

            def chatter():
                while not chatting.is_set():
                    try:
                        ask()
                    except Exception:
                        return

            talkers = [threading.Thread(target=chatter, daemon=True) for _ in range(2)]
            for t in talkers:
                t.start()
            time.sleep(2)
            flag("gpu-wanted", True)
            check(until(lambda: status()["loaded"] is None, 12), "a model asked something without a break still gives its card to a job that waits")
            chatting.set(); flag("gpu-wanted", False)
            for t in talkers:
                t.join(15)
        finally:
            proc.terminate()
            proc.wait(10)
            subprocess.run([setup, "stop"])
            if failed:
                print(open(os.path.join(d, "lcd.log")).read()[-3000:])
    print(f"{ok} passed, {len(failed)} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
