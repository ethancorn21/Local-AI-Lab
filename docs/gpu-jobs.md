# GPU jobs: the box as extra compute

Status (2026-12-01): live. Any session on dev can run any command on one of the AI box's graphics cards.

```
lc run --gb 12 -- python train.py
```

Run it from the project folder. Call `lc` bare: no pipe after it and no `cd` before it, because `lc` is one of the
sandbox's doors and a door only opens for a plain call. `lc run -h` lists the rest.

## Why

The owner, 2026-11-30: "Claude has a tendency to not use the compute instead favoring the dev server to do CPU bound
computational tasks ... it never seems to use the 3090s but instead always favors the 5060ti." That day both 3090s
were full and 0% busy (the 27B model sat loaded for 5 days with an empty queue) while the 5060 Ti ran at 98%. The
cause was the wiring, not the sessions: the 3090s could only be reached as a language model, freeing them needed a
token that lives on the Mac, and the 5060 Ti was the only card a session could take without asking. Dev itself is an
8-thread Xeon from 2015 with no GPU.

The owner, 2026-12-01: "Look start simple. Most of all we want the cloud models to start utilizing the compute in
projects instead of being cpu bound in the dev server all the day." So: one command, one small script, and the model
service changed only enough to give the cards up.

## How it works

```
 dev: no GPU, 8 CPU threads                     AI box
+-----------------------------+      +--------------------------------------------------+
| project folder              |      | /opt/llm/work/<project>/                         |
|                             |  1   |   a copy of the folder; what a job makes there   |
| $ lc run --gb 12 -- <cmd> --------->   (.venv, downloads, outputs) stays              |
|                             | copy |                                                  |
|                             |  2   | gpu  (server/localcompute/gpu)                   |
|                             ------->   one systemd unit a job: gpu-<id>.service       |
|                             | start|   waits in line for a free card that fits,       |
|                             |  3   |   runs <cmd> seeing only that card,              |
| id, state, last 20 log lines<-------   stops it at its time limit                     |
|                             | wait |                                                  |
|                             |  4   | cards, tried in this order:                      |
| out/ (with --pull out)      <-------   RTX 3090 Ti 24 GB, RTX 3090 24 GB,             |
+-----------------------------+ copy |   RTX 5060 Ti 16 GB                              |
                                     |                                                  |
                                     | lcd (the model service): a model sits on both    |
                                     |   3090s only while something uses it             |
                                     +--------------------------------------------------+
```

## Commands

