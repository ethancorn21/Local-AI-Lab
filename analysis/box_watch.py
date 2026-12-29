#!/usr/bin/env python3
import argparse, datetime, glob, json, os, re, sys

USAGE = """What the Claude sessions on dev ran since the last check, so a reader can judge whether work that
belonged on the AI box went there. Reads the session records of ONE folder given by explicit path (never a
glob over every project), prints a short digest, and remembers when it last looked.
usage: python3 analysis/box_watch.py [--sessions DIR] [--state FILE] [--since ISO] [--skip SESSION] [--keep]"""
SESSIONS = os.path.expanduser("~/.claude/projects/") + os.path.expanduser("~/code/projects").replace("/", "-")
STATE = os.path.expanduser("~/.cache/box-watch/state.json")
POINTER = "lc run --minutes 30 --gb 12"
WATCHER = "analysis/box_watch.py"
LONG_S = 30
SHOWN = 14
WIDTH = 170
LINE = re.compile(r"(^|[;&|]\s*)lc\s+(run|cards|wait|log|extend|stop|pull)\b")
MODEL = re.compile(r"(^|[;&|]\s*)lc\s+(ask|swarm|implement|loop|image|status|queue)\b")
DIRECT = re.compile(r"\b(ssh|scp|rsync)\b[^|;&]*\baibox\b")
CARD = re.compile(r"torch|cuda|nvidia-smi|whisper|transformers|diffusers|blender|onnxruntime|embedding|faiss|"
                  r"llama|vllm|comfy|\btrain\w*\.py|finetun|inference", re.I)
RENDER = re.compile(r"xvfb-run|playwright|puppeteer|chromium|firefox|ffmpeg|\bnode (tests|tools|eval)/|npm run( -s)? e2e", re.I)
WAIT = re.compile(r"^(timeout \d+ (bash -c )?['\"]?)?(until|while|sleep)\b")
HEREDOC = re.compile(r"<<-?\s*['\"]?(\w+)['\"]?.*? \1(?= |$)")
READS = re.compile(r"^(sed|grep|cat|ls|head|tail|git|find|wc|md5sum)\b")
HEAVY = ("dev", "RENDER", "CARD?")


def stamp(text):
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def kind(command):
    typed = HEREDOC.sub(" ", command)
    if LINE.search(typed):
        return "LINE"
    if MODEL.search(typed):
        return "MODEL"
    if DIRECT.search(typed):
        return "DIRECT"
    if WAIT.search(typed):
        return "wait"
    if CARD.search(typed) and not READS.search(typed):
        return "CARD?"
    if RENDER.search(typed):
        return "RENDER"
    return "dev"


def read(path, since):
    title, saw_pointer, calls, ends, asked, latest = "", None, {}, {}, {}, 0
    with open(path, errors="replace") as f:
        for raw in f:
            found = re.search(r'"timestamp":\s*"([^"]+)"', raw[:4000])
            latest = stamp(found.group(1)) if found else latest
            if saw_pointer is None and POINTER in raw:
                saw_pointer = latest
            if '"custom-title"' in raw:
                try:
                    title = json.loads(raw).get("customTitle") or title
                except ValueError:
                    pass
                continue
            if '"tool_use"' not in raw and '"tool_result"' not in raw:
                continue
            try:
                entry = json.loads(raw)
            except ValueError:
                continue
            if entry.get("type") not in ("assistant", "user") or not entry.get("timestamp"):
                continue
            at = stamp(entry["timestamp"])
            blocks = (entry.get("message") or {}).get("content")
            for block in blocks if isinstance(blocks, list) else []:
                if block.get("type") == "tool_use":
                    name, given = block.get("name", ""), block.get("input") or {}
                    if name == "Bash":
                        calls[block["id"]] = {"at": at, "cmd": " ".join(str(given.get("command", "")).split()),
                                              "bg": bool(given.get("run_in_background"))}
                    elif name.startswith("mcp__localcompute__"):
                        asked[block["id"]] = name.rsplit("__", 1)[1]
                elif block.get("type") == "tool_result":
                    body = block.get("content")
                    text = body if isinstance(body, str) else " ".join(
                        str(part.get("text", "")) for part in body or [] if isinstance(part, dict))
                    ends[block.get("tool_use_id")] = (at, bool(block.get("is_error")), " ".join(text.split()))
    if any(WATCHER in call["cmd"] for call in calls.values()):
        return title, saw_pointer, [], {}
    models = {}
    for use, tool in asked.items():
        at, failed, said = ends.get(use, (0, False, ""))
        if at >= since:
            answer = "REFUSED: " + said[:110] if failed else "ok"
            models[f"{tool} {answer}"] = models.get(f"{tool} {answer}", 0) + 1
    calls = {use: call for use, call in calls.items() if use in ends and ends[use][0] >= since}
    for use, call in calls.items():
        end = ends.get(use)
        call["s"] = None if end is None or call["bg"] else max(0, round(end[0] - call["at"]))
        call["failed"] = bool(end and end[1])
        call["said"] = end[2] if end else ""
        call["kind"] = kind(call["cmd"])
    return title, saw_pointer, list(calls.values()), models


