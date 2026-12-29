# AI Lab

The GPU server, the model it serves, the isolated VM the coding agents work in, how the two are connected and secured,
and what is planned. Internal addresses, VLAN numbers, account names and keys are left out on purpose.

Related notes:
- [How the harness works](how-it-works.md): the guide to the agent system, start here.
- [Agent harness reference](agent-harness.md): every rule with its reason, tests, decisions, commands.
- [Experiments](experiments.md): what was measured and what it decided.
- [Model choice](model-choice.md), [thinking-effort A/B](effort-ab.md), [type-1 log triage model](type1.md): the long
  write-ups.
- [History](history/): the first build, team mode's first run, the detailed changelog.

## Overview

| Part | Role |
|---|---|
| AI box (trusted network) | The GPU server. Model servers listen on localhost only. |
| Harness VM (isolated lab network) | The agents' own machine: the harness, the driver, the projects, a search engine for web research. |
| Link | SSH tunnels from the VM to the AI box, one per model port. The tunnel key can forward only the listed ports. |
| Operator | Laptop to VM over SSH (`agent-watch`, loop control), Telegram (replies to plain requests), or the telecloak app (start/stop, confidential projects); laptop to AI box for administration. |
| Claude | The architect: turns the operator's intent into goals and harness rules, and administers both machines through its own accounts. |

## Hardware (AI box)

| Item | Now | Notes |
|---|---|---|
| CPU | Intel i9-14900KF | Unstable under Windows (suspected Raptor Lake degradation). P-cores capped, power limited to 125 W. No hardware errors under Linux so far. |
| GPU 0 | RTX 3090 24 GB (used), slot 1 (PCIe 4.0 x16) | Agent c (vLLM), since 2026-10-06. 275 W cap since 2026-10-11 (stock 350; 300, then 250 before). Its memory chips sit under the backplate, so it needs air on the back. |
| GPU 1 | RTX 5060 Ti 16 GB, a PCIe 3.0 x1 slot | Agent b (llama.cpp), since 2026-10-02. Stock 180 W. The x1 link only slows loading: the model stays in the card's memory. |
| GPU 2 | RTX 3090 Ti 24 GB, slot 3 (PCIe 4.0 x4) | Agent a (vLLM). 275 W cap since 2026-10-11 (350, 300, then 250 before). |
| RAM | 32 GB DDR5 | Upgrade as a 2-stick kit, not 4 sticks (two DIMMs per channel slows DDR5). |
| Board | MSI PRO Z790-P WIFI | Slot 1 PCIe 5.0 x16 (CPU), slot 3 PCIe 4.0 x4 (chipset), the rest PCIe 3.0 x1. GPU numbers follow the PCI bus and change when cards move, so every service picks its card by UUID. |
| PSU | EVGA SuperNOVA 1300 G2 (single rail, 6 PCIe power sockets) | Enough for all three cards with the caps. |
| Network | Onboard NIC, DHCP from the core switch | A reservation keyed on the MAC. Netplan sends the MAC as the DHCP client ID (`dhcp-identifier: mac`): the default ID follows the NIC's PCI path, which changed when the GPUs moved. |
| Storage | 1.8 TB NVMe, LVM | Root 200 GB, a separate volume for models, ~50 GB free for snapshots. |
| Chassis | Open frame (since 2026-10-02), CPU water cooler | Risers for three cards planned. |

### Power and heat

- **Limits at boot.** A service sets the CPU and GPU power limits, reads them back, and fails if they did not take;
  the model servers depend on it, so nothing ever serves uncapped.
- **Temperature guard.** Every 15 s it logs CPU and per-GPU temperature, power, fan and throttle flags. It alerts the
  phone when a card sits at 83 C for 2 minutes, throttles, or runs its fan at 95% for 5 minutes. A card at 88 C for a
  minute gets its model server stopped; the CPU at 95 C stops all of them.
- **Observed** with all three cards busy (2026-10-06, 24 GB cards at 300 W): 3090 67 C at 44% fan, 3090 Ti 64 C at
  77%, 5060 Ti 68 C at 61%, no throttling.

## Operating system

- Ubuntu, headless (no desktop: frees VRAM).
- NVIDIA's open driver from Canonical-signed packages, so Secure Boot stays on.
- Docker with the NVIDIA container toolkit. The AI box has no host firewall, so every service binds to 127.0.0.1.

