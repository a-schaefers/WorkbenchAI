# Contributing

For people and the agents working for them. Most fixes come from a user's orchestrator agent (in
Claude Code or OpenCode) that hit a bug in WorkbenchAI. The agent patches the bug locally first,
then offers the fix here when it is good for everybody. Read the whole page before your first change.

## 1. For everybody, or just for you?

Decide this first, and say which in the commit and the pull request.

- **For everybody**: a bug, a false result (a report, a count or a check that says something
  untrue), a crash or a doc that is wrong. Also a security, host or provider compatibility, or
  performance fix that any user would want, whatever their hardware, supported OS or model.
  WorkbenchAI is **feature-complete** as of 2.6.7-3. New features aren't planned upstream and belong
  in a local patch of your own (below). Upstream fixes never hard-code a model, a server, a path or
  a machine. Models come from OpenCode's config and the router, and hardware is measured.
- **Just for you**: a preference, a local path, a default that suits your machine, a workflow
  taste. Keep it as a local patch (below).

When in doubt, keep it local and open an issue describing the problem, not the patch.

## 2. Local patches

A marketplace install (the README's quickstart) can't keep a change. Claude Code re-clones its copy
on every update, and `wb update` refuses while that copy has local changes, after saving them under
`$WB_HOME/rescued/<time>/`. Move to a clone you own, once:

```sh
wb patch init            # a full clone at ~/.local/share/workbench/source (--dir, or WB_SOURCE)
```

`wb patch init` carries over any changes the marketplace copy had as the first patches. It points
Claude Code's marketplace, `wb` and the `/workbench` skill at the new clone, and refreshes the
plugin. Then run `/reload-plugins` in Claude Code.

A developer's clone needs no init. Run `git switch -c local --track origin/main` in it (a `local`
made without `--track` gets that upstream from the next `wb update` or `wb patch init`). Run from a
developer's clone, `wb update` also checks Claude Code's git marketplace copy, if there is one, and
refuses the same way over its changes (saved first). `git am` takes them into your clone, and
`claude plugin marketplace add <your clone>` makes your clone the marketplace, which is never
re-cloned.

OpenCode's own install (`opencode plugin add …`) can't keep a change either. OpenCode replaces that
install when it updates, and `wb patch` refuses there. Clone this repository and run `bin/wb setup
--opencode` in the clone. The plugin then runs the clone's `wb`, and you work on `local` there. The
plugin's own code still loads from OpenCode's install while OpenCode's `plugins` entry names that
install (`wb doctor` says which copy loads). For a change to `opencode-plugin/`, remove that entry
from OpenCode's config and run the clone's `bin/wb setup --opencode` again. That loads a copy of the
clone's committed `opencode-plugin/`, which `wb update` refreshes.

A patch is a commit on branch `local`, with a scope trailer:

```sh
git -C <the clone> commit -a -m "Short subject" --trailer "Scope: me"        # or "Scope: everybody"
wb patch list            # each patch, oldest first, with its scope; uncommitted changes; pr/ branches
wb patch drop <commit>   # remove one (nothing changes if the others no longer apply without it)
wb patch check <commit>  # its own tests on plain upstream: has upstream fixed it another way?
```

`wb update` keeps the patches. It fetches upstream and rebases `local` onto upstream in a scratch
worktree, never in the live tree. It drops a patch upstream already has and reports `landed
upstream, dropped from local`. It drops a patch whose own pull request merged, however upstream
reworded or squashed it, and reports `your pull request #<n> merged: dropped the local patch`
(`wb patch send` recorded the pull request, and `wb update` asks GitHub). It keeps and rebases a
patch amended after it was sent. What upstream has of that patch merges away, and the rest stays a
patch.

If a patch no longer applies, or an untracked file sits on a path the rebased patches add, `wb
update` changes nothing and names the patch or the file. Resolve it by hand, or drop the patch. The
tip before each rebase is kept at `refs/workbench/before-update`, with its reflog listing the
earlier ones.

