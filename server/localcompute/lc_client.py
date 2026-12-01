"""lc_client: what the `lc` CLI and the MCP server (lc-mcp) share to reach the local-compute service (lcd.py).

Where the service is and who the caller is, in this order: the LC_URL and LC_TOKEN environment variables, then
~/.config/localcompute/url and ~/.config/localcompute/token (admin actions: ~/.config/localcompute/admin-token).
Without a url, http://127.0.0.1:8080 (on the AI box itself).
"""
import base64, io, json, os, shutil, subprocess, tarfile, urllib.error, urllib.request

CONF = os.path.expanduser("~/.config/localcompute")
CACHE = os.path.expanduser("~/.cache/localcompute")
UPLOAD_MAX = 64 << 20
FILE_MAX = 2 << 20
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv", "dist", "build", ".mypy_cache", ".pytest_cache",
             ".tox", ".next", "target"}


def conf(name, env):
    if os.environ.get(env):
        return os.environ[env].strip()
    try:
        return open(os.path.join(CONF, name)).read().strip()
    except FileNotFoundError:
        return None


class Client:
    def __init__(self, admin=False):
        self.url = (conf("url", "LC_URL") or "http://127.0.0.1:8080").rstrip("/")
        self.token = conf("admin-token", "LC_ADMIN_TOKEN") if admin else conf("token", "LC_TOKEN")
        if not self.token:
            raise SystemExit(f"no {'admin ' if admin else ''}token: put it in {CONF}/{'admin-token' if admin else 'token'}")

    def call(self, method, path, body=None, raw=None, timeout=900):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(self.url + path, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/gzip" if raw is not None else "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            try:
                msg = json.load(e).get("error")
            except ValueError:
                msg = e.reason
            raise RuntimeError(f"{e.code}: {msg}") from None
        except urllib.error.URLError as e:
            raise RuntimeError(f"the service at {self.url} does not answer ({e.reason})") from None

    def wait(self, jid, seconds):
        """the job, waiting up to seconds for it to end (the server holds each request up to 10 minutes)"""
        import time
        end = time.time() + max(0, seconds)
        while True:
            left = int(end - time.time())
            j = self.call("GET", f"/jobs/{jid}" + (f"?wait={min(left, 600)}" if left > 0 else ""), timeout=660)
            if j["state"] in ("done", "failed", "cancelled") or time.time() >= end:
                return j


def files_of(root, tracked_only=False):
    """the files a job should see: git's tracked and unignored files when root is in a repository, else a walk
    that skips build and cache folders; tracked_only: git's tracked files, or an error outside a repository"""
    try:
        out = subprocess.run(["git", "-C", root, "ls-files", "-z", "--cached"] + ([] if tracked_only else
                             ["--others", "--exclude-standard"]), capture_output=True, check=True).stdout.decode()
        return sorted({f for f in out.split("\0") if f})
    except (subprocess.CalledProcessError, FileNotFoundError):
        if tracked_only:
            raise RuntimeError(f"{root} is not in a git repository")
    found = []
    for r, ds, fs in os.walk(root):
        ds[:] = sorted(d for d in ds if d not in SKIP_DIRS and not d.startswith("."))
        found += [os.path.relpath(os.path.join(r, f), root) for f in sorted(fs)]
    return found


def public_label(path):
    """for a job shown with its text on the swarm page (public): the folder must be in a git repository whose HEAD is
    on a remote branch (pushed: code that is public anyway, not a local experiment); -> the page's name for it,
    "<repository>/<subfolder>". Only tracked files are sent (pack(..., public=True))"""
    root = os.path.realpath(os.path.expanduser(path))
    git = lambda *a: subprocess.run(["git", "-C", root, *a], capture_output=True, text=True)
    top = git("rev-parse", "--show-toplevel")
    if top.returncode:
        raise RuntimeError(f"public: {path} is not in a git repository")
    if not git("branch", "-r", "--contains", "HEAD").stdout.strip():
        raise RuntimeError("public: this commit is on no remote branch; only pushed code (public anyway) may be shown")
    prefix = git("rev-parse", "--show-prefix").stdout.strip().rstrip("/")
    return os.path.basename(top.stdout.strip()) + (f"/{prefix}" if prefix else "")


def pack(path, public=False):
    """-> (the folder as .tar.gz bytes, files packed, files skipped as too large); public: git-tracked files only"""
    root = os.path.realpath(os.path.expanduser(path))
    if not os.path.isdir(root):
        raise RuntimeError(f"{path} is not a folder")
    buf, n, skipped = io.BytesIO(), 0, []
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for rel in files_of(root, tracked_only=public):
            full = os.path.join(root, rel)
            if os.path.islink(full) or not os.path.isfile(full):
                continue
            if os.path.getsize(full) > FILE_MAX:
                skipped.append(rel); continue
            t.add(full, arcname=rel, recursive=False); n += 1
    data = buf.getvalue()
    if len(data) > UPLOAD_MAX:
        raise RuntimeError(f"{path} packs to {len(data) >> 20} MB, over the {UPLOAD_MAX >> 20} MB limit: point at a subfolder")
    return data, n, skipped


def caller_session():
    """the agent session this runs in, as switchboard names it (SWITCHBOARD_SESSION, else Claude Code's own id), or None"""
    if os.environ.get("SWITCHBOARD_SESSION"):
        return os.environ["SWITCHBOARD_SESSION"]
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID")
    return f"claude-code:{sid}" if sid else None


def remember(jid, **kw):
    """what the caller's side knows about a job (the folder it came from, the session that sent it), for later;
    switchboard hangs the job's card under that session's"""
    if caller_session() and "session" not in kw:
        kw["session"] = caller_session()
    os.makedirs(CACHE, exist_ok=True)
    p = os.path.join(CACHE, "jobs.json")
    try:
        d = json.load(open(p))
    except (FileNotFoundError, ValueError):
        d = {}
    d[jid] = kw
    json.dump(d, open(p, "w"), indent=1)


def recall(jid):
    try:
        return json.load(open(os.path.join(CACHE, "jobs.json"))).get(jid, {})
    except (FileNotFoundError, ValueError):
        return {}


def apply_command(folder, patch_file):
    """how to apply a job's patch to the folder it was made from"""
    try:
        top = subprocess.run(["git", "-C", folder, "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                             check=True).stdout.strip()
        prefix = subprocess.run(["git", "-C", folder, "rev-parse", "--show-prefix"], capture_output=True, text=True,
                                check=True).stdout.strip().rstrip("/")
        return f"git -C {top} apply {'--directory=' + prefix + ' ' if prefix else ''}{patch_file}"
    except (subprocess.CalledProcessError, FileNotFoundError):
        return f"patch -p1 -d {folder} < {patch_file}"


def mins(s):
    return f"{max(1, round(s / 60))} min" if s < 5400 else f"{s / 3600:.1f} h"


def place(j):
    """", 2nd in main's line, expected to start in about 4 min" for a queued job (the service's estimate); "" else"""
    if j.get("state") == "running" and j.get("ends_in_s") is not None:
        return f", expected to end in about {mins(j['ends_in_s'])}"
    if j.get("state") != "queued" or j.get("position") is None:
        return ""
    n, s = j["position"], j.get("starts_in_s")
    nth = f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"
    when = "" if s is None else ", starting now" if s < 30 else f", expected to start in about {mins(s)}"
    return f", {nth} in {j['setup']}'s line{when}" + (" (high priority)" if j.get("priority") == "high" else "")


def describe(j, folder=None):
    """a job as text for a person or a model: state, and its result once done (long parts saved to files)"""
    lines = [f"job {j['id']} ({j['kind']} on {j['setup']}): {j['state']}{place(j)}"]
    if j.get("progress"):
        lines.append(f"progress: {j['progress']}")
    if j.get("error"):
        lines.append(f"error: {j['error']}")
    r = j.get("result")
    if not r:
        return "\n".join(lines)
    os.makedirs(CACHE, exist_ok=True)
    if j["kind"] == "chat":
        u = r.get("usage") or {}
        lines.append(f"({u.get('prompt_tokens')} tokens in, {u.get('completion_tokens')} out, finish {r.get('finish_reason')})")
        lines += ["", r.get("content", "")]
    elif j["kind"] == "swarm":
        full = os.path.join(CACHE, f"{j['id']}.json")
        json.dump(r, open(full, "w"), indent=1)
        fs = r["findings"]
        head = (f"{len(fs)} findings from {r['reports']} reports over {r['files']} files, {r['lines']} lines, "
                f"{r['areas']} areas ({r['at_once']} scouts at once), {r['wall_s'] / 60:.1f} min. Brief: {r['brief']}")
        if r.get("verified"):
            head += f". Checked by main: {r.get('kept')} kept" + (" (check cut short)" if r["verified"] == "partial" else "")
        lines += [head, f"all of it: {full}", ""]
        for f in fs[:80]:
            v = f" [{f['verdict']}]" if f.get("verdict") else ""
            n = f" ({f['scouts']} scouts)" if f["scouts"] > 1 else ""
            lines.append(f"{f['path']}:{f['line']}{v}{n} {f['finding']}")
        if len(fs) > 80:
            lines.append(f"... {len(fs) - 80} more in {full}")
    elif j["kind"] == "loop":
        why = {"met": "the goal is met", "passes": "it reached its passes", "cancelled": "cancelled",
               "failing": "the model failed three passes in a row"}.get(r.get("reason"), r.get("reason"))
        lines.append(f"{r['passes']} pass{'' if r['passes'] == 1 else 'es'}; it ended: {why}")
        for x in r["history"][-15:]:
            lines.append(f"  pass {x['n']}: {x['summary'] or x['end']}"
                         + ("" if x["check"] is None else f" (check {'passed' if x['check'] else 'failed'})"))
        if r.get("patch"):
            pf = os.path.join(CACHE, f"{j['id']}.patch")
            open(pf, "w").write(r["patch"])
            lines.append(f"patch: {pf} ({r['patch'].count(chr(10))} lines)")
            if folder:
                lines.append(f"apply: {apply_command(folder, pf)}")
        if r.get("notes"):
            lines += ["", "its last notes:", r["notes"][-2000:]]
        if r.get("check"):
            lines += ["", "the last check:", r["check"]["output"][-1500:]]
    elif j["kind"] == "image":
        png = os.path.join(CACHE, f"{j['id']}.png")
        open(png, "wb").write(base64.b64decode(r["png_b64"]))
        out = recall(j["id"]).get("out")
        if out:
            os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
            shutil.copyfile(png, out)
            png = out
        lines.append(f"image: {png} ({r['width']}x{r['height']}, seed {r['seed']}, {r['steps']} steps, {r['model']}, "
                     f"{r['seconds']} s)")
    elif j["kind"] == "implement":
        tries = ", ".join(f"{a['end']} after {a['turns']} turns" for a in r["attempts"])
        lines.append(f"tests {'PASS' if r['passed'] else 'never passed'}; attempts: {tries}")
        patches = [r["patch"]] if r.get("passed") else r.get("patches", [])
        for i, p in enumerate(patches):
            if not p:
                continue
            pf = os.path.join(CACHE, f"{j['id']}{'' if r.get('passed') else f'-attempt{i + 1}'}.patch")
            open(pf, "w").write(p)
            lines.append(f"patch: {pf} ({p.count(chr(10))} lines)")
            if folder:
                lines.append(f"apply: {apply_command(folder, pf)}")
        if r.get("summary"):
            lines.append(f"agent's summary: {r['summary']}")
        out = r.get("test_output") or (r.get("test_outputs") or [""])[-1]
        lines += ["", "end of the last test run:", out[-2500:]]
        if r.get("passed") and len(r["patch"]) < 12000:
            lines += ["", r["patch"]]
    return "\n".join(lines)
