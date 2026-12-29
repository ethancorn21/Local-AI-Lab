#!/usr/bin/env python3
import json, os, signal, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
GPU = os.path.realpath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "..", "server", "localcompute", "gpu"))
USAGE = """The GPU job runner end to end with stub cards: real systemd units (needs sudo -n systemd-run, so it runs on
the AI box), a stub nvidia-smi and a stub docker. usage: python3 analysis/tests/test_gpu.py [path/to/gpu]"""
TI, PLAIN, SMALL = "GPU-ti", "GPU-plain", "GPU-small"
CARDS = {PLAIN: ("0", "NVIDIA GeForce RTX 3090", 24576), SMALL: ("1", "NVIDIA GeForce RTX 5060 Ti", 16311),
         TI: ("2", "NVIDIA GeForce RTX 3090 Ti", 24564)}
SMI = r'''#!/usr/bin/env bash
D=$(dirname "$0")
case "$1" in
  --query-gpu=uuid,utilization.gpu) cat "$D/util" ;;
  --query-gpu=*) cat "$D/cards" ;;
  --query-compute-apps=*) cat "$D/apps" ;;
esac
'''
DOCKER = r'''#!/usr/bin/env bash
cat "$(dirname "$0")/containers"
'''
GUARD = os.path.join(os.path.dirname(GPU), "gpu-guard")
NODES = {PLAIN: ("0000:01:00.0", 0), TI: ("0000:06:00.0", 1), SMALL: ("0000:04:00.0", 2)}
OPENS = "for n in 0 1 2; do (: < /dev/nvidia$n) 2>/dev/null && echo opens=$n; done; "


