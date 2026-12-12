# Rebuild CAO agents on IDEOS-owned skills

Status: Approved. Tasks 1 and 1a complete, not yet provisioned on any host. Task 2 next. Replaces `spec/SPEC-agent-skills-installation.md`, which task 1 deletes; it remains in git history.

## Objective

IDEOS currently installs Addy Osmani’s full skill set into both Claude Code and Codex, and runs three CAO profiles on top of it. Those profiles use three of the upstream skills. The CAO-specific behaviour, such as the dispatch loop, the worker’s report and the reviewer’s verdict, sits in profile prompts. Because IDEOS tracks an upstream it does not control, most of `roles/agent-skills/` exists to stage, probe, roll back and gate on revisions.

The replacement keeps the skills and profiles in IDEOS and delivers them through CAO, not through each provider’s plugin system. The git commit is the version. Bootstrap copies files with no network fetch and no paired probe, and profiles do not need a revision gate.

The work starts by taking IDEOS back to a stock CAO install, with no Addy skills and no IDEOS profiles. The skills and profiles are then rebuilt one at a time from that baseline.

## Removing what IDEOS has installed

Ansible has no state file. Deleting a role from the playbook leaves everything it installed on the machine. IDEOS handles removal in two ways:

- **IDEOS-owned folders.** Skills and profiles go into folders that only IDEOS writes to. Each run makes a folder match the repo, removing anything not in the repo. Adding, renaming or deleting a skill or profile is then a repo change and needs no cleanup code
- **Migrations.** State outside those folders, such as provider plugin registrations, files in shared folders or settings changed by a command, is removed by a migration that runs once on each host. Bootstrap runs every pending migration after the roles and records each one, so a host that misses a run catches up on its next bootstrap

## How CAO resolves skills and profiles

Checked against the installed `cli-agent-orchestrator` 2.5.5:

- **Skills.** CAO looks in `~/.aws/cli-agent-orchestrator/skills/` first, then in each `skills.extra_dirs` entry. The first valid `<dir>/<name>/SKILL.md` wins. Paths in `skills.extra_dirs` are used as given, without expanding `~`
- **Skill list and loading.** For Claude Code and Codex, CAO lists the available skills in the agent’s prompt, and the agent reads one with the `load_skill` MCP tool. One copy serves both providers. `load_skill` returns only the body of `SKILL.md`. It gives no folder path and none of the skill’s other files
- **Skill scoping.** A profile’s `skills:` frontmatter, a list of exact names or fnmatch globs, limits which skills appear in that profile’s list. If the field is omitted, the profile sees every skill. `[]` shows none. It does not restrict which skills `load_skill` will return
- **Access to `load_skill`.** CAO grants `load_skill` only to a profile that has the CAO MCP server in `mcpServers` and the whole server, `@cao-mcp-server`, in `allowedTools`. Granting only `@cao-mcp-server/load_skill` is not enough. The whole-server grant also gives access to CAO’s other tools
- **Profiles.** CAO looks in `~/.aws/cli-agent-orchestrator/agent-store/` first, then in the provider-specific `agents.dirs` folders (including the installed-context folder), then in each `agents.extra_dirs` entry, then in its built-in profiles. Folders that are disabled in the settings are skipped. The built-ins include `code_supervisor`, `developer` and `reviewer`, the same names the current IDEOS profiles use, so those IDEOS profiles override CAO’s own versions
- **Checking where a profile loads from.** `cao profile list` shows only a source label, and every extra folder is labelled `custom`, so it cannot show which file won. CAO has no function that returns the winning path, but `cli_agent_orchestrator.utils.agent_profiles._read_agent_profile_source(name)` returns the text of the profile CAO would load, applying the real lookup order, the disabled-folder rules and the built-ins. A check runs it from CAO’s installed Python and compares the result with the expected file: the packaged built-in for a stock name, or the repo file for an `ideos_*` profile. Matching text is the pass condition, so IDEOS does not reimplement CAO’s lookup. The function is private, so a CAO upgrade that renames it breaks the check loudly rather than silently
- **Installed copies.** Installing a profile also writes a copy to CAO’s agent-context folder, which is one of the folders searched before `agents.extra_dirs` and the built-ins
- **Settings.** `cao config get <key>` prints JSON. `cao config set <key> <json-array>` replaces the whole list, and it rewrites the settings file even when the value has not changed
- **Codex sandbox.** CAO starts Codex with `--yolo`, meaning no sandbox, unless the profile sets `codexProfile` and its `allowedTools` does not include `"*"`. `codexConfig` only adds `-c` overrides after that choice, so it cannot supply a sandbox on its own