| Command | Does |
|---|---|
| `lc run [--gb 8] [--cards 1] [--minutes 60] [--mem 12] -- <command>` | copies the project to the box, queues for a card with that much memory, runs the command in the same subfolder, prints the job id, its state and the last 20 log lines. Returns after `--wait` seconds (100) even if the job is still going |
| `lc run --pull out ...` | also copies `out` back when the job has ended |
| `lc run --dir <folder> ...` | names the project folder on dev when the shell is not in it (a Bash call's `cd` does not always carry over) |
| `lc run --at /opt/llm/lipread ...` | runs in a folder that already lives on the box; nothing is copied |
| `lc cards` | each card and who holds it, then the jobs running and waiting |
| `lc wait <id>` | blocks until the job ends (up to `--secs`, 6900), then prints its state and log end; its exit code is the job's. Run it in the background to be told when a long job ends |
| `lc log <id>` | the end of a job's log now |
| `lc extend <id> <minutes>` | more time before the limit stops the job |
| `lc stop <id>` | stops a job and frees its card |
| `lc pull <path>...` | copies paths from the project's box folder back to dev |

Exit codes of `lc wait`: 0 done, the command's own code when it failed, 124 stopped at its time limit, 75 still going.

What is left behind when copying to the box: `.git`, `node_modules`, `__pycache__`, `.venv`, `venv`, and anything
listed in a `.gpuignore` file at the project root (rsync exclude patterns). Nothing on the box is deleted by a copy.

## Rules, each with its story

1. **A card is free only when nothing is on it**: no job holds it, no model is loaded on it, and no other process
   uses more than 300 MiB of it. The script never stops what it did not start. Why: 2026-10-10, side work sent to
   cards the owner's agents were using cut their speed; "never share a card" has been the rule since. On 12-01 the
   map matcher holds 562 MiB of the 5060 Ti all day, so that card shows as "busy outside the queue" until the
   matchers move onto the queue.
2. **Cards are tried fastest first**: 3090 Ti, 3090, then 5060 Ti, the first one with `--gb` of memory. Why:
   11-30, every session's GPU work landed on the 5060 Ti. "Smallest card that fits" would rebuild that pile-up.
3. **Every job has a time limit** (`--minutes`, 60 by default, at most 2880). Five minutes before the end the log
   says so (for jobs longer than 10 minutes); `lc extend` renews; without it the job is stopped and its card freed. Why: the owner, 12-01, wants an
   expiry that asks whether to continue and releases on silence; on 11-29 a model server a session had started and
   forgotten held the 5060 Ti into the next day.
4. **Jobs wait in line.** A newer job never takes a card that an older waiting job would fit on, so a big job is
   not starved by small ones; a small job still passes a big one onto a card the big one cannot use.
5. **Models give way when idle.** The model service (lcd) keeps nothing loaded when idle (`LC_IDLE_SETUP=`), stops
   a model after 10 idle minutes (`LC_IDLE_UNLOAD=600`), and stops an idle model within about a minute when a job
   waits for its cards. Why: the owner, 11-30: "the 27b does not need to stay loaded. The models rarely make use of
   them at all." A model that is answering or has work queued is never stopped.
6. **A model request waits while a job holds a 3090.** Every model setup takes both 3090s, so one job on either
   blocks them all; a chat through the door gives up after 30 minutes. Loading the 27B took 102 s and 212 s in the
   two loads measured on 11-30 and 12-01.
7. **A job may use 12 GB of the box's main memory** unless `--mem` says otherwise; the box has 30 GB.
8. **The heat guard stops jobs too**: a card at 88 C for a minute, or the CPU at 95 C, stops the jobs on that card
   (`gpu stop-card`, called by `server/thermal/hwtemps-log`), and the card stays off the line for 30 minutes.
   Why: without the rest the next waiting job would start on the hot card at once, while the guard stays latched
   until the card has cooled below 73 C.
9. **At most 2 GB is copied to the box** unless `--big` says otherwise; the refusal names `.gpuignore`. Why: 12-01,
   the where-was-this-filmed project is 29 GB, most of it data a job does not need, and a copy that long outlasts
   a Bash call while printing nothing.

## Packages and downloads

A job runs as the box's `claude` user in its project folder with the box's own Python (3.14, no `uv`). Make the
environment inside the folder on the first run and it stays:

```
lc run -- 'python3 -m venv .venv && .venv/bin/pip install -r requirements.txt'
lc run --gb 12 -- .venv/bin/python train.py
```

Checked on 12-01: the venv is created and kept between jobs. Not checked: installing PyTorch into a fresh venv on
Python 3.14 (the one real CUDA run used lip reading's existing venv). Large downloads share the home internet line:
one at a time, rate-capped (`server/localcompute/capped-pull`); `pip` has no cap of its own.

## Where things are

| What | Where |
|---|---|
| The dev command | `server/localcompute/lc` (linked into the PATH on dev; the `run`, `cards`, `wait`, `log`, `extend`, `stop`, `pull` subcommands) |
| The box script | `server/localcompute/gpu` → `/opt/llm/localcompute/gpu` |
| Jobs and logs | `/opt/llm/gpu/jobs/<id>/job.json` and `log`, kept 14 days |
| Project folders | `/opt/llm/work/<project>/` |
| A job's process | `gpu-<id>.service` (`systemctl status`, `journalctl -u`) |
| The model service's part | `lcd.py` (`leaving`, `unload`, exit code 75 from `lc-setup start`), `lc-setup` (`gpu-busy`, `gpu-wanted`) |
| Settings on the box | `/etc/systemd/system/localcompute.service.d/compute-first.conf` |
| Backups of what was replaced | `/opt/llm/localcompute/*.bak-20261201-gpujobs`, `/usr/local/sbin/hwtemps-log.bak-20261201-gpujobs` |

Undo: remove the settings file, put the backups back, `sudo systemctl daemon-reload`, restart `localcompute` and
`hwtemps`.

## Tests

- `analysis/tests/test_gpu.py` (on the box: it starts real systemd units, with a stub `nvidia-smi` and a stub
  `docker`): 22 checks of card order, the line, a card something else uses, a model on the 3090s, the time limit,
  extend, stop, a failing command, a job killed from outside, a heat stop.
- `analysis/tests/test_localcompute.py`: 10 more checks, 124 in all: an idle model leaves for a waiting job and is
  not reloaded while it waits, a chat waits while a job holds a 3090 and is answered after, a load that loses the
  card to a job is put off without a hold or a ping, and with no idle setup the cards stay empty, load on the first
  chat and empty again after `LC_IDLE_UNLOAD`.
- On the real cards, 12-01, from sandboxed calls on dev: a job needing 20 GB made the idle 27B leave and ran on the
  3090 Ti with CUDA; two jobs took the two 3090s and a third waited, then ran; `lc ask` loaded the 27B again and
  was answered; a helper session given only the pointer line from `~/code/projects/CLAUDE.md` ran a GPU script
  through `lc run` with no failed command (two helpers without the line ran it on dev, found no card, and stopped
  to ask); the heat guard's stop ended a running job; a job run bare from a subfolder of a real git project
  ran in the matching box subfolder and its result file came back; a 29 GB folder was refused.

## What it changed for other projects

- **The where-was-this-filmed project (tells)** asked the 3090 model for its picture clue only when that model was
  already loaded, and otherwise started its own copy on the 5060 Ti. With nothing loaded when idle it would have used
  the 5060 Ti every time. Its box script (`tells/box/eye_ask.py`, `/opt/llm/tells/eye_ask.py`) now also asks when
  nothing is loaded and no job holds a 3090, and waits 7 minutes for the load. Backup: `eye_ask.py.bak-20261201`.
- **Subterra's page** reads "loading the vault's model" whenever no model is loaded, which is now the idle state.
  Its turns still go through: the door loads the model, and its calls wait 4 minutes and retry. Not changed.

## Not done

- **The 10-minute idle stop was not watched on the box.** It passes the stub test; on the box only the stop for a
  waiting job was seen.

- **A lease for hands-on work**: a session that wants a card for a while runs a job with `--minutes` and extends it.
  There is no wrapper that keeps one card across several separate commands.
- **The existing 5060 Ti users** (voices, map matchers, lip reading, the picture models) still take that card
  directly. The queue sees them and stays off the card; it does not manage them.
- **A model that is never idle** keeps its cards: a job waits until the model has nothing running or queued.
- **A one-card setup for the 27B**, which would leave a 3090 for jobs while a model answers.
- **Jobs without a card**: every job takes one card slot, even one that only needs the box's 32 CPU threads.
- **An MCP tool**: sessions call `lc run` through Bash.
- **The box and the repository have drifted**: the box's `lcd.py` has no image lane and its heat guard has ComfyUI
  stops the repository lacks. The 12-01 changes were applied to both sides separately; they were not reconciled.