def main():
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        return print(USAGE)
    ok, failed, started = 0, [], []

    def check(cond, what):
        nonlocal ok
        print(("ok   " if cond else "FAIL ") + what, flush=True)
        if cond:
            ok += 1
        else:
            failed.append(what)

    with tempfile.TemporaryDirectory(dir="/var/tmp") as d:
        os.chmod(d, 0o755)
        root, work = os.path.join(d, "gpu"), os.path.join(d, "work")
        os.makedirs(work)
        for uuid, (bus, minor) in NODES.items():
            os.makedirs(os.path.join(d, "proc", bus))
            with open(os.path.join(d, "proc", bus, "information"), "w") as f:
                f.write(f"GPU UUID: \t {uuid}\nDevice Minor: \t {minor}\n")
        for name, body in (("smi", SMI), ("docker", DOCKER)):
            with open(os.path.join(d, name), "w") as f:
                f.write(body)
            os.chmod(os.path.join(d, name), 0o755)
        env = {**os.environ, "GPU_ROOT": root, "GPU_SMI": os.path.join(d, "smi"), "GPU_DOCKER": os.path.join(d, "docker"),
               "GPU_PROC": os.path.join(d, "proc"), "GPU_IDLE_RELEASE_S": "4", "GPU_IDLE_CHECK_S": "1"}

        def world(used=None, apps="", containers="", util=50):
            used = used or {}
            rows = [f"{i}, {u}, {n}, {total}, {used.get(u, 4)}" for u, (i, n, total) in CARDS.items()]
            for name, text in (("cards", "\n".join(rows) + "\n"), ("apps", apps), ("containers", containers),
                               ("util", "".join(f"{u}, {util}\n" for u in CARDS))):
                with open(os.path.join(d, name + ".new"), "w") as f:
                    f.write(text)
                os.replace(os.path.join(d, name + ".new"), os.path.join(d, name))

        def gpu(*args, stdin=None):
            r = subprocess.run([sys.executable, GPU, *args], env=env, input=stdin, capture_output=True, text=True)
            return r.returncode, (r.stdout + r.stderr).strip()

        def submit(cmd, **spec):
            code, out = gpu("submit", stdin=json.dumps({"cmd": cmd, "dir": work, "name": "test", "minutes": 5, **spec}))
            if code == 0:
                started.append(out)
            return out if code == 0 else f"refused: {out}"

        def job(jid):
            with open(os.path.join(root, "jobs", jid, "job.json")) as f:
                return json.load(f)

        def state(jid):
            return job(jid)["state"]

        def log(jid):
            with open(os.path.join(root, "jobs", jid, "log")) as f:
                return f.read()

        def until(cond, secs=40):
            end = time.time() + secs
            while time.time() < end:
                try:
                    if cond():
                        return True
                except Exception:
                    pass
                time.sleep(0.3)
            return False

        def cards():
            return {c["uuid"]: c for c in json.loads(gpu("cards", "--json")[1])["cards"]}

        try:
            world()
            seen = json.loads(gpu("cards", "--json")[1])["cards"]
            check([c["uuid"] for c in seen] == [TI, PLAIN, SMALL] and not any(c["job"] or c["model"] or c["other"] for c in seen),
                  f"three free cards, the 3090 Ti first and the 5060 Ti last: {[c['name'] for c in seen]}")

            a = submit("echo card=$CUDA_VISIBLE_DEVICES; pwd; sleep 1")
            check(until(lambda: state(a) == "done"), f"a job runs to its end: {state(a)}")
            check(f"card={TI}" in log(a) and work in log(a) and job(a)["exit"] == 0,
                  "it ran in its folder, saw only the 3090 Ti, and its output is in the log")
            check(gpu("wait", a, "--secs", "1")[0] == 0 and not cards()[TI]["job"], "its card is free again, wait exits 0")

            b, c = submit("sleep 40"), submit("sleep 40")
            check(until(lambda: state(b) == state(c) == "running") and job(b)["uuids"] == [TI] and job(c)["uuids"] == [PLAIN],
                  f"two jobs take the two 3090s: {job(b)['card_names']} {job(c)['card_names']}")
            check(gpu("busy")[0] == 0, "busy: a job holds a 3090, so the model service must not load")
            big = submit("echo big", gb=20)
            small = submit("echo small", gb=8)
            check(until(lambda: state(small) == "done") and job(small)["uuids"] == [SMALL],
                  f"a small job goes to the 5060 Ti past a waiting 20 GB job: {job(small)['card_names']}")
            check(state(big) == "waiting" and gpu("wait", big, "--secs", "1")[0] == 75 and "ahead in line" in gpu("log", big)[1],
                  "the 20 GB job waits for a 3090; wait says so and exits 75")
            check(gpu("wanted")[0] == 1, "wanted is false: no model holds the cards it waits for")
            gpu("stop", b)
            check(state(b) == "stopped" and until(lambda: subprocess.run(["systemctl", "is-active", "-q", f"gpu-{b}"]).returncode != 0),
                  "stop ends the job and everything it started")
            check(until(lambda: state(big) == "done") and job(big)["uuids"] == [TI], "the waiting job takes the freed 3090 Ti")
            gpu("stop", c)

            world(used={TI: 5000}, apps=f"{TI}, 4242, /usr/bin/python3, 4990\n")
            other = submit("echo other")
            check(until(lambda: state(other) == "done") and job(other)["uuids"] == [PLAIN] and "outside the queue" in gpu("cards")[1],
                  f"a card something else uses is never given: {job(other)['card_names']}")

            world(containers="lc-main\nwebchat-ui\n")
            easy = submit("echo easy", gb=8)
            check(until(lambda: state(easy) == "done") and job(easy)["uuids"] == [SMALL] and gpu("wanted")[0] == 1,
                  "with a model on the 3090s a small job uses the 5060 Ti and the model is not asked to leave")
            needy = submit("echo needy", gb=20)
            check(until(lambda: gpu("wanted")[0] == 0, 10) and state(needy) == "waiting" and gpu("busy")[0] == 1,
                  "a 20 GB job waits for the model's cards: wanted is true, busy is false")
            world()
            check(until(lambda: state(needy) == "done") and gpu("wanted")[0] == 1, "once the model has left, the job runs")

            def model_note(**facts):
                with open(os.path.join(root, "model.json"), "w") as f:
                    json.dump(facts, f)

            world(containers="lc-qwen4\n")
            model_note(setup="qwen4", busy=False, warm_until=None, wants=None)
            check("FREE for a job (model qwen4" in gpu("cards")[1], "a card with an idle model on it reads as free")
            model_note(setup="qwen4", busy=False, warm_until=time.time() + 600, wants=None)
            check("kept warm until" in gpu("cards")[1], "a model kept warm shows when that ends")
            os.remove(os.path.join(root, "model.json"))
            q = submit("sleep 30", gb=20)
            check(until(lambda: state(q) == "running") and job(q)["uuids"] == [TI] and gpu("wanted")[0] == 1,
                  "qwen4 holds the 3090 alone: a 20 GB job takes the 3090 Ti and qwen4 is not asked to leave")
            check(gpu("busy")[0] == 0 and gpu("busy", "qwen4")[0] == 1,
                  "busy for the two-card setups, not for qwen4: its 3090 is free")
            gpu("stop", q)
            world()

            short = submit("sleep 60", minutes=0.05)
            check(until(lambda: state(short) == "expired", 30) and "time limit reached" in log(short),
                  f"a job is stopped at its time limit: {state(short)}")
            check(gpu("wait", short, "--secs", "1")[0] == 124, "wait exits 124 for a job that ran out of time")
            kept = submit("sleep 8; echo finished", minutes=0.05)
            gpu("extend", kept, "1")
            check(until(lambda: state(kept) == "done", 30) and "finished" in log(kept), f"extend keeps a job past its limit: {state(kept)}")

            check(all("rented for a stated time" in submit("echo x", minutes=m) for m in (None, 0, 481)),
                  "no time given, or more than 480 minutes: refused, and told to guess")

            fenced = submit(OPENS + "sudo -n bash -c '" + OPENS + "' | sed s/opens/root/")
            until(lambda: state(fenced) == "done")
            check([w for w in log(fenced).split() if "=" in w] == ["opens=1", "root=1"],
                  f"a job on the 3090 Ti can open that card's device and no other, not even as root: {log(fenced).split()[-2:]}")

            world(util=0)
            idle_alone = submit("sleep 9; echo kept", gb=20)
            check(until(lambda: state(idle_alone) == "done") and "kept" in log(idle_alone), "an idle card nobody waits for is kept")
            idlers = [submit("sleep 60", gb=20), submit("sleep 60", gb=20)]
            until(lambda: all(state(j) == "running" for j in idlers))
            eager = submit("echo eager", gb=20)
            check(until(lambda: state(eager) == "done", 30) and any(state(j) == "released" for j in idlers)
                  and any("sat at 0%" in log(j) for j in idlers), f"an idle rental ends when a job waits: {[state(j) for j in idlers]}")
            for j in idlers:
                gpu("stop", j)
            model_note(setup=None, busy=False, warm_until=None, wants="qwen4")
            for_model = [submit("sleep 60", gb=20), submit("sleep 60", gb=20)]
            until(lambda: all(state(j) == "running" for j in for_model))
            on_plain = next(j for j in for_model if job(j)["uuids"] == [PLAIN])
            check(until(lambda: state(on_plain) == "released", 20) and all(state(j) != "released" for j in for_model if j != on_plain),
                  "an idle rental ends when a model waits for that card, and only that card")
            for j in for_model:
                gpu("stop", j)
            os.remove(os.path.join(root, "model.json"))
            world()

            rented = subprocess.run([sys.executable, GPU, "rent", "--minutes", "5", "--", "bash", "-c",
                                     "echo $FLAVOUR $CUDA_VISIBLE_DEVICES; pwd; exit 5"], cwd=work, capture_output=True, text=True,
                                    env={**env, "FLAVOUR": "plum", "CUDA_VISIBLE_DEVICES": "0"})
            check(rented.returncode == 5 and f"plum {TI}\n{work}" in rented.stdout,
                  f"rent runs here with the caller's settings, on the card it was given, and returns the exit code: {rented.returncode}")
            held = subprocess.Popen([sys.executable, GPU, "rent", "--minutes", "5", "--", "sleep", "60"], cwd=work, env=env,
                                    stdout=subprocess.DEVNULL)
            until(lambda: cards()[TI]["job"])
            held.send_signal(signal.SIGTERM)
            check(held.wait(40) == 143 and not cards()[TI]["job"], "stopping a rent gives its card back")

            host = submit("sleep 60", name="studio", gb=20)
            until(lambda: state(host) == "running")
            guest = submit("sleep 3; echo guest", beside="studio", gb=20)
            check(until(lambda: state(guest) == "running") and job(guest)["uuids"] == job(host)["uuids"],
                  "a second step of the same work runs on the card already rented")
            check(until(lambda: state(guest) == "done") and cards()[TI]["job"] == host, "and the first rental still holds it afterwards")
            gpu("stop", host)
            alone = submit("echo alone", beside="studio", gb=20)
            check(until(lambda: state(alone) == "done"), "with no such rental running it rents a card like any other")

            allowed = submit("sleep 60")
            until(lambda: state(allowed) == "running")
            main_pid = subprocess.run(["systemctl", "show", "-P", "MainPID", f"gpu-{allowed}"], capture_output=True, text=True).stdout.strip()
            sneaks = [subprocess.Popen(["bash", "-c", "exec -a sneak sleep 60"], stderr=subprocess.PIPE, text=True) for _ in range(2)]
            on_small = sneaks[1]
            world(apps=f"{TI}, {main_pid}, /usr/bin/python3, 900\n{PLAIN}, {sneaks[0].pid}, /usr/bin/sneak, 900\n"
                       f"{SMALL}, {on_small.pid}, /usr/bin/sneak, 900\n")
            guard_env = [f"{k}={v}" for k, v in env.items() if k.startswith("GPU_")]
            guard_env += ["GPU_GRACE_S=1", "GPU_SWEEP_S=1", "GPU_FENCED_SLICE=gpufencetest.slice"]
            look = subprocess.run(["sudo", "-n", "env", *guard_env, sys.executable, GUARD, "--look"], capture_output=True, text=True).stdout
            check("sneak" in look and look.count("WOULD STOP") == 1 and sneaks[0].poll() is None, "guard --look names the stray and stops nothing")
            guard = subprocess.Popen(["sudo", "-n", "env", *guard_env, sys.executable, GUARD], stdout=subprocess.DEVNULL)
            try:
                check(until(lambda: sneaks[0].poll() is not None, 20) and "lc run --minutes N" in sneaks[0].stderr.read(),
                      "a process on a 3090 without a rental is stopped and told how to rent")
                check(state(allowed) == "running" and on_small.poll() is None, "a rented process, and one on the 5060 Ti, are left alone")
                check("not rented, stopped" in gpu("cards")[1], "lc cards says what was stopped")
                inside = subprocess.run(["sudo", "-n", "systemd-run", "--quiet", "--pipe", "--wait", "--collect", "--slice=gpufencetest.slice",
                                         "bash", "-c", OPENS], capture_output=True, text=True).stdout.split()
                check(inside == ["opens=2"], f"a fenced login session can open the 5060 Ti only: {inside}")
            finally:
                subprocess.run(["sudo", "-n", "pkill", "-f", f"^{sys.executable} {GUARD}$"])
                guard.wait(10)
                subprocess.run(["sudo", "-n", "systemctl", "stop", "gpufencetest.slice"], capture_output=True)
                on_small.kill()
            gpu("stop", allowed)
            world()

            bad = submit("exit 7")
            check(until(lambda: state(bad) == "failed") and gpu("wait", bad, "--secs", "1")[0] == 7, "a failing command: failed, its exit code kept")

            gone = submit("sleep 60")
            until(lambda: state(gone) == "running")
            subprocess.run(["sudo", "-n", "systemctl", "kill", "-s", "KILL", f"gpu-{gone}"], capture_output=True)
            check(until(lambda: not cards()[TI]["job"], 20) and state(gone) == "lost",
                  f"a job killed from outside is marked lost and its card freed: {state(gone)}")

            hot = submit("sleep 60")
            until(lambda: state(hot) == "running")
            gpu("stop-card", TI)
            after = submit("echo after")
            check(state(hot) == "stopped" and until(lambda: state(after) == "done") and job(after)["uuids"] == [PLAIN]
                  and "resting after a heat stop" in gpu("cards")[1],
                  f"the heat guard's stop ends the card's jobs and keeps the card off the line: {job(after)['card_names']}")

            check("refused" in submit("echo x", gb=40) and "refused" in submit("echo x", dir="/nowhere"),
                  "no card that large, or no such folder: refused at once")
        finally:
            for jid in started:
                gpu("stop", jid)
    print(f"{ok} passed, {len(failed)} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