## Decisions

- **Paths.** Folders follow the target account’s overrides, with their usual defaults: `CAO_HOME_DIR`, `CODEX_HOME`, `CLAUDE_CONFIG_DIR` and `XDG_STATE_HOME` (default `~/.local/state`). IDEOS skills and profiles live at the fixed path `~/.local/share/ideos/cao/skills/` and `~/.local/share/ideos/cao/agents/`, because skill bodies refer to their own files by that path (see task 2). Both are registered in the matching `extra_dirs` setting as expanded absolute paths, and any entries already there are kept
- **Naming.** Skills are named `ideos-<name>` and profiles `ideos_<name>`, following each convention: Agent Skills names allow only lowercase letters, digits and hyphens, and CAO’s built-in profiles use underscores. Nothing overrides CAO’s built-ins or clashes with its `cao-*` skills. CAO’s stock profiles stay available alongside IDEOS’s for comparison, and a missing IDEOS folder makes a launch fail instead of quietly falling back to a CAO built-in
- **Migration markers.** A finished migration writes `$XDG_STATE_HOME/ideos/migrations/<id>.done`. Markers are state, so they go under `XDG_STATE_HOME`. Plain marker files are used instead of Ansible local facts because they need no fact-gathering configuration
- **Codex sandbox.** The developer keeps a named Codex profile file, which IDEOS installs as `ideos-cao-writable.config.toml` in `CODEX_HOME` in task 5. Its IDEOS-specific name lets the role manage that one file in a shared folder safely. Codex writes its own state into the active profile file, including the `[hooks.state]` trust hashes, so IDEOS manages only the `sandbox_mode` and `approval_policy` keys in it and never replaces the whole file. Task 1 leaves the existing `cao-writable.config.toml` in place, and a migration in task 5 removes it once the new file is installed
- **Vendoring.** Adapted upstream skills keep Addy’s MIT notice in a `NOTICE` file in the skill folder and record the full upstream commit SHA they were taken from. Upstream changes are reviewed by hand
- **Scope.** The skills are for CAO agents. Interactive Claude Code sessions on human workstations lose the `agent-skills:*` skills and `/agent-skills:*` commands when task 1 lands. Exposing IDEOS skills to interactive sessions is out of scope here
- **Herdr.** The stock install keeps `terminal.backend = herdr`. Herdr handles terminal transport for Moshi access to SAM, not agent behaviour
- **Older standalone installs.** Before the paired plugins, Addy’s skills could be installed as standalone copies in `~/.agents/skills/`, with symlinks in `~/.claude/skills/` and entries in `~/.agents/.skill-lock.json`. The migration detects that state and fails, listing what it found. It does not retire them. If a host turns up with them, retirement is handled then

## Tasks

### 1. Migration runner, removal of Addy’s skills and a stock CAO install

**Runner**

