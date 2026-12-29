# GPU jobs: the box as extra compute

Status (2026-12-26): live. Any session on dev can rent one of the AI box's graphics cards for a stated time and run any
command on it. Nothing else can hold a 3090.

```
lc run --minutes 30 --gb 12 -- python train.py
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

## Rentals and the guard (2026-12-26)

The owner, 2026-12-26: "We need to abstract away people's ability to pin stuff on there ... They need to be able to rent
it for a specified period of time ... It can't just be infinite because then agents start refusing to do stuff that I
asked because oh it's not free. Well it's not even being used."

What the logs of 12-13 to 12-26 showed. The queue was fine: on no day did jobs hold the 3090 Ti for more than 38% of it.
What went around the queue was the problem:

| What happened | What stops it now |
|---|---|
| `LC_PIN=qwen4` kept a model on the 3090 from 12-13 to 12-24; sessions passed "the 3090 is pinned" on to each other | the setting is gone; `lc warm <model> --minutes N`, at most 240 |
| Sessions ran `ssh aibox 'CUDA_VISIBLE_DEVICES=2 nohup ...'`, mostly for foundry3d | their login sessions cannot open the 3090s |
| Queue jobs landed on cards they were not given: on 12-26 a job on the 3090 Ti started Chrome, Chrome drew on the 3090, and qwen4, loading there, ran out of memory | a job can open only its own card's device files |
| That one failed load held the model service, all models refused, until someone resumed it | a load without card memory is tried 3 more times, a minute apart, before it holds |
| A session asked qwen4 something every few seconds for 9 hours; a waiting job got no turn for 41 minutes | after 5 minutes of waiting, the job gets the card between two answers |
| `lc cards` named an idle model as the holder, and sessions read that as taken | it says `FREE for a job` |

```
 lc run --minutes N        gpu rent --minutes N        lc warm qwen4 --minutes N
 (from dev)                (a program on the box)      (keep a model loaded)
        \                         |                         /
         v                        v                        v
      +-------------------- one line for the cards --------------------+
      |  a card is given for N minutes, and comes back at the first of: |
      |  the command ends | N minutes are over | 15 min at 0% while     |
      |  someone waits (a warm model: 30 min without a question)        |
      +----------------------------------------------------------------+
                                  |
            the job can open its own card's device files, no others
                                  |
        3090 Ti                 3090                     5060 Ti
           ^                      ^                         ^
           +---- gpu-guard -------+                         |
   ssh sessions cannot open them;                 not guarded: tells, voices,
   an unrented process is stopped                 lip reading, matchers use it
   within about 25 s and told why                 directly, as before
```

**Why 15 minutes at 0%**: in the 61 jobs over 10 minutes long from 12-13 to 12-26, the longest stretch at 0% was 8 minutes
(Blender's processor work between renders). A shorter limit would have stopped real work.

**The guard** (`gpu-guard.service`, root) closes the 3090s to the `claude` account's login sessions and looks every 5 s for
processes on them that have no rental. It leaves alone rented jobs, lcd's model containers and the owner's own account. The
owner's tools (`bench-*` and `hyperqwen-*single-1` containers, `comfyui@` and `llama-server` units) may stay up to 480 minutes. `sudo gpu-guard --look` shows what it
would stop. What it stopped shows in `lc cards` for a day and stays in `/opt/llm/gpu/guard.log`.

**What it does not close**:
- The `claude` account has passwordless sudo on the box, so a session that sets out to stop the guard can. Only taking that
  away would make it a wall.
- `lc extend` and `lc warm` can be asked for again and again. The idle rules are the backstop.
- Over ssh, CUDA work now falls onto the 5060 Ti, which nothing guards.
- The guard sees CUDA processes. One that only draws (OpenGL, Vulkan), started with `systemd-run` or docker outside a job,
  is not seen.

**foundry3d** starts ComfyUI and Blender through `rented-python` and `rented-blender`, set in the box's
`~/.foundry3d/foundry3d.toml`. That file also says `gpu = "rented"`: otherwise foundry3d guesses a card from free memory
and logs the guess, and on 12-26 its log named the 3090 Ti while the rental ran on the 3090. Blender runs on ComfyUI's card (`--beside foundry3d`): a second rental would wait for a card
while the first one holds it. ComfyUI's rental ends when foundry3d stops it after 10 idle minutes.

`nvidia-smi` in the `claude` account's ssh sessions is a wrapper (`nvidia-smi-any-session`, installed as
`/usr/local/lib/session-bin/nvidia-smi`, which only that account's `~/.bashrc` puts on the path), because the real one can
no longer see the 3090s from there. Keep it out of `/usr/local/bin`: docker copies the first `nvidia-smi` on its own path
into every GPU container as `/usr/bin/nvidia-smi`. Why: on 2026-12-28 `main` got the wrapper instead of the program, the
wrapper called itself without end, and `main` never came up. `/usr/local/bin/nvidia-smi` is now a link to the real one.

## How it works

```
 dev: no GPU, 8 CPU threads                     AI box
