# Local compute

Status (2026-10-24): running on the AI box in place of the production model servers and the agent harness. Claude
calls it through MCP, GrokBot and scripts through HTTP. The setups and their settings come from the
[serving bench](serving-bench.md).

**Since 2026-12-01 the cards are compute first** ([gpu-jobs.md](gpu-jobs.md)): `lc run --minutes N -- <command>` runs any
command on a free card for that long, no setup stays loaded when idle (`LC_IDLE_SETUP=`, `LC_IDLE_UNLOAD=600`), and an idle setup
leaves when a GPU job waits for the 3090s. What follows describes the models, which now load on the first request.

## What it is

On 2026-10-17 the agent harness was scrapped for one service that callers hand work to with "setup X, do this". The
service queues the work, keeps one setup loaded on the two RTX 3090s, switches when the queue asks for another, and
runs each job there. A caller never starts or stops a model server; it names a setup or a kind of job.

```
 Claude Code ──MCP (lc-mcp)──┐
 GrokBot ──HTTP, tailnet─────┤        AI box
 the owner ──lc CLI──────────┼──► lcd (127.0.0.1:8080, :8081) ──► one setup on both 3090s
 scripts ──HTTP──────────────┘     queue · tokens · approvals       main | swarm | big (lc-setup)
                                   jobs: chat, swarm, implement, verify
```

## Setups