- Add `migrations/<id>.yml` task files. An ID sorts by date, for example `2026-12-12-addy-skills`
- In the shared `ideos` play in `hosts.yml`, add `post_tasks` that find the migration files on the controller and run them in ID order. Running after the roles means the provider CLIs, Homebrew and role variables such as `brew` are available
- For each migration, a wrapper file checks the marker on the target. If there is no marker, it includes the migration and writes the marker only after every task in it succeeds. Loop with `include_tasks` over the wrapper with a named loop variable, because a block cannot loop. Set `environment` on a block or through `include_tasks`’ `apply`, not on `include_tasks` itself
- A failed migration writes no marker. It fails that host, and the next bootstrap runs it again. Other hosts continue
- In check mode the runner lists the pending migrations and runs none of them
- Migrations run only in a full run. When the run is limited with `--tags` or `--skip-tags`, the runner lists the pending migrations and runs none of them. Migrations can therefore rely on every role having run first, and a marker is never written after some of a migration’s tasks were skipped
- Every migration must be safe to repeat after a partial run. A step whose target is already gone counts as done
- Every migration succeeds on a host where nothing it removes exists, such as a fresh machine
- A migration that applies only to some hosts checks the host's group itself, for example `when: "'human_workstations' in group_names"`. The runner still writes its marker on every host, so the migration is never considered again on hosts it skips
- Migrations run commands from a fixed existing folder such as the target account’s home, never a project checkout, so that project-level provider settings cannot affect them

**Migration `2026-12-12-addy-skills`**, running as the target user, in this order:

1. **Check for older standalone installs.** Before deleting `roles/agent-skills/files/legacy.py`, take from it how Addy-owned standalone skills, Claude symlinks and lock entries are recognised. If any are present, fail with a list of them
2. **Take an inventory.** List Addy’s Claude and Codex plugin and marketplace registrations. Take the exact commands from `roles/agent-skills/files/providers.py` before deleting it. If a CLI is missing while its configuration folder (`CLAUDE_CONFIG_DIR` or `CODEX_HOME`) still mentions the Addy marketplaces, fail
3. **Unregister.** Uninstall the Claude plugin `agent-skills@addy-agent-skills` and remove the `addy-agent-skills` marketplace. Uninstall the Codex plugin `agent-skills@agent-skills` and remove its marketplace. Then list both again and fail if any entry remains. The registrations point into `~/.local/share/ideos/agent-skills/`, so that folder must not be touched until this step succeeds
4. **Delete the old profiles.** IDEOS copies of `code_supervisor`, `developer` and `reviewer` are recognised by the `~/.local/share/ideos/agent-skills/status.json` check in their body. Delete those copies from `$CAO_HOME_DIR/agent-store/` and from CAO’s agent-context folder. Then compare the profile text CAO would load for each of the three names with CAO’s packaged built-in. If any differs, a file on disk still overrides it: fail, and list the files with that name in the folders CAO searches
5. **Keep the retired skills.** If `~/.local/share/ideos/agent-skills/retired-skills/` exists, move it to `~/.local/share/ideos/retired-skills/`. If the destination already exists, fail without changing either folder
6. **Delete the old state.** Delete `~/.local/share/ideos/agent-skills/`

Leave other marketplaces, plugins, skills, profiles, `~/.agents/.skill-lock.json` entries and `cao-writable.config.toml` unchanged.

**Repository**

- Delete `roles/agent-skills/` and remove it from `hosts.yml`
- Reduce `roles/aws-cao` to installing the `cli-agent-orchestrator` uv tool and selecting the herdr backend. Delete `files/agent-store/`. Keep `files/codex/` and its copy task until task 5 replaces them
- Delete `spec/SPEC-agent-skills-installation.md` and replace the README paragraph about Addy’s skills with a short description of migrations and a link to this spec

**Test fixture**

Use a temporary account or temporary `HOME` with stub `claude` and `codex` commands, like the existing `roles/agent-skills/tests/`. Cover these states:

- a clean account
- an account with the paired plugins
- an account with standalone copies
- a missing CLI with and without leftover configuration
- an interrupted earlier run: registrations removed but the state folder still present, and a `retired-skills/` destination that already exists
- an IDEOS profile copy in the agent-context folder, and a non-IDEOS `developer.md` in another searched folder
- a run limited with `--tags`

**Acceptance criteria**