def clock(at):
    return datetime.datetime.fromtimestamp(at).strftime("%m-%d %H:%M")


def length(call):
    return "bg" if call["bg"] else "?" if call["s"] is None else f"{call['s']}s"


def report(path, since):
    title, saw_pointer, calls, models = read(path, since)
    if not calls and not models:
        return False
    long_ones = [c for c in calls if c["kind"] in ("dev", "RENDER") and (c["s"] or 0) >= LONG_S]
    notable = [c for c in calls if c["kind"] not in ("dev", "RENDER", "wait")]
    spent = {k: sum(c["s"] or 0 for c in calls if c["kind"] == k) for k in ("RENDER", "dev", "wait", "CARD?")}
    seen = "never seen" if saw_pointer is None else "first seen " + (clock(saw_pointer) if saw_pointer else "at its start")
    print(f"\n== {os.path.basename(path)[:8]}  {title or '(untitled)'}")
    print(f"   {len(calls)} commands; seconds on dev: browser/render {spent['RENDER']}, other {spent['dev']}, "
          f"card-shaped {spent['CARD?']}, waiting on background work {spent['wait']}; pointer line {seen}"
          + "".join(f"\n   MODEL  tool {what} (x{count})" for what, count in models.items()))
    for call in sorted(notable, key=lambda c: c["at"])[-SHOWN:]:
        print(f"   {call['kind']:6} {clock(call['at'])} {length(call):>6} " + ("FAILED " if call["failed"] else "")
              + call["cmd"][:WIDTH])
        if call["kind"] == "LINE" or call["failed"]:
            print(f"          -> {call['said'][:WIDTH]}")
    for call in sorted(long_ones, key=lambda c: -(c["s"] or 0))[:SHOWN]:
        print(f"   {call['kind']:6} {clock(call['at'])} {length(call):>6} " + ("FAILED " if call["failed"] else "")
              + call["cmd"][:WIDTH])
    return True


def main():
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        return print(USAGE)
    p = argparse.ArgumentParser()
    p.add_argument("--sessions", default=SESSIONS)
    p.add_argument("--state", default=STATE)
    p.add_argument("--since")
    p.add_argument("--skip", action="append", default=[])
    p.add_argument("--keep", action="store_true")
    a = p.parse_args()
    now = datetime.datetime.now().timestamp()
    try:
        with open(a.state) as f:
            last = json.load(f)["checked"]
    except (OSError, ValueError, KeyError):
        last = now - 6 * 3600
    since = stamp(a.since) if a.since else last
    print(f"sessions in {a.sessions} since {clock(since)} (now {clock(now)})")
    any_new = False
    for path in sorted(glob.glob(os.path.join(glob.escape(a.sessions), "*.jsonl")), key=os.path.getmtime):
        if os.path.getmtime(path) < since or any(os.path.basename(path).startswith(s) for s in a.skip):
            continue
        any_new = report(path, since) or any_new
    if not any_new:
        print("nothing new")
    if not a.keep:
        os.makedirs(os.path.dirname(a.state), exist_ok=True)
        with open(a.state, "w") as f:
            json.dump({"checked": now}, f)


if __name__ == "__main__":
    main()