+-----------------------------+      +--------------------------------------------------+
| project folder              |      | /opt/llm/work/<project>/                         |
|                             |  1   |   a copy of the folder; what a job makes there   |
| $ lc run --minutes N -- <cmd> ----->   (.venv, downloads, outputs) stays              |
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
| `lc run --minutes N [--gb 8] [--cards 1] [--mem 12] -- <command>` | copies the project to the box, queues for a card with that much memory, runs the command in the same subfolder, prints the job id, its state and the last 20 log lines. Returns after `--wait` seconds (100) even if the job is still going |
| `lc run --pull out ...` | also copies `out` back when the job has ended |
| `lc run --dir <folder> ...` | names the project folder on dev when the shell is not in it (a Bash call's `cd` does not always carry over) |
| `lc run --at /opt/llm/lipread ...` | runs in a folder that already lives on the box; nothing is copied |
| `lc cards` | each card and who holds it, then the jobs running and waiting |
| `lc wait <id>` | blocks until the job ends (up to `--secs`, 6900), then prints its state and log end; its exit code is the job's. Run it in the background to be told when a long job ends |
| `lc log <id>` | the end of a job's log now |
| `lc extend <id> <minutes>` | more time before the limit stops the job |
| `lc stop <id>` | stops a job and frees its card |
| `lc warm <model> --minutes N` | keeps a model loaded between requests, at most 240 minutes; `lc warm --off` ends it |
| `lc pull <path>...` | copies paths from the project's box folder back to dev |

Exit codes of `lc wait`: 0 done, the command's own code when it failed, 124 stopped at its time limit, 75 still going.

What is left behind when copying to the box: `.git`, `node_modules`, `__pycache__`, `.venv`, `venv`, and anything
listed in a `.gpuignore` file at the project root (rsync exclude patterns). Nothing on the box is deleted by a copy.

## Rules, each with its story

1. **A card is free only when nothing is on it**: no job holds it, no model is loaded on it, and no other process
   uses more than 300 MiB of it. The queue never stops what it did not
   start; since 12-26 the guard does, on the 3090s. Why: 2026-10-10, side work sent to
   cards the owner's agents were using cut their speed; "never share a card" has been the rule since. On 12-01 the
   map matcher holds 562 MiB of the 5060 Ti all day, so that card shows as "busy outside the queue" until the
   matchers move onto the queue.
2. **Cards are tried fastest first**: 3090 Ti, 3090, then 5060 Ti, the first one with `--gb` of memory. Why:
   11-30, every session's GPU work landed on the 5060 Ti. "Smallest card that fits" would rebuild that pile-up.
3. **Every job has a time limit** (`--minutes`, required since 12-26, at most 480; before that 60 by default, at most 2880). Five minutes before the end the log
   says so (for jobs longer than 10 minutes); `lc extend` renews; without it the job is stopped and its card freed. Why: the owner, 12-01, wants an
   expiry that asks whether to continue and releases on silence; on 11-29 a model server a session had started and
   forgotten held the 5060 Ti into the next day.
4. **Jobs wait in line.** A newer job never takes a card that an older waiting job would fit on, so a big job is
   not starved by small ones; a small job still passes a big one onto a card the big one cannot use.
5. **Models give way when idle.** The model service (lcd) keeps nothing loaded when idle (`LC_IDLE_SETUP=`), stops
   a model after 10 idle minutes (`LC_IDLE_UNLOAD=600`), and stops an idle model when a job waits for its cards: at once,
   or for `qwen4` and `uncensored` 5 minutes after the last answer. Why: the owner, 11-30: "the 27b does not need to stay loaded. The models rarely make use of
   them at all." An answer is never cut off, but since 12-26 a
   job that has waited 5 minutes gets the card before the model's next question.
6. **A model request waits while a job holds a 3090 it needs.** The two-card setups take both 3090s, so one job on
   either blocks them; `qwen4` takes the 3090 alone and loads beside a job on the 3090 Ti (`gpu busy qwen4`, 12-13); a chat through the door gives up after 30 minutes. Loading the 27B took 102 s and 212 s in the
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
lc run --minutes 20 -- 'python3 -m venv .venv && .venv/bin/pip install -r requirements.txt'
lc run --minutes 60 --gb 12 -- .venv/bin/python train.py
```

Checked on 12-01: the venv is created and kept between jobs. Not checked: installing PyTorch into a fresh venv on
Python 3.14 (the one real CUDA run used lip reading's existing venv). Large downloads share the home internet line:
one at a time, rate-capped (`server/localcompute/capped-pull`); `pip` has no cap of its own.

## Where things are

| What | Where |
|---|---|
| The dev command | `server/localcompute/lc` (linked into the PATH on dev; the `run`, `cards`, `wait`, `log`, `extend`, `stop`, `pull` subcommands) |
| The box script | `server/localcompute/gpu` → `/opt/llm/localcompute/gpu` |
| The guard | `server/localcompute/gpu-guard` → `/opt/llm/localcompute/gpu-guard`, `gpu-guard.service` |
| Jobs and logs | `/opt/llm/gpu/jobs/<id>/job.json` and `log`, kept 14 days |
| Project folders | `/opt/llm/work/<project>/` |
| A job's process | `gpu-<id>.service` (`systemctl status`, `journalctl -u`) |
| The model service's part | `lcd.py` (`leaving`, `unload`, exit code 75 from `lc-setup start`), `lc-setup` (`gpu-busy`, `gpu-wanted`) |
| Settings on the box | `/etc/systemd/system/localcompute.service.d/compute-first.conf` |
| Backups of what was replaced | `/opt/llm/localcompute/*.bak-20261201-gpujobs`, `/usr/local/sbin/hwtemps-log.bak-20261201-gpujobs` |

Undo 12-26: `sudo systemctl disable --now gpu-guard`, `sudo systemctl revert user-1001.slice`, put back the
`*.bak-20261226-rent` files (`gpu`, `lcd.py`, `~/.foundry3d/foundry3d.toml`), remove `/usr/local/bin/nvidia-smi`, restart
`localcompute`.

Undo 12-01: remove the settings file, put the backups back, `sudo systemctl daemon-reload`, restart `localcompute` and
`hwtemps`.

## Tests

- `analysis/tests/test_gpu.py` (on the box: it starts real systemd units, with a stub `nvidia-smi` and a stub
  `docker`): 22 checks of card order, the line, a card something else uses, a model on the 3090s, the time limit,
  extend, stop, a failing command, a job killed from outside, a heat stop.
- 12-26: `test_gpu.py` has 41 checks (rentals, the device limits, idle release, `gpu rent`, the guard), and
  `analysis/tests/test_warm.py` 14 (warm times, a job's turn, the memory retry); it runs anywhere in about a minute.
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
- **A one-card setup for the 27B**, which would leave a 3090 for jobs while a model answers.
- **Jobs without a card**: every job takes one card slot, even one that only needs the box's 32 CPU threads.
- **An MCP tool**: sessions call `lc run` through Bash.
- **The box and the repository have drifted**: the box's `lcd.py` has no image lane and its heat guard has ComfyUI
  stops the repository lacks. The 12-01 changes were applied to both sides separately; they were not reconciled.