- `ansible-playbook -i etc/hosts site.yml --syntax-check` passes
- On the fixture, with the paired plugins installed, one run leaves:
  - no Addy entries in either provider’s plugin list, with unrelated plugins unchanged
  - `code_supervisor`, `developer` and `reviewer` loaded from CAO’s built-in profiles, confirmed by the profile-text check, with the agent-context copy removed
  - `retired-skills/` at its new path with the same contents, and no `~/.local/share/ideos/agent-skills/`
  - a marker for `2026-12-12-addy-skills`
- The standalone, missing-CLI-with-configuration, existing-destination and non-IDEOS-override states fail with a clear message and write no marker
- A run limited with `--tags` runs no migration and writes no marker
- The interrupted state completes on the next run
- The clean account completes and writes the marker
- Running again does not run the migration, and the runner and migration report no changes
- A check-mode run writes no marker and changes nothing
- `terminal.backend` is `herdr` when herdr is installed
- `grep -ri "addy\|agent-skills" --exclude-dir=.git .` matches only the migration, its tests, this spec and the README

### 1a. Keep Codex’s saved state in the CAO sandbox profile

A check-mode bootstrap showed that `roles/aws-cao`’s “install Codex profile for CAO” task replaces `$CODEX_HOME/cao-writable.config.toml` with the two-line repo file. Codex saves state into that file, including the `[hooks.state]` trust hashes, so every bootstrap removes hook trust, and the next Codex worker stops at the hook-trust prompt.

- Manage only the top-level `sandbox_mode = "workspace-write"` and `approval_policy = "never"` keys in that file. Create the file with those two keys if it is missing. Leave every other line and table unchanged
- Each key must stay above the file’s first table header so TOML reads it as top-level
- Delete `roles/aws-cao/files/codex/` if nothing uses it any more

**Acceptance criteria**

- Syntax check passes
- Tests on a temporary `CODEX_HOME` cover these cases:
  - a missing file is created with exactly the two keys
  - a file containing Codex state (`[tui…]` and `[hooks.state…]` tables) keeps that state byte for byte, apart from the managed keys
  - a key with a different value, or a key missing, is corrected above the first table
  - a second run reports no changes
- The real `~/.codex/cao-writable.config.toml` is not modified during development

### 2. IDEOS-owned folders and the first skill

- Add an `ideos-cao` role after `aws-cao` in `hosts.yml`. It makes `~/.local/share/ideos/cao/skills/` and `~/.local/share/ideos/cao/agents/` match `roles/ideos-cao/files/skills/` and `files/agents/`. Copy the repo files, then remove any file or folder in the destination that is not in the repo, including hidden and nested ones. Unchanged files are not rewritten. An empty source folder leaves an empty destination
- For each of `skills.extra_dirs` and `agents.extra_dirs`:
  - read the current list with `cao config get`, keeping its order
  - add the expanded absolute path if it is missing
  - call `cao config set` only when the list changed

  Test this against a settings file that uses CAO’s older flat keys (`extra_skill_dirs`, `extra_agent_dirs`) as well as the current ones
- Ship `ideos-worker-report` as the first skill: the report a developer sends with `send_message` (files changed, checks run with results, blockers, changes left uncommitted). Build on CAO’s `cao-worker-protocols` instead of restating it
- A skill that needs its other files refers to them by installed path, for example `~/.local/share/ideos/cao/skills/<name>/checklist.md`, because `load_skill` returns only the body
- Add a unit test. For every skill folder it checks that:
  - CAO’s `validate_skill_folder` accepts it
  - `agent_skills_limit_violations` reports nothing: name pattern, a name of at most 64 characters, a description of at most 1024 characters and a body of at most 500 lines
  - it contains no symlinks
  - every installed path the body mentions exists in the repo folder

**Acceptance criteria**

- `cao skills list` shows `ideos-worker-report`
- In a Claude session and in a Codex session started through CAO, `load_skill ideos-worker-report` returns the body. Use a built-in profile that has the whole CAO MCP server, after confirming that no file on disk overrides it, and name the profiles in the report
- Deleting a skill from the repo and rerunning removes it from `cao skills list`. A file added by hand to either folder, at any depth, is also removed
- Both `extra_dirs` settings keep the entries they had before the run
- Running again, the `ideos-cao` role reports no changes