`wb patch check <commit>` applies only the patch's tests to plain upstream and runs the ones it
added, each by its directory's runner (`mod/`'s through claude, `opencode-plugin/`'s through
OpenCode's Bun, `kernel/`'s props). When they pass there, upstream likely fixed the same thing
another way, and you may drop the patch. A skipped test is no pass, and `wb patch check` drops
nothing itself. Give every patch a test: `wb patch list` marks a patch that has none `(no test)`.

A change under `mod/` reaches Claude Code only once committed, through `wb update`, which copies the
clone's HEAD into the plugin cache. Then run `/reload-plugins`.

`wb` runs from this clone, so an edit takes effect at once. Edit while no task runs (`wb status`),
and commit only what passes its tests.

## 3. Offering it upstream

1. **Search first**: `gh issue list --repo a-schaefers/WorkbenchAI --state all --search
   "<words from the error>"`. Comment on an existing issue rather than opening a second.
2. **Open an issue** with the matching form (bug, feature, docs), filled from real output: the
   commit, `wb doctor`, `wb patch list`. `gh issue create --repo a-schaefers/WorkbenchAI
   --web` opens the chooser. An agent without a browser writes the form's fields, in its order,
   under its labels as `### ` headings, into `--body-file`.
3. **Prepare the branch**: `wb patch upstream <commit> --name <slug>` makes branch `pr/<slug>`
   from fresh upstream main in its own worktree (`$WB_HOME/upstream/<slug>`), with only that
   commit cherry-picked, and copies `.github/pull_request_template.md` to
   `$WB_HOME/upstream/<slug>.md`. It runs the patch's own tests there and writes each command and
   its last line into that file (`Tests run by wb: …`, or `not run` and why). It adds a
   `Workbench-Driver:` trailer to the branch's commit, naming the tool and model that prepared it:
   Claude Code, OpenCode, another orchestrator agent (`other`), an agent or a terminal. It prints
   the suites to run, the template's sections still unfilled, `no Scope trailer` when the commit
   has none, the one `wb patch send` line and gh's state.