## Model serving

**Since 2026-10-24:** the [local-compute service](local-compute.md) serves the two 3090s: one setup at a time (main: the 4-bit 27B across both cards; swarm: Qwen3.6-35B-A3B; big: Flash-Next IQ3_S), chosen by the [serving bench](serving-bench.md), called by Claude (MCP), GrokBot and scripts (HTTP). The production servers described next are stopped (restart policy `no`); this is how they ran until 2026-10-17.

**Production (until 10-17):** Qwen3.8-27B, 4-bit (W4A16 AutoRound), on vLLM with the HyperQwen patches, in Docker: one copy on the
3090 Ti (port 8080) and one on the 3090 (8081). The second copy is its own compose project (`hyperqwen-c`,
[override](../server/vllm-hyperqwen/docker-compose.c.yml)) with its own env file and compile cache. The model is a
hybrid: most layers use linear attention with a fixed-size state and only 16 use full attention, so context memory
grows slowly.

| Setting | Value |
|---|---|
| Speed | ~106 tok/s with short prompts, ~99 at ~52k tokens of context (benchmark, 3090 Ti at 350 W). Agent sessions at 300 W: median 94 on the 3090 Ti, ~80 on the 3090 (first half hour, different tasks) |
| Speculative decoding | MTP, 3 draft tokens, 69% accepted, ~3.1 tokens per step |
| Context | 150k per request, 200k tokens of KV cache in total |
| Prefix caching | 94% of prompt tokens served from cache in agent sessions |
| Vision | Up to 8 images per request |
| Thinking | Effort xhigh; 16k tokens per response, ended with a short wrap-up sentence instead of a bare end tag ([why](experiments.md#thinking-cap)) |
| Quality | Perplexity +1.27% against an 8-bit reference on the lab's own code |

### Benchmarks on the 3090 Ti (2026-09-27)

llama.cpp generation speed (tok/s) at 0 / 32k / 64k tokens of context:

| Quant | Speed | Largest context that fits (no MTP / MTP) | KL divergence vs 8-bit |
|---|---|---|---|
| IQ4_XS | 49 / 40 / 34 | 262k / 196k | 0.031 |
| Q5_K_M | 38 / 32 / 28 | 131k / 82k | 0.0105 |
| Q6_K | 34.5 / 29 / 25 | 114k | 0.0087 |

| Engine | Speed short / long | Prompt reading | Quality vs 8-bit |
|---|---|---|---|
| **vLLM HyperQwen (chosen)** | **106 / 99 tok/s** | ~1,110 tok/s | +1.27% perplexity |
| NInfer-3090 | 65 / 55 tok/s | ~860 tok/s | about +0.8% |
| llama.cpp IQ4_XS + MTP | 63-72 / 56-65 tok/s | ~1,500 tok/s | KL divergence 0.031 |

Splitting one model across two cards speeds a single request up only 16-35% (the cards sync over PCIe twice per
layer); two separate copies give twice the work. So the lab runs one model copy, and one agent, per card.

### Second card: RTX 5060 Ti (2026-10-01)

- It runs the same dense 27B (IQ4_XS, all on the card, 114k window) at ~28 tok/s, as the second agent of team mode.
- A mixture-of-experts model (Qwen3.6-35B-A3B) ran three times faster (84 tok/s) but wrote clearly weaker code and
  kept rewriting the human's acceptance criteria ([experiments](experiments.md#a-mixture-of-experts-model-on-the-rtx-5060-ti)).
- Speed follows memory bandwidth divided by the bytes read per token: the dense model reads all ~14 GB per token, the
  mixture-of-experts model only its ~3B active parameters.
- Server: `llama-5060ti.service` ([config](../server/llama.cpp/llama-5060ti.service)), pinned to the card and the
  P-cores. The 5060 Ti cannot share a model with the 24 GB cards (the model splits across 2 or 4 identical cards only).
- Image matcher (2026-10-11): while frontpage is stopped the card runs `matcher-5060ti.service`
  ([server](../server/matcher/server.py), [unit](../server/matcher/matcher-5060ti.service)) on port 8091:
  MatchAnything-ELoFTR (Hugging Face `zju-community/matchanything_eloftr`, Apache-2.0), a pretrained matcher across
  image kinds, for ancient-works' automatic plan fitting after two failed methods (a vision model's invented points;
  ink against relief, 231-2204 m off). The unit conflicts with `llama-5060ti`: starting one stops the other.
  First check: an old plan of Maiden Castle against the OS six-inch sheet, 633 matches in 0.9 s, 20-53 m from the
  owner's hand fit.
- RoMa matcher (2026-10-11 night): `matcher-roma-5060ti.service` ([server](../server/matcher/server_vismatch.py),
  [unit](../server/matcher/matcher-roma-5060ti.service)) on port 8092, MatchAnything-RoMa through the `vismatch`
  package (venv `/opt/llm/matcher-roma`), same `/match` contract as 8091. Measured on ancient-works' 21 hand fits:
  11 of 21 placed, none wrong (inlier fraction >= 0.3, rotation within 10 deg of a multiple of 90), where ELoFTR
  placed 7; ~4 s per window pair vs ~1 s. Both matchers fit on the card together; both conflict with `llama-5060ti`.
  RoMa samples its matches, so inlier counts vary a few percent between calls.

### Ports and tunnels

Each model server listens on localhost on the AI box and appears at the same port on the VM through its own SSH tunnel
(`llm-tunnel@<port>`, [example](../harness/system/llm-tunnel@.service.example)). Adding a model is one allowlist entry
on the AI box plus one tunnel unit on the VM, with no firewall change.

| Port | Service |
|---|---|
| 8080, 8081 | lcd, the local-compute service (since 2026-10-24; before: vLLM on the 3090 Ti and on the 3090). `tailscale serve` forwards both to the tailnet, where the policy lets GrokBot reach these two ports only |
| 8101-8103 | the service's setups (main, swarm, big), one at a time, localhost only |
| 8082 | llama.cpp on the 5060 Ti (stopped 2026-10-10 for the Clef-flash test below) |
| 8083 | Clef-flash 9B decision model, 8-bit, on the 5060 Ti: temporary, for the Ancient Works Finder re-ranker test (`/opt/llm/clef`) |
| 8090 | Reserved: the type-1 log triage model |
| 8700 | The lab console ([dashboard/](../dashboard/README.md)), on the AI box's localhost; the operator's Mac reaches it through its own SSH tunnel |

### Lessons from serving

1. Measure placement, don't assume: each GB of model offloaded to system RAM cost ~14 ms per token.
2. 4-bit is the right trade for an agent: 8-bit halves the speed for about 1% perplexity.
3. A bigger context only helps if the workflow uses it.
4. The server's own metrics (speculative acceptance, cache hits, preemptions) are the best health check.

## Network and security

- **Segmentation.** The AI box is on the trusted network; the harness VM is in an isolated lab network. The firewall
  allows only VM to AI box over SSH. The model API is never exposed.
- **The tunnel key does one thing:** forward the listed model ports, from the VM's address only, with no shell.
- **The lab console** shows the agents' work to the operator without a shell anywhere: the VM pushes over SSH to a
  forced command that can only hand lines to the console, and the Mac's key can only forward to the console's port.
  Agent text is rendered as text only; the page refuses foreign `Host` headers and cross-site requests
  ([details](../dashboard/README.md#security)).
- **Separate identities** for the operator, Claude, the model service, the tunnel and the agents, so every action in
  the auth log is attributable and each can be revoked on its own.
- **The agents' permissions on their VM:** `sudo apt-get` (root-equivalent there, a deliberate choice) and web
  research through a local search engine whose results are labelled untrusted. Locking down the VM's internet access
  was considered and decided against: the network isolation is the boundary.
- **Requests to the human.** The bot token and keys live on the AI box, never on the VM the agents control; the VM
  can only call a relay ([details](agent-harness.md#requests-to-the-human)). Messages are plain text, encrypted only
  for projects marked confidential. The agent writes them, so they are treated as untrusted.
- **Supply chain.** The agent harness once replaced itself at runtime with a renamed package, so self-updates are off
  and versions pinned. Python packages are pinned with hashes; model weights come only at pinned revisions with
  checksums.

## Harness VM

- Ubuntu 24.04, 6 vCPU, 15 GB RAM, 48 GB disk.
- Services: the model tunnels, SearXNG (localhost only) for web search, a text extractor for fetched pages.
- Tools: the Pi coding agent with the lab's extensions, the driver and its helpers, the operator tools, Playwright.
- After a reboot the tunnels, the relay client and SearXNG come back by themselves; the agent loops
  (`agent-team start`) and the frontpage preview (a loop that serves `main` after every merge) are started by hand.
- frontpage mirror (`harness/tools/frontpage-mirror`, a systemd timer every minute, comes back after a reboot):
  pushes frontpage `main` to a private GitHub repository when it changes, with a deploy key that can write to that
  one repository only and never force-pushes. The human pulls it on the Mac and runs it there (`frontpage-up`).

## Projects

| Project | What | Status |
|---|---|---|
| sshreport | An sshd log analyzer, the first loop test | Done 2026-09-25 |
| hollowdeep | A browser game, three design versions (dungeon crawler, twin-stick, top-down looter shooter) | v3 in progress; ~7,400 lines of code, ~12,200 of tests after ~40 hours |
| frontpage | A personal reading feed ranked by a local embedding model, with no algorithm pits. The first team-mode project | Goal met 2026-10-04 (64 tasks, ~8,100 lines of code, ~12,000 of tests); new sprint since the operator's reviews |

## Plans

- **The 5060 Ti** goes to the SIEM work and the type-1 log triage model when that starts.
- **Less idle time in team mode:** a streamed plan; later a bigger model on both 24 GB cards for planning (the 3090
  Ti's x4 chipset link would slow a model split across the two).
- **Open-frame rig** with risers for three cards; re-check temperatures after the move.

## Changelog

The full day-by-day record: [history/changelog-detailed.md](history/changelog-detailed.md).

| Date | Change |
|---|---|
| 2026-12-29 | `main` starts again: the sessions' `nvidia-smi` wrapper had ended up inside the GPU containers and called itself forever ([gpu-jobs.md](gpu-jobs.md), The guard). A setup that hangs while starting is now stopped, so it no longer keeps the 3090s from the jobs in line (`analysis/tests/test_lc_setup.sh`). |
| 2026-12-26 | The 3090s can only be rented for a stated time ([gpu-jobs.md](gpu-jobs.md), Rentals and the guard): `--minutes` is required, a job can open only its own card, ssh sessions cannot open the 3090s, `gpu-guard` stops unrented processes, `LC_PIN` is gone and `lc warm <model> --minutes N` replaces it. |
| 2026-12-13 | Qwen4-35B-A3B as lcd setup `qwen4` on the RTX 3090 alone, beside GPU jobs on the 3090 Ti (`gpu busy qwen4`); Qwen Code's Web Shell on dev uses it over Tailscale HTTPS. |
| 2026-12-01 | Doorbell gets a second key: `garden@dev` (svc on dev, `from="10.0.20.20"`, forced command) so the writing site's publisher on dev can ping the phone when a publish fails or stalls (`info`, plain, project `garden`). |
| 2026-12-01 | The box as extra compute ([gpu-jobs.md](gpu-jobs.md)): `lc run -- <command>` runs any command from dev on a free card (a line, a time limit, the 3090s first); the model service keeps nothing loaded when idle and gives its cards to a waiting job; the heat guard stops jobs on a hot card. |
| 09-24 | Project start: the Windows box repurposed for a local coding agent. |
| 09-25 | Headless Ubuntu, llama.cpp serving the model, the harness VM and its tunnel; Pi chosen; the first autonomous loop. |
| 09-26 | Session ledger, journal archive, enforced hand-over, vision. |
| 09-27 | RTX 3090 Ti in; power limits at boot; vLLM HyperQwen in production; agents may split tasks, install packages, research the web. |
| 09-28 | Hand-over at 120k; projects start from `GOAL.md`; requests to the human; experiments on hand-over notes, Pi vs Oh My Pi, two agents per GPU. |
| 09-29 | The doorbell becomes an encrypted two-way relay (telecloak); type-1 log triage started. |
| 09-30 | Hang handling; the thinking-effort experiment built. |
| 10-01 | Thinking-effort results; RTX 5060 Ti in; "refactor first, then add". |
| 10-02 | Team mode; frontpage, the first team project; pinned per-project Python packages; per-GPU temperature alerts. |
| 10-03 | No more unit tests: end-to-end, integration and golden tests only. |
| 10-04 | `agent-watch` rebuilt; `PITFALLS.md` split from the journal (14k tokens read at start-up instead of 63k); critical-path scheduling and prep for idle agents. |
| 10-05 | Model choice test: the 27B stays; capped thinking now ends with a wrap-up sentence. |
| 10-06 | Request deadline and required recommendation; `GOAL.md` numbers as intuition; one project per GPU; thinking cap back to 16k; takeover; plain-text requests answered in Telegram; second RTX 3090 in, agent c on it (`agent-team add`); both 24 GB cards at 300 W; OS updates on both machines; `agent-watch` status line reads task name, then sprint done · being built · not started. |
| 10-07 | The lab console: one web page with every agent live, its task, requests, the sprint board and the hardware; message agents and answer requests from it ([dashboard/](../dashboard/README.md)). Same day: one pytest summary line ("2 failed, 4 warnings") crashed the shipper and took every agent off the console for 4.5 hours; now a line the shipper cannot read costs that line only, and a reconnect no longer wipes the page. Then: vivid labels per kind of event and a state chip per agent, a dark brown theme, and a Timeline view (the sprint's file changes per agent as a node canvas, click for the diff). Prep no longer prepares a task just handed over. Deadlocks: 256 and 257 waited for each other (a merge of either alone left `main` red) and all three agents sat idle 4 hours, noticed only because the GPU fans went quiet. Now tasks that wait on each other go to one agent, which builds them together; a task set blocked with no request open is set back in progress; and a stall net tells the human and starts work when every agent has waited 15 minutes with nothing asked ([agent-harness.md](agent-harness.md#the-rules-enforced-by-the-driver)). Evening: idle agents attack the bottleneck - any idle agent takes over a parked claim (its holder builds another task), a dependency on a task that was never written makes the session write it, and an idle agent carves the unstarted work out of the task another agent is building, as new tasks it builds at the same time ([agent-harness.md](agent-harness.md#the-rules-enforced-by-the-driver)); the board reads whole task files (it showed 238 "ready" while it waited). |
| 10-08 | The lab console's labels become foil stickers (Espresso & Foil): a chrome rim around a pastel foil per kind of event, a sheen that loops on whatever is happening now, agents' letters as chrome-rimmed coins; test results in the timeline drawer use red and green instead of the request and answer colours. Then the test bottleneck ([experiments.md](experiments.md#test-quality-what-the-tests-catch)): one test run per task instead of three, after `main` is merged in; results kept by code, so the next task's baseline is read, not run; timing tests out of every ordinary run, run on `main` in the background after each merge, a failure opens task 998 for the next free agent; tests must use the product the way the human does (frontpage: in a browser), enforced at verify ([agent-harness.md](agent-harness.md#done-checks)). Refactor map cards 2 and 8: every tool reads a task's status the same way, a check after each session tells the agent which task lines the driver cannot read, the format guide shows the real lines, and the repo has a one-page guide for agents that change it ([CLAUDE.md](../CLAUDE.md)). |
| 10-10 | Clef-flash (Cloudflare's 9B decision model) on the 5060 Ti in place of its llama.cpp server, as a re-ranker test for the Ancient Works Finder. Team driver: a sync conflict an idle agent can never take to a session is resolved by the driver: a stale copy of a task main has finished takes main's version, and an agent with no claim that still conflicts is reset to main (backup branch kept). Why: frontpage agent b sat 10 h idle, 766 commits behind main, on one stale task file. Later: the planning task no longer waits for other agents' files (ancient-works' re-plan after a GOAL.md change waited 2 h on another agent's tasks, all of which list a test file), and a prep or carve session's watcher now ends with its session (the session runner had overwritten its pid: nine of agent a's kept running). |
| 10-11 | Telegram off on the lab VM by the owner's choice (`~/.agent-kit/doorbell-off`): requests are answered on the console; ancient-works request 001 had sat 2.5 hours on Telegram unseen. A task blocked on the human no longer holds its files, so the other agent can build on them meanwhile ([agent-harness.md](agent-harness.md#the-rules-enforced-by-the-driver)). Decided the same night: the per-agent team layer gives way to a lead model that dispatches the workers for every project and GPU ([lab-v2.md](lab-v2.md)). Phase 1 built and deployed by morning: `lab` (the lead's commands: board, run a job, cancel, stop, message, answer, inbox, journal), job mode in the loop (a worker builds only its job's task until done, blocked or 3 sessions without a commit, then reports and waits; while a lead's lock is fresh, workers without a job wait instead of picking), and a Lead page on the console. Claude leads ancient-works. At 05:20 the VM's disk filled (pytest's kept runs and the agents' temp folders, 13 GB in /tmp) and both jobs stopped; now each loop's temp files live in a folder the loop empties every iteration. |
| 10-11 | RoMa matcher unit on the 5060 Ti (port 8092, vismatch) next to ELoFTR: 11 of 21 hand fits placed, none wrong. |
| 10-13 | Re-measure of where a card's day goes ([experiments.md](experiments.md#re-measure-after-the-test-gate-change)): after the 10-08 test-gate change, tests are 8% (frontpage) and 12% (ancient-works) of the day, not 31.5%; the model works 70-75% of it. Background verify, per project (`BG_VERIFY=1`): the driver's test gate runs in a worktree of its own while the agent starts its next task; a failed run brings the task back after the current one ([agent-harness.md](agent-harness.md#the-rules-enforced-by-the-driver)). |
| 10-17 | The agent harness scrapped ("a piece of junk") for one local-compute service with three setups (big, main, swarm); the production servers stopped for the serving bench that picks them ([serving-bench.md](serving-bench.md)). |
| 10-24 | The serving bench decided (main: the 4-bit 27B across both 3090s with 1 MTP draft and sparse Mamba checkpoints; swarm: the 4-bit A3B with scouts capped to the KV pool; big: Flash-Next IQ3_S on a hand split). The local-compute service runs in place of the production servers on ports 8080/8081 ([local-compute.md](local-compute.md)): a queue that loads one setup at a time, the OpenAI-compatible door for GrokBot (its agent jobs wait for the owner's approval), MCP tools for Claude (ask, swarm, implement), an implementation agent that edits a sandboxed copy until the caller's tests pass, and the thermal guard now stopping the service's and the bench's containers on a hot 3090. Later the same day: fans fitted (CPU package under the same GPU load: average 82 C, 95th percentile 89, at most 91, from 89, 95 and 100); the 27B's check of swarm reports rewritten after it dropped a third of real bugs as "guesses about intent" (45 of 57 planted bugs confirmed, from 31); the service gains high priority (Claude's and the owner's tokens: next after what runs), backfill during a drain, work a switch was made for going first, and expected starts for every queued job in `/status` and `lc queue`, the feed for a live view. |
| 10-25 | The lab's work goes public, read-only: the owner's swarm page (swarm-view, a Cloudflare Worker) shows every agent of the local-compute service at work, fed by `GET /view` through one outbound WebSocket from the box (`lc-feed`). Every job shows as its shape (states, counts, numbered files, no text) unless its caller marked it public, for code that is public anyway; a caller can be hidden entirely. A swarm's expected end before its first scout finishes is now counted in waves of scouts ([local-compute.md](local-compute.md), The swarm page). |
| 10-29 | Image generation, the local-compute service's fourth option: Qwen-Image-2.1 on ComfyUI on the RTX 5060 Ti alone, its own lane beside the text setups (no switch), started on the first image job and stopped after 5 idle minutes, when the card goes back to the ancient-works matchers; Claude's `image` MCP tool writes the prompt and saves the PNG ([local-compute.md](local-compute.md), Image). Chosen from a local agent's research, checked against the Artificial Analysis arena. Not yet installed on the box. |
| 11-06 | A fifth setup, `uncensored`: huihui-ai's abliterated Qwen3.8-27B in main's 4-bit format, on main's arm, for the owner's research chats; the webchat (Open WebUI with a private SearXNG) is its front door, its token's chats high so they drain main at once, and the setup lingers 5 minutes after the last answer before Vivarium's main comes back. Dev reaches the box over ssh for the first time (its own key, the sandbox's ssh door). `capped-pull`: docker pulls at a capped rate |
| 11-30 | `main` reads pictures (`VISION=1`, the vision tower's weights in host RAM, up to 8 images a request): the owner, "allow the 3090s to also be the gpu box", since every picture job had gone to the 5060 Ti and found it busy. Cache pool 849,790 -> 843,454 tokens. First caller: tells' vision clue, through the door with its own chat-only hidden token, only while main is loaded (it never causes a switch); 3.7 s a question, and on 80 pictures level with the 5060 Ti's llama.cpp build. |