### 3. Vendor and adapt the engineering skills

- Add `ideos-incremental-implementation`, `ideos-test-driven-development` and `ideos-code-review-and-quality`, adapted from the upstream skills. Include only the checklists each skill references. Refer to them by installed path
- Remove steps that assume a single agent does every phase, such as committing, opening a PR or self-review, where those steps belong to another CAO role

**Acceptance criteria**

- Each skill passes the unit test and includes `NOTICE` and the full upstream commit SHA
- No skill tells the agent to commit

### 4. Supervisor and reviewer skills

- `ideos-supervisor-dispatch` covers the current `code_supervisor` loop: plan and task selection, `assign` with one writer at a time, waiting for a real report, `delete_terminal`, `handoff` to review, the fix loop, completion only after explicit approval, and stopping when a worker or review goes silent. Build on `cao-supervisor-protocols`
- `ideos-reviewer-verdict` covers review against acceptance criteria, reading untracked files, using the developer’s reported checks, and ending with `APPROVED` or `CHANGES REQUESTED`

**Acceptance criteria**

- Both skills pass the unit test
- The report includes a table that maps every rule in the old profile bodies at commit `bdb2f4f` to where it now lives. A rule lives in one skill, or in a profile if it is about loading skills, or is marked as dropped because it concerned `status.json`. Rules that appeared in more than one old profile are listed once

### 5. The IDEOS profiles

- Add `ideos_supervisor`, `ideos_developer` and `ideos_reviewer` to `roles/ideos-cao/files/agents/`. Each sets its provider, tools and permission mode, limits its skills with `skills:` and tells the agent which skills to load. None of them checks a revision
- The supervisor delegates to `ideos_developer` and `ideos_reviewer` by name
- Every profile lists the CAO MCP server in `mcpServers` and allows the whole server, `@cao-mcp-server`, so `load_skill` works. This also gives the developer and reviewer CAO’s other tools. Their instructions limit them to `load_skill` and `send_message`
- `ideos-cao` manages the `sandbox_mode = "workspace-write"` and `approval_policy = "never"` keys in `CODEX_HOME/ideos-cao-writable.config.toml` the same way as task 1a, creating the file if it is missing and leaving Codex’s saved state alone. `ideos_developer` names it with `codexProfile` and does not allow `"*"`
- Delete `roles/aws-cao/files/codex/` and its copy task. Add migration `<date>-cao-writable`. It first checks that `ideos-cao-writable.config.toml` exists in `CODEX_HOME` with the expected settings, and fails if not. Only then does it delete `cao-writable.config.toml`

**Acceptance criteria**

- `cao profile list` shows the three `ideos_*` profiles alongside CAO’s built-ins. The profile-text check confirms each `ideos_*` profile CAO would load matches its file in `roles/ideos-cao/files/agents/`
- Each profile’s skill list shows only its scoped skills, and each profile can call `load_skill`
- `ideos_developer` starts Codex with the `ideos-cao-writable` profile and without `--yolo`
- After a Codex session has saved hook trust into `ideos-cao-writable.config.toml`, a rerun keeps it
- An `ideos_supervisor` session completes one small task from start to finish: developer report, review verdict, changes left uncommitted
- After the new migration, `cao-writable.config.toml` is gone and its marker exists
- If `ideos-cao-writable.config.toml` is missing, the migration fails, `cao-writable.config.toml` is kept and no marker is written

## Commands

```sh
ansible-playbook -i etc/hosts site.yml --syntax-check
ansible-playbook -i etc/hosts site.yml --limit SAM --check --diff --ask-become-pass
bin/bootstrap --limit localhost
ansible-playbook -i etc/hosts site.yml --limit SAM --diff --ask-become-pass
ls "${XDG_STATE_HOME:-$HOME/.local/state}/ideos/migrations/"
cao skills list
cao profile list
cao config get skills.extra_dirs
cao config get agents.extra_dirs
```