4. **Test it there** (section 4), and fill in every section of the body file (keep `wb`'s lines).
   Read the body file as the public text it becomes, and take out local paths, hostnames and
   project names.
5. **Send it**:
   ```sh
   wb patch send <slug> --title "<the commit's subject>" --body-file <the body file it printed>
   ```
   `wb patch send` forks the repository (unless it is yours), pushes `pr/<slug>` to the fork and
   opens the pull request (`--draft` for a draft). It refuses, sending nothing, while the branch has
   uncommitted changes, or the body is empty or still the template. A commit whose trailer is
   `Scope: me` is named in the dialog that asks you. A failed step says what is done already, and
   running `wb patch send` again goes on from there. Put `Closes #N` in the commit message's body.
   Once the pull request merges, the next `wb update` drops the local patch and removes
   `pr/<slug>`, its worktree and its body. If it is closed unmerged, `wb update` keeps the patch
   and says so once.

**Asking before a send.** What your orchestrator agent sends to this repository (an issue, a
comment, a fork, a push, a pull request, `wb patch send`) goes as Settings' *Posting to GitHub*
says. Daily, the default, holds each post in an outbox and asks you once a day, at your first typed
turn: `Send all` or `Not today`. Automatic sends at once. Never keeps the fix a local patch. Tell
the orchestrator agent "don't ask me about GitHub posts" and it remembers. It writes
`never ask: github` in How you work, which Settings shows as Automatic.

"Ask me before each one" writes `always ask: github`. Then in Claude Code the workbench plugin holds
every such command and asks you in a dialog. The dialog shows the command and, for `wb patch send`,
the title and the body's start. The GitHub plugin's tools that write here ask the same. "Send it"
lets that one command through. While you are away on the web chat, a held send waits for you.
Inside Claude Code, `wb patch send` itself refuses a send that mode asks about when no dialog
approved it, for example when the plugin isn't loaded.

Working in your own clone of this repository (its `origin` this repository) isn't gated, because a
developer is at work there, not a user's orchestrator agent. Claude Code's own copy of the plugin
(under `~/.claude/plugins/`) is no developer's clone, and is gated.

In OpenCode the workbench plugin asks in a form in the session instead. The orchestrator agent
sends with its `workbench_patch_send` tool, which shows you where the send goes, the title and the
body's start. The tool sends only when you pick "Send it" there. OpenCode's auto-accept answers
permission asks, never this form, so it can't say yes for you. With no OpenCode window open on the
session (`opencode run`), nothing is asked and nothing is sent. A `wb patch send` the orchestrator
agent types in its shell is turned to the tool, and `wb` itself refuses a send from inside OpenCode
without the form's yes.

Another orchestrator agent (neither Claude Code nor OpenCode) has no dialog or form to ask in. In
Daily its posts wait in the outbox. Where each send is asked, its `wb patch send` sends nothing.

Wherever a send is refused or nothing can ask, run `wb patch send` in a terminal of your own.

**gh setup.** `wb patch send` sends through [gh](https://cli.github.com), GitHub's CLI. `wb
doctor`, `wb patch upstream` and a refused send say gh's state and the next step. That is the
install line for your system (GitHub's own instructions), then `gh auth login --hostname github.com
--git-protocol ssh`. With `https` in place of `ssh`, also run `gh auth setup-git`, which edits your
global git config. A change to `.github/workflows/` over https needs
`gh auth refresh -h github.com -s workflow`. Your orchestrator agent never handles your token, so
you run the login yourself. In Claude Code type `! gh auth login …`. OpenCode's `!` runs a command
with no terminal to ask on, so in OpenCode use its terminal pane (ctrl+x t) or a terminal of your
own. The GitHub plugin for Claude Code (or a GitHub MCP server in OpenCode) is not needed for any
of this.

**No GitHub account?** You don't need one. `wb patch zip` writes your patches on `local` (or the
commits you name) as a .zip in `~/Downloads`, else `$WB_HOME/patches/out/`. The .zip holds a
`git format-patch` file per commit and a README.txt naming the upstream commit they apply to. Email
it to adam.schaefers@icloud.com, or send it any way you like. `wb` sends nothing. The patch files
name the commit's author as your git config has it, so edit their `From:` lines first to change
that.

With a developer's clone and no `wb patch`, take the same steps by hand: fork, a branch from
`origin/main`, the commit, the tests, and `gh pr create` with the filled-in template as its body.

Never run `scripts/ship.sh`. It is the owner's road to main. It pushes to this repository and arms
auto-merge, which only the owner can do.

## 4. The project's rules

These rules come from [CLAUDE.md](CLAUDE.md), which has the full version. Read it before changing
code, and imitate the code around your change.

- **Standard library only**, no new dependency, no packaging. **Python 3.11** is the floor, and CI
  runs 3.11. Run what you touch with a 3.11 too.
- **Never name a model** in code or the skill (test fixtures may).
- **Comments say why**, often with the incident and its date. **Test names read as sentences**
  (`test_a_patch_upstream_already_merged_is_reported_as_landed_and_dropped`). A regression test
  cites its issue.
- **The docs change in the same commit as the code** (CLAUDE.md, *Keeping the docs true*). For
  each name the diff adds, renames, removes or changes the meaning of, `grep` CLAUDE.md and
  ARCHITECTURE.md and fix every hit. Reread the ARCHITECTURE.md section describing the behaviour
  you changed. A new command or flag goes in *Every `wb` command*, a key or file in *Files and
  formats*, a module in CLAUDE.md's *Layout*, an environment variable in its *State and config*,
  anything the orchestrator agent does differently in `skill/workbench/SKILL.md`. A Claude Code
  word or tool there needs its OpenCode line in `opencode-plugin/skill.ts`, and that file's test
  names any line that no longer matches. README.md stays a pitch and a quickstart.
  `tests/test_docs.py` catches a missing command, flag, module or variable, not a stale sentence.
- **Tests**:
  ```sh
  python3 -m unittest                                    # the whole suite
  python3 -m unittest tests.test_workbench.Update        # one class
  claude plugin validate mod && claude plugin test mod   # mod/
  BUN_BE_BUN=1 opencode test opencode-plugin/test && BUN_BE_BUN=1 opencode check -p opencode-plugin
  ```
  The last line is for `opencode-plugin/`, or the mod's core it imports (`mod/hooks/core.ts`,
  `kernel.js`, `golden/`). `wb patch upstream` names each one a patch needs, and CI runs both
  plugins' tests (its `mod` and `opencode-plugin` jobs), so a patch for one path can't break the
  other. **A skip is not a pass**: the real-OpenCode tests (`RealOpenCode*`) skip without
  `opencode` on PATH, the Landlock tests without Landlock (macOS, old kernels), and a few without
  git-lfs, ssh-keygen or ffmpeg. `python3 -m unittest -v 2>&1 | grep skipped` names them. A change
  to `context.py`, the config layer, `gitguard.py` or `lane.py` needs them run where they don't
  skip, or the pull request says they weren't.
- **How OpenCode is invoked or read** (the runner's argv, the event or export fields): update
  `tests/fake_opencode.py` in the same commit, and do one real run (CLAUDE.md, *Checks before
  committing*), or say in the pull request that you couldn't.
- **The web chat** (`chat.py`, `webpush.py`, `chat_static/`): run the browser test too,
  `PLAYWRIGHT=…/node_modules/playwright node tests/e2e_chat.mts`, in WebKit and Chromium. Its
  scripts are TypeScript in `chat_static/src/`. Edit them there and run `python3 scripts/web.py
  build`, which fetches the pinned TypeScript once, by hash, without npm or Node. Commit the `.ts`
  and the `.js` it writes together. Never edit a generated `.js`, and add no hand-written
  JavaScript anywhere.
- **The kernel, without its toolchain** (`kernel/`, its contract in `kernel/BOUNDARY.md`): a
  TypeScript, Python or docs change needs no toolchain. The committed `mod/hooks/kernel.js` is what
  the mod loads, and `python3 -m unittest` (`tests/test_kernel.py`) checks it offline, each failure
  naming its fix. A change to a Python value the kernel's Tables copies (`store.ACTIVE`,
  `NEEDS_CLAUDE`, `PARKS`, `CLOSED`, `WORKING`, `STOPPED`, `OPEN_ORDER`, `ask_mcp.NO_ANSWER`, `chat.LISTENING_FOR`,
  `spend.WAKE_OPENING`) fails the suite until `python3 scripts/kernel.py build`, with
  `mod/hooks/golden/tables.ts` changed to match. A change to `kernel/src` needs the toolchain once.
  `python3 scripts/kernel.py build` fetches the pinned purs and esbuild by hash into
  `~/.cache/workbench/kernel` (network needed, on Linux, WSL2 or macOS, x64 or arm64). Then run
  `python3 scripts/kernel.py check`, whose props run on Bun (`bun`, or OpenCode's own).
  `wb patch upstream` names that check for a patch that touches `kernel/`. A `wb update` rebase
  that meets `kernel.js`, `kernel.d.ts` or `Tables.purs` stops. Take either side, then run
  `python3 scripts/kernel.py build`.

## 5. What happens next

- **CI waits for the owner.** A fork's workflows run only once the owner approves the run, every
  time, not only the first. Then `check` runs the suite in six shards on Python 3.11, the mod's
  and the OpenCode plugin's tests, and the kernel's and the web app's build checks (the committed
  builds must match their sources). It runs with a read-only token and no secrets.
- **The owner reviews and merges.** main needs a pull request, `check` green and one approving
  review. Only the owner's own pull requests are approved automatically. A push after an approval
  dismisses it, and the new run waits for approval again, so push fixes together.
- **No version bumps.** The plugin has no version on purpose (installs track main's commits), and
  releases are cut by hand by the owner. Don't edit version strings or release notes.
- **Your local patch goes away by itself** at the next `wb update` after the merge. If you sent
  the pull request without `wb patch send` and the owner changed it in review, the rebase may not
  recognise the patch. Check `wb patch list`, and `wb patch drop` the patch if it is still there.