| Setup | Model and engine | Context | What it is for | Measured (serving bench) |
|---|---|---|---|---|
| main | Qwen3.8-27B, production's 4-bit build; vLLM, tensor parallel over both 3090s, MTP with 1 draft token, a Mamba checkpoint every 4,080 tokens | 262k (8 agents at 128k) | the default: chat, the implementation agent, the swarm's check; reads pictures (up to 8 a request, since 11-30) | 8 agents at 128k, 35 tok/s each; 81-90 tok/s alone; 30/42 held-out coding attempts, 12 of 14 tasks with retries |
| swarm | Qwen3.6-35B-A3B, 4-bit AWQ; vLLM over both 3090s | 64k a scout | swarm jobs | about 42 of 60 planted bugs in a 44k-line codebase in 30 minutes |
| big | Qwen3.8-Flash-Next IQ3_S on Strata, split by hand at layer 27 | 262k | one long read: a whole codebase or log in one prompt | 118-121 tok/s for one request; reads 175k tokens in 46 s (main: 188 s); holds up best at 191k |
| uncensored | huihui-ai's abliterated Qwen3.8-27B (refusal direction removed), ababaka's W4A16 AutoRound build already through HyperQwen's prepare; main's arm otherwise | 262k | the owner's research chats through the webchat (`server/webchat/`: Open WebUI, web search through a private SearXNG); its token's chats are high, and the setup lingers `LC_LINGER` (300 s) after the last answer, then main comes back | not measured; first live switch from a busy main 206 s |
| image | Qwen-Image-2.1 on ComfyUI, the RTX 5060 Ti alone: int8 transformer (7.3 GB), Qwen3-VL-8B int8 encoder (9.4 GB), VAE | - | pictures: mockups, sketches, diagrams, examples (Claude writes the prompt) | not yet measured on the card |
| qwen4 | Qwen4-35B-A3B, syvai's 4-bit HyperQwen build (`ghcr.io/syv-ai/hyperqwen-qwen4`, `MODE=agent`, `MML=163840`, `LOOKUP=0`, `LOW_RAM=1`), the RTX 3090 alone | 160k, one request at a time. Why (2026-12-13, the owner: "can we increase context"): `LOOKUP=0` frees the spec-lookup pages so the card's cache holds 175k; it costs only the fast path for answers that copy the prompt. Checked live: a 149,673-token prompt answered after 31 s with its planted code; the prefix cache held repeats at 29k and 88k but not at 150k | coding harnesses (Qwen Code's Web Shell on dev) and the webchat; lingers `LC_LINGER` after the last answer. Why one card (2026-12-13): it fits one 24 GB card, and the owner's chats waited 2.4 h behind a Blender job on the 3090 Ti while the 3090 sat free, so it loads beside a job on the Ti and a job takes the Ti while it runs | 202 tok/s prose, 373 code; cold load 41-61 s |

Only one setup runs at a time: each takes both 3090s, except `qwen4`, which takes the 3090 alone. `lc warm <setup> --minutes N` (at most 240) keeps a setup loaded between requests; it replaced `LC_PIN`, which had no end and held the 3090 from 12-13 to 12-24. A failed start holds the service with the cards empty until `lc resume`, except a start without card memory, which is tried 3 more times first (2026-11-06: the first `uncensored` build failed HyperQwen's verify and Vivarium waited 2 minutes, until lcd was restarted): check a new model with `verify.sh --no-server` in a container without GPUs first; its only failure must be "torch cannot see a CUDA GPU". A switch costs 1.5-2 minutes (measured live
on 10-24: to main 84-85 s, to big 104 s, to swarm 113 s). The RTX 5060 Ti is not part of that: the bench measured a
4B swarm on it beside main at no cost to main, but at the 4B's quality, so no text setup uses it.

### Image (since 2026-10-29)

The owner, 2026-10-29: image generation "on the local box as a 4th option", "the strongest model available", "only
on the 5060". So `image` is its own lane, not a fourth setup in the switching sense: it never touches the 3090s, so
an image job neither waits for a switch nor causes one, and text work goes on beside it. One image at a time, high
first. The first image job starts ComfyUI on the card (`lc-image start`), which first stops the ancient-works matchers
that otherwise hold it (`matcher-5060ti`, `matcher-roma-5060ti`; the owner agreed they give way); `LC_IMAGE_IDLE`
(300 s) after the last image the setup stops and the matchers start again. The model files do not fit beside them.

Why Qwen-Image-2.1 (research note in the sigma-logscale project, `research/04-image-model-5060ti.md`): on the
Artificial Analysis text-to-image arena (10-29) the strongest open models that fit 16 GB are FLUX 3 Image Klein (1043)
and Qwen-Image-2.1 (1042), level; Qwen's is not gated, has ComfyUI's own workflow, and its line leads on rendered text,
which mockups need. The workflow is ComfyUI's (`benchmarks/image_qwen_image_2_1_t2i.json`: 25 steps, cfg 1, euler)
less its optional prompt rewriter, since Claude writes the prompt. FLUX 3 Klein (layout boxes) is a candidate second
model once its licence is accepted: a download and another workflow.

Install once (as the service's account): `server/localcompute/lc-image-install` builds the `lcimg-comfy` image
(ComfyUI at the newest master, PyTorch for CUDA 12.8 or 13 by the driver) and fetches the three files with their
Hub checksums into `/opt/llm/engines/models/image/`. The account needs `sudo systemctl stop/start` for the matcher
units. Not yet run on the box.

## Callers

**Claude** (Claude Code, every project): the MCP server `server/localcompute/lc-mcp`, registered once with
`claude mcp add --scope user localcompute -- python3 <repo>/server/localcompute/lc-mcp`. Its tools:

| Tool | Does |
|---|---|
| `ask` | one question to main or big, with local files inlined; waits for the answer (up to 5 minutes, then a job id) |
| (each of ask, swarm, implement) | `priority: high` when the owner is waiting on it: next after what runs now |
| (swarm, implement) | `public: true` for code that is public anyway: its text shows on the swarm page (below); needs a git repository whose commit is pushed, and sends only tracked files |
| `swarm` | packs a folder (git-tracked files), sends it, starts a swarm job: a bug hunt, or a brief of what to look for; `verify` adds main's check |
| `implement` | packs a folder, sends a spec and a test command; the implementation agent edits a sandboxed copy until the tests pass |
| `loop` | packs a folder, sends a goal (and a check command); the implementation agent works on it pass after pass until the check passes, a pass says the goal is met, or never (until cancelled or its passes run out) |
| `loop` | packs a folder, sends a goal, a check command and `until`/`passes`: the implementation agent works on it pass after pass (see Jobs, loop); `job` shows its passes, `cancel` stops it with the patch so far |
| `steer` | corrects or directs one of your running loops: every later pass is told it first |
| `job` | a job's state and result: an answer, findings (saved in full to `~/.cache/localcompute/`), or a patch file with the command that applies it |
| `status`, `cancel` | what is loaded, what runs and waits with expected starts; cancel a job |

The tool descriptions carry the measured numbers, so Claude can judge when a hand-off pays. The local models are
weaker than Claude: a patch is a proposal Claude reviews, swarm findings are leads.

**GrokBot** (on its VPS, tailnet tag `grokbot`): the tailnet policy already lets it reach the box's ports 8080 and
8081 and nothing else, and `tailscale serve` forwards both to lcd. It talks to the OpenAI-compatible door:

- base URL `http://<the box's tailnet name>:8080/v1`, header `Authorization: Bearer <GrokBot's token>`
- `model`: `main` (default; any unknown name means main), `swarm` or `big`
- `POST /v1/chat/completions` (streaming works), `GET /v1/models`
- normal priority only: its token is not marked high

Its swarm and implement jobs (the `/jobs` API below) wait for the owner's approval, the owner's rule of
2026-10-17: the owner's phone gets the request with its id, and `lc approve <id>` or `lc cancel <id>` answers it.
Its chats need no approval.

**The owner and scripts**: the `lc` CLI (`server/localcompute/lc`, linked into the PATH on the Mac and the box):
`lc status`, `lc queue`, `lc jobs`, `lc job <id>`, `lc ask "..." [--setup big] [--file F] [--high]`, `lc cancel <id>`, and with the admin
token `lc approve <id>`, `lc pause [--stop]`, `lc resume`, `lc load <setup>`. The address and tokens live in
`~/.config/localcompute/` (`url`, `token`, `admin-token`), or `LC_URL`, `LC_TOKEN`, `LC_ADMIN_TOKEN`.

## HTTP API

Every request but `/health` carries a bearer token.

| Request | Does |
|---|---|
| `POST /v1/chat/completions`, `GET /v1/models` | OpenAI-compatible; waits (up to 30 min) for its setup to be loaded; `X-Priority: high` (or `"priority": "high"`) for a token marked high |
| `POST /uploads` | body: a `.tar.gz` (at most 64 MB, 512 MB unpacked) of the files a job works on → `{"upload": id}`; only its uploader can use it |
| `POST /jobs` | `{"kind": "chat", "setup", "messages", "thinking", "max_tokens"}`, `{"kind": "swarm", "upload", "brief", "glob", "areas", "verify"}` `{"kind": "implement", "upload", "spec", "test_command", "protect", "attempts", "max_turns", "test_timeout"}` or `{"kind": "loop", "upload", "goal", "check", "until" (check, done or never), "passes" (20; at most 10,000), "max_turns" (a pass, 40), "protect", "test_timeout"}`, each with `"priority": "high"` or `"normal"` (default); swarm and implement also `"public": true` and `"label"` (the page's name for it) |
| `GET /jobs`, `GET /jobs/<id>[?wait=N]` | the caller's own jobs (a queued one with its `position` and `starts_in_s`, a running one with `ends_in_s`); `wait` holds the request up to N s (at most 600) for the job's end |
| `POST /jobs/<id>/steer` | `{"text"}`: the loop's caller corrects or directs it; every later pass is told it first, before its own notes (up to 20 kept; 409 once the loop has ended) |
| `GET /jobs/<id>/agents[?since=N]` | the job's agents at work, as they happened: each scout, check and attempt's events with real relative paths and text (view.py's trace, kept in memory for the last 100 jobs). The job's caller only, not even an admin: switchboard's canvas shows a caller its own local agents with it (2026-10-26) |
| `POST /jobs/<id>/cancel`, `POST /jobs/<id>/approve` | approve: admin only |
| `GET /status` | loaded setup, drain, switches, expected lengths, and the queue in expected order with expected starts and ends (other callers' jobs without ids or content) |
| `GET /view[?since=N&pv=M]` | the swarm page's view (below): the lab, every job shaped by its policy, the events after `since`, the minimaps when they changed since `pv`; tokens with the `view` scope or admins |
| `POST /admin/pause` (`{"stop": true}` frees the GPUs), `/admin/resume`, `/admin/load` | admin only |

## Jobs

- **chat**: one request to a setup, thinking on by default (8,192 thinking tokens, then the answer).
- **swarm**: the bench's best setting. The folder's text files matching `glob` are cut into areas of about 440
  lines (at most 100), and the scouts (`scout.py`, rules 2: report as you go, a read that would overfill the 64k
  context is refused) work through them with only as many at once as 85% of the server's KV pool holds at 40k each
  (`pool_fit`). With all 100 at once every model spent its time reading conversations again: 4.5 times slower and
  fewer finds. No thinking (it found no more for three times the noise), whole context (rolling context lost on every
  model). Reports within 3 lines of each other are one finding; the result lists the most-reported first.
- **verify** (a swarm job's `verify`): after the swarm, a child job on main checks each finding against the 50 lines
  around it, thinking on, and the swarm job ends with a verdict on each, confirmed findings first. Nothing is dropped:
  in the bench the check confirmed 45 of the 57 real planted bugs it was shown, and about a third of what it confirmed
  among other reports was real, so the verdict ranks, it does not prove ([serving-bench.md](serving-bench.md), Swarm).
  It costs a switch and some minutes.
- **implement**: the implementation agent, the local model as a tight implementation agent working from a spec,
  checked by tests it may not edit. Tools: list, read, search, write a file, edit a file (exact text, once),
  `run_tests`, finish. `finish` is refused until the tests have passed since the last change. Test files are
  protected by default (`tests/*`, `test_*.py`, `*_test.py`, `conftest.py`, `*.test.*`, `*.spec.*`; `protect`
  replaces the list). Thinking on, 4,096 tokens a turn, 60 turns, 128k context. `attempts` (1-4) run in parallel on
  separate copies; the first to pass wins and the others stop. The result is a unified diff of the files the agent
  changed (`git apply` or `patch -p1`), the end of the last test run and the agent's summary; when nothing passed,
  every attempt's diff. The bench's best use of the 27B was retrying against tests until an attempt passes (12 of 14
  held-out tasks); `run_tests` in the loop is that retry.

- **loop** (2026-10-26, the owner: "I want them to be able to continuously loop over a problem"): the implementation
  agent on a goal, pass after pass, in the loop's own sandboxed copy of the project, which keeps every pass's changes.
  Each pass starts fresh: it is told the goal, every earlier pass's one-line summary (with the check's result), the
  notes the last pass left (its `note` tool) and the last check's output; it takes one step, leaves notes, and ends
  with `finish(summary, done)`. After each pass lcd runs the check (`check`, in the tests' sandbox). The loop ends
  when the check passes (`until: check`, the default with a check), when a pass says done (`until: done`, the default
  without one), or never (`until: never`): until it is cancelled or reaches `passes`; also after three passes in a row
  where the model failed. Between passes the job goes back in its setup's line (`created` set to now), so other work
  and setup switches get their turn: a loop never holds the box. With a check, the usual test files are protected.
  Its folder keeps its copy, notes and history, so a loop running when lcd restarts goes on from its last finished
  pass. Cancelled or done, the result is every pass (`history`), the last notes and check, and the patch of all its
  changes (`patch -p1`). Loops need the implement scope and are held for approval where implement jobs are
  (GrokBot's). The swarm page shows a loop as one job whose agents are its passes; its notes stay in the caller's
  trace (`GET /jobs/<id>/agents`) only. A pass is told its turns up front ("one area, not the whole project") and,
  four turns before its last, to write its notes and finish; one that still leaves none gets notes listing what it
  read. Its caller can steer it (`POST /jobs/<id>/steer`): the first real loops (2026-10-27) made one harmful change
  (removed the only decode of a URL segment, calling it a second one) and fixed a bug that was not there (a Workers
  API it took for async), and kept building on them; told to put them back, the next pass does.

**The tests' sandbox.** `run_tests` runs the test command under bubblewrap: the project at `/work`, read-only `/usr`
and the few `/etc` files Python needs, its own `/tmp`, no network, no other process, no `/home`, `/opt`, `/var` or the
service's state, in a systemd scope of at most 512 tasks and 8 GB, with a time limit (default 600 s). The box's
system Python 3.14 and pytest are there; project packages are not.

## Scheduling

One setup is loaded at a time. Each job kind has its setup (implement and verify: main; swarm: swarm; chat: the one
named). A setup runs its own queue in order, high priority first, main up to 8 seats (an implement job takes one per
attempt), swarm and big one job at a time. Running work is never stopped. When work for another setup waits:

- if the loaded setup has nothing queued, the service switches as soon as what runs has finished;
- if the loaded setup keeps getting work, it keeps taking it (work for one setup is batched, no switch between two
  of its jobs) until the other work has waited 10 minutes (`LC_MAX_WAIT`); then it **drains**: it takes no new work,
  finishes what runs, and the service switches. So no caller waits behind another for long, and a switch is not paid
  for every job.
- **High priority** (`"priority": "high"` on a job, `X-Priority: high` or `"priority": "high"` on a door chat): high
  work for another setup starts the drain at once instead of after 10 minutes, so it runs next, after what is running
  now. Between setups, high work goes first, the oldest of it; the loaded setup's own high work still starts during a
  drain for someone's normal work. Tokens marked high (Claude's) and admins may send it; GrokBot's is not marked, or
  everything it sends would be high (`lcd.py token set <name> --high|--no-high` changes that, the secret kept).
- **Backfill.** During a drain, work for the loaded setup still starts if it is expected to end before the longest
  running job (with 30 s to spare): the switch waits for that job anyway, so the short work costs the waiting setup
  nothing. A quick question to main while a long implement job holds it for a switch is answered at once.

How long work takes comes from the service's own history: a job kind's median over its last 20 done jobs once it has
5, until then the bench's numbers (chat 90 s, implement 15 min, a 100-area swarm 30 min, a check 10 min); switch
times are the median of the last switches to that setup. `GET /status` plays the rules forward from those numbers:
every job running (expected end) and queued (place in its setup's line, expected start), in expected order, with
the loaded setup, any drain and the last switches. It is the feed for a live view of the lab's work; other callers'
jobs appear there without id, summary or caller unless the token is an admin's. `lc queue` prints it as a table.
The expected starts are estimates: backfill can start work sooner, and real lengths vary.

Idle on swarm or big for 15 minutes (`LC_IDLE_RETURN`), the service goes back to main, so a chat finds main loaded.

**Held.** If the loaded server stops without the service stopping it (the thermal guard stops the 3090s' servers at
88 C, or a crash), the service holds: chats get 503, jobs wait, the owner's phone is told, and nothing loads until
`lc resume`. Restarting after a heat stop is a human decision, as it always was. A setup that starts but never answers is
stopped before the hold, so GPU jobs go on. Why: on 2026-12-28 the hung `main` container stayed up for 16 hours and
four waiting jobs took it for a loaded model.

**The bench comes first.** While a `bench-*` container (the serving bench's) or the old production servers run, the
service loads nothing and waits. To run a bench: `lc pause --stop`, bench, then `lc resume`.

## The swarm page

The owner's site shows the lab at work, read-only (2026-10-25: "a swarm view of the local agents just showing their
activity"; the page and its Worker are `~/code/projects/swarm-view`). `server/localcompute/view.py` keeps what the page
draws: every agent (each scout of a swarm, each attempt of an implement job, each of the 27B's checks, each chat job,
each conversation through the door), the files they read, the queue with expected starts, and the jobs and door
chats of the last day. A small feeder on the box (`lc-feed`, in swarm-view) reads `GET /view` every second with a
token that may do nothing else, and sends one frame every two seconds over one outbound WebSocket to a Cloudflare
Durable Object, which fans it out to viewers. Nothing reaches the box from outside.

What leaves depends on the job:

| Policy | Who | What the page gets |
|---|---|---|
| shape (default) | every job not marked public | states, counts, line ranges, numbered files in numbered folders (`d01/f003.py`), verdicts, pass or fail, tool names; no text of any kind (no lines, findings, diffs, test output, prompts, answers, search patterns, folder or file names) |
| public | a swarm or implement job sent with `"public": true`, by a token marked public (Claude's; the owner's as admin) | the job's folder name, relative paths, the first 40 lines of each read, findings, diffs, the end of each test run, the check's reasons |
| hidden | every job of a token set `--visibility hidden` | nothing: in the queue as a "private job" with its setup and state |

Door chats are never public: a conversation shows as an agent thinking and the names of the tools it calls. Every
string is scrubbed twice (absolute paths, addresses, host names, e-mails, key-shaped strings), in lcd and in the
feeder, and the page sets it as text. A session (the page's "run") starts when work starts and ends 90 s after the
last agent stops; between sessions the page replays the last public one. `lcd.py token set <name> --show-as Claude`
names a caller on the page (Claude's and GrokBot's tokens are named; others show no caller).

## Security

- Tokens are random (`lc_` + 43 characters), stored only as SHA-256 hashes in `/etc/localcompute/tokens.json`
  (mode 600). `lcd.py token add <name> [--admin] [--approve swarm,implement] [--scopes ...]` prints a new one once.
  Four exist: Claude's (high, public), GrokBot's (its swarm and implement jobs held for approval), the owner's (admin) and the swarm page feeder's (view only).
- A caller sees only its own jobs and uploads; `/status` shows other callers' work without ids or content.
- The swarm page gets only what `/view` shapes (above). Its feeder's token has only the `view` scope (no chat, jobs
  or uploads); the feeder runs as a throwaway systemd user that can read nothing but its two credentials.
- lcd listens on 127.0.0.1 only. The tailnet reaches it through `tailscale serve` on 8080/8081: members, and
  `tag:grokbot` by the tailnet policy, which allows it nothing else on the box.
- Content is kept only while a job needs it: uploads for a day, job results for 7 days; workspaces are deleted when
  a job ends. The chat request log (`/var/lib/localcompute/requests.log`) holds who, which setup, the token counts
  and the time, never content.
- Model-written code runs only inside the tests' sandbox.

## Operations

| What | Where |
|---|---|
| Service | `localcompute.service` (runs `/opt/llm/localcompute/lcd.py serve`, as the admin account with the docker group); `journalctl -u localcompute` |
| Code | `server/localcompute/` → `/opt/llm/localcompute/` (with `server/bench/scout.py`) |
| Setups | `lc-setup start <setup> <port>`, `stop`, `running`, `gpu-busy`; containers `lc-main`, `lc-swarm`, `lc-big` on 127.0.0.1:8101-8103; engine logs saved to `/var/lib/localcompute/setup/` when a setup stops |
| Image | `lc-image start <port>`, `stop`, `running`; container `lcimg-comfy` on 127.0.0.1:8104 (not `lc-`: `lc-setup stop` removes every `lc-` container); units it stopped in `/var/lib/localcompute/image-yielded`; tokens need the `image` scope (`lcd.py token set <name> --scopes chat,swarm,implement,image`) |
| State | `/var/lib/localcompute/` (jobs.db, jobs/, uploads/, requests.log) |
| Thermal guard | `server/thermal/hwtemps-log`: a 3090 at 88 C stops any `lc-*` or `bench-*` container (since 2026-10-24; the bench's ran unguarded before) |
| Production containers | `hyperqwen-single-1` and `hyperqwen-c-single-1` stay stopped, restart policy `no` (they held one card each; the service needs both) |

| Swarm page feeder | `lc-feed.service` (`/opt/hive/lc-feed.py`, its venv; credentials `/etc/hive/token`, `/etc/hive/lc-token`); installed from swarm-view's `feed/install-lc-feed.sh` |

Deploy: copy `server/localcompute/*` and `server/bench/scout.py` to `/opt/llm/localcompute/`, then
`sudo systemctl restart localcompute`. A running model server survives the restart (`KillMode=process`) and the new
lcd adopts it.

## Tests

The GPU job runner has its own test, `analysis/tests/test_gpu.py` ([gpu-jobs.md](gpu-jobs.md), Tests).

`analysis/tests/test_localcompute.py` runs lcd end to end with a stub `lc-setup` that starts stub OpenAI servers
answering with scripted tool calls: no model, no GPU, about two minutes (needs bubblewrap, so it runs on the box). 111
checks: tokens, the hold while the bench runs, the idle setup, the OpenAI door plain and streamed, a switch to big
and back, chat jobs, a swarm with main's check (main → swarm → main), globs, the implementation agent (a protected
test file refused, finish refused before the tests pass, the patch applying with `patch -p1`), the sandbox (no
`/home`, no `/opt`, no network), GrokBot's approval and the owner's ping, job and upload privacy, cancel, a setup
that stops on its own (held, 503, resume), priority (who may send it, the door's header and field, `token set`),
batching, a drain at once for high work, backfill of a short job and a door chat but not of a long job, a setup's
line with high work first, the plan's order and its run in that order (main → big → swarm → main), the queue's view
per caller, the swarm page's view (a poller keeps every `/view` answer of the whole run: no text, file name or prompt
of a job not marked public ever appears in them, nor a token; a public job's lines and findings do; a hidden caller's
jobs never show; the feeder's token can do nothing else; sessions end after quiet), the image lane with a stub
ComfyUI and a stub `lc-image` (off until image work; started once, never by a switch, main staying loaded; ComfyUI
gets the model's workflow with the job's prompt, size and seed; the PNG comes back; the card goes back after idle;
cancel interrupts; a token without the image scope is refused; the MCP tool saves the PNG where asked), and the MCP
server over stdio. Run it with `LC_SANDBOX_SCOPE=1` to use the
systemd scope as the service does.

## Not done, on purpose

- No web search for the scouts or the agent: they read what they are given. (keenable.ai or the VM's SearXNG, if a
  job needs it.)
- The implementation agent runs tests with the system Python only: no project dependencies, no other languages yet.
- No text setup on the 5060 Ti (above); it holds the image lane, and the matchers when that is off.
- Images from text only: Qwen-Image-2.1 also edits images (up to 10 references, masks); not wired up yet.
- GrokBot's side (its software and how it calls models) is configured by the owner: the base URL and its token are
  all it needs.
