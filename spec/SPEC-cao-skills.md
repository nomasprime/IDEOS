# Rebuild CAO agents on IDEOS-owned skills

**Status.** Tasks 1, 1a, 2 and 3 are provisioned on this host. All three migration markers are present. Task 4 covers all three profiles’ launch settings and supersedes task 1a’s file management. Review 7 approved revision 7. Revision 8 has passed offline checks and awaits review, commit, provisioning and live checks of both callbacks and reviewer permissions. Workflow-specific skills and further profile changes wait for the definition under Next. This spec replaces `spec/SPEC-agent-skills-installation.md`, which remains in git history.

## Objective

IDEOS currently installs Addy Osmani’s full skill set into both Claude Code and Codex, and runs three CAO profiles on top of it. Those profiles use three of the upstream skills. The CAO-specific behaviour, such as the dispatch loop, the worker’s report and the reviewer’s verdict, sits in profile prompts. Because IDEOS tracks an upstream it does not control, most of `roles/agent-skills/` exists to stage, probe, roll back and gate on revisions.

The replacement keeps the skills and profiles in IDEOS and delivers them through CAO, not through each provider’s plugin system. The git commit is the version. Bootstrap copies files with no network fetch and no paired probe, and profiles do not need a revision gate.

The work starts by taking IDEOS back to a stock CAO install, with no Addy skills and no IDEOS profiles. IDEOS then gets a delivery mechanism for its own skills and profiles. Task 3 now ships three profiles to preserve the provider choices previously held in hand-edited local copies. Workflow-specific skills and further profile changes are decided after the CAO workflow is defined (see Next).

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
- **Profiles.** CAO looks in `~/.aws/cli-agent-orchestrator/agent-store/` first, then in the provider-specific `agents.dirs` folders (including the installed-context folder), then in each `agents.extra_dirs` entry, then in its built-in profiles. Folders that are disabled in the settings are skipped. The built-ins include `code_supervisor`, `developer` and `reviewer`, the same names the retired IDEOS profiles and hand-edited local copies used, so those copies override CAO’s own versions until migrated
- **Checking where a profile loads from.** `cao profile list` shows only a source label, and every extra folder is labelled `custom`, so it cannot show which file won. CAO has no function that returns the winning path, but `cli_agent_orchestrator.utils.agent_profiles._read_agent_profile_source(name)` returns the text of the profile CAO would load, applying the real lookup order, the disabled-folder rules and the built-ins. A check runs it from CAO’s installed Python and compares the result with the expected file: the packaged built-in for a stock name, or the repo file for an `ideos_*` profile. Matching text is the pass condition, so IDEOS does not reimplement CAO’s lookup. The function is private, so a CAO upgrade that renames it breaks the check loudly rather than silently
- **Installed copies.** Installing a profile also writes a copy to CAO’s agent-context folder, which is one of the folders searched before `agents.extra_dirs` and the built-ins. Running `cao install ideos_*` creates agent-context copies that shadow the synced files, so later IDEOS edits will not take effect while those copies remain
- **Settings.** `cao config get <key>` prints JSON. `cao config set <key> <json-array>` replaces the whole list, and it rewrites the settings file even when the value has not changed
- **Codex sandbox.** When `codexProfile` is set and the effective `allowedTools` excludes `"*"`, CAO passes `--profile` and lets Codex enforce its sandbox settings. Otherwise CAO passes `--yolo`, which bypasses the sandbox. CAO adds `codexConfig` values as `-c` overrides after this choice, so `codexConfig` cannot enable the sandbox on its own

## Decisions

- **Paths.** Folders follow the target account’s overrides, with their usual defaults: `CAO_HOME_DIR`, `CODEX_HOME`, `CLAUDE_CONFIG_DIR` and `XDG_STATE_HOME` (default `~/.local/state`). IDEOS skills and profiles live at the fixed path `~/.local/share/ideos/cao/skills/` and `~/.local/share/ideos/cao/agents/`, because skill bodies refer to their own files by that path (see task 2). Both are registered in the matching `extra_dirs` setting as expanded absolute paths, and any entries already there are kept
- **Naming.** Skills are named `ideos-<name>` and profiles `ideos_<name>`, following each convention: Agent Skills names allow only lowercase letters, digits and hyphens, and CAO’s built-in profiles use underscores. Nothing overrides CAO’s built-ins or clashes with its `cao-*` skills. The shipped profiles are `ideos_code_supervisor`, `ideos_developer` and `ideos_reviewer`. CAO’s stock profiles stay available alongside IDEOS’s for comparison, and a missing IDEOS folder makes a launch fail instead of quietly falling back to a CAO built-in
- **Providers by role.** Move `ideos_code_supervisor` to Codex for read-only coordination. Keep `ideos_developer` on Codex for workspace edits and `ideos_reviewer` on Claude Code for review. All three retain CAO 2.5.5’s built-in roles and MCP servers. The supervisor names the IDEOS workers. No `skills:` field is set. After a CAO upgrade, re-diff the three profiles against the new built-ins by hand
- **Models and effort.** Pin `gpt-6.3-astra` for both Codex roles. Trial `xhigh` for the supervisor’s design judgement and `high` for the developer’s execution of a written spec. Revisit the split if reviews find more real bugs. Pin the reviewer to Opus 5.6 (`claude-opus-5-6`) with `max`, Claude Code’s highest effort
- **Migration markers.** A finished migration writes `$XDG_STATE_HOME/ideos/migrations/<id>.done`. Markers are state, so they go under `XDG_STATE_HOME`. Plain marker files are used instead of Ansible local facts because they need no fact-gathering configuration
- **Codex sandbox and state.** Both Codex profiles set `codexProfile: cao-writable` only to suppress CAO’s default `--yolo`. Each pins `allowedTools` to its CAO 2.5.5 role’s tool list so a `settings.json` role override cannot grant `"*"` and force `--yolo`. Their `codexConfig` sets `approval_policy: never` and the role’s sandbox mode. Codex owns the optional `$CODEX_HOME/cao-writable.config.toml`. Ansible leaves it untouched, with no rename or migration planned. Maintaining a partial TOML editor to preserve Codex’s UI settings and hook trust required too much code
- **CAO MCP approvals.** We accept whole-server approval for the supervisor because it orchestrates workers. Its read-only sandbox limits only its own writes, so it can still use `assign` or `handoff` with any profile, including stock profiles launched with `--yolo` or `--dangerously-skip-permissions`, and override worker models per call. To limit that risk, the supervisor prompt permits only `ideos_developer` and `ideos_reviewer` and both workers have explicit permissions. CAO does not enforce the profile names. Give the developer only `send_message`, `memory_recall` and `memory_store` approvals. Whole-server approval would let it use `assign` or `handoff` to start workers with `--yolo`. We rejected `on-request` because unattended agents can stall at approval prompts
- **Reviewer permissions.** Use [Claude Code auto mode](https://code.claude.com/docs/en/permission-modes) to handle routine MCP calls without manual approval. CAO 2.5.5 rejects `dontAsk` and supplies no Claude `--allowedTools` rules. Pin the reviewer role’s tool list so local role overrides cannot enable writes or shell commands. Auto mode can still prompt, so verify the actual review workflow after provisioning
- **Reviewer startup.** Check that the reviewer pane shows `auto` on every launch. If the model or account plan lacks auto mode, Claude Code can silently revert to default permissions and prompt on MCP calls. CAO does not answer Claude Code’s first-use auto mode dialog (`skipAutoPermissionPrompt` / `autoModeOptInDismissed`). You may need to answer once per host because Claude Code saves the choice in user settings. Only the user should decide whether to preset the global `skipAutoPermissionPrompt` setting. Separately, `AskUserQuestion`, `EnterPlanMode` and `ExitPlanMode` dialogs can stall a headless pane in any permission mode because CAO cannot deny them per installed profile
- **Worker environment.** Declare the variable names explicitly in `mcpServers.cao-mcp-server.env_vars`. CAO 2.5.5 automatically adds only `CAO_TERMINAL_ID` to that list. [CAO’s documentation on main](https://github.com/awslabs/cli-agent-orchestrator/blob/main/docs/codex-cli.md#mcp-server-integration) describes a longer automatic list that a `codexConfig` override under the server disables. The explicit list keeps routing and memory consistent across that change
- **Vendoring.** Adapted upstream skills keep Addy’s MIT notice in a `NOTICE` file in the skill folder and record the full upstream commit SHA they were taken from. Upstream changes are reviewed by hand
- **Scope.** The skills are for CAO agents. Interactive Claude Code sessions on human workstations lose the `agent-skills:*` skills and `/agent-skills:*` commands when task 1 lands. Exposing IDEOS skills to interactive sessions is out of scope here
- **Herdr app.** The stock install sets `terminal.backend = herdr-app`, with the `homebrew/cask/herdr-app` cask and `seshness/herdr/herdr-core` formula providing the app and terminal runtime. CAO uses its default `cao` session. Herdr.app shows CAO terminals only after the `cao` session is registered as a machine (manual for now; Task 03 automates it)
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

**Migration `2026-12-18-herdr-app`**, running as the target user:

- Check `'ideos' in group_names`; skip other hosts, with the runner recording their marker as usual
- Remove only the old `herdr` TUI formula, keeping `herdr-core` and the app; an absent formula succeeds without further prechecks
- Before removal, find CAO through `uv tool dir --bin`, as in `aws-cao`, and run `cao config get terminal.backend` from the target account's home. Require a JSON string other than `herdr`; a missing CAO executable, failed command or invalid response stops removal without a marker until the installation is corrected
- Check for running `herdr` processes with `pgrep -x herdr`, which sees process names across all users. Check for CAO servers with `pgrep -f`, which reliably matches only the target account on macOS because other users' arguments may be hidden. Match the full `cao-server` argument token because its process name may be Python; also match `cli_agent_orchestrator.api.main` module and `:app` launches, using token boundaries to exclude similarly named helpers or files. A herdr-backend server with live terminals also has `herdr` processes, which the exact-name check catches across users
- A live process or failed process check prevents removal and marker creation. Tell the operator to stop CAO sessions, `cao-server` and `herdr`, then re-run bootstrap from a separate shell; keep them stopped throughout the run because a running server retains its startup backend
- Only uninstall after both prechecks succeed. The runner writes the marker after success, and a retry after removal safely succeeds when the formula is already absent

**Repository**

- Delete `roles/agent-skills/` and remove it from `hosts.yml`
- Reduce `roles/aws-cao` to installing the `cli-agent-orchestrator` uv tool and selecting the herdr-app backend. Delete `files/agent-store/`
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
- `terminal.backend` is `herdr-app` when `hc` or `herdr-core` is installed
- `grep -ri "addy\|agent-skills" --exclude-dir=.git .` matches only the migration, its tests, this spec and the README

### 1a. Preserve Codex’s saved state (file management superseded by task 4)

Replacing the entire profile on bootstrap erased Codex’s `[tui…]` settings and `[hooks.state…]` trust hashes. Task 1a introduced a partial editor for the two sandbox settings. Task 4 removes that editor and leaves the file entirely to Codex. Ansible no longer creates, reads or modifies it.

No migration is needed. The two settings on existing IDEOS installations already match the new `-c` overrides, and command-line values take precedence over conflicting profile values.

### 2. IDEOS-owned folders for skills and profiles

- Before starting, read the real account’s current `skills.extra_dirs` and `agents.extra_dirs` with `cao config get` (read-only) and include those shapes as test cases
- Add an `ideos-cao` role after `aws-cao` in `hosts.yml`. It makes `~/.local/share/ideos/cao/skills/` and `~/.local/share/ideos/cao/agents/` match `roles/ideos-cao/files/skills/` and `files/agents/`. Copy the repo files, then remove any file or folder in the destination that is not in the repo, including hidden and nested ones. Unchanged files are not rewritten. An empty source folder leaves an empty destination
- For each of `skills.extra_dirs` and `agents.extra_dirs`:
  - read the current list with `cao config get`, keeping its order
  - add the expanded absolute path if it is missing
  - call `cao config set` only when the list changed

  Test this against a settings file that uses CAO’s older flat keys (`extra_skill_dirs`, `extra_agent_dirs`) as well as the current ones
- Initially ship no real skills or profiles. `files/skills/` and `files/agents/` start empty; task 3 populates the profiles
- A skill that needs its other files refers to them by installed path, for example `~/.local/share/ideos/cao/skills/<name>/checklist.md`, because `load_skill` returns only the body
- Add a unit test that every skill folder in the repo must pass. It passes with no skills, and is exercised against test skills, including invalid ones. For every skill folder it checks that:
  - CAO’s `validate_skill_folder` accepts it
  - `agent_skills_limit_violations` reports nothing: name pattern, a name of at most 64 characters, a description of at most 1024 characters and a body of at most 500 lines
  - it contains no symlinks
  - every installed path the body mentions exists in the repo folder

**Acceptance criteria**

- In a temporary CAO home, with a test skill and a test profile placed in the role’s source folders:
  - `cao skills list` shows the test skill, and CAO’s own skill lookup returns its body
  - the profile-text check confirms CAO loads the test profile from `~/.local/share/ideos/cao/agents/`
- Deleting a skill from the repo and rerunning removes it from `cao skills list`. A file added by hand to either folder, at any depth, is also removed
- Both `extra_dirs` settings keep the entries they had before the run
- Running again, the `ideos-cao` role reports no changes
- The real account’s `extra_dirs` and CAO settings are not modified during development

When the first real skill lands, its task also checks that `load_skill` returns its body in a Claude session and in a Codex session started through CAO. Under `approval_policy: never`, the developer’s `load_skill` call is refused until the first skills task adds `mcp_servers.cao-mcp-server.tools.load_skill.approval_mode: approve` to its `codexConfig`.

### 3. IDEOS-managed provider profiles and retirement of stock-name overrides

Ship `ideos_code_supervisor.md`, `ideos_developer.md` and `ideos_reviewer.md` in `roles/ideos-cao/files/agents/`, adapted from CAO 2.5.5’s built-ins. The existing role syncs these into `~/.local/share/ideos/cao/agents/` and registers that folder in `agents.extra_dirs`. Keep the built-in roles and MCP servers, apply the provider decision above (updated by task 4), and use only `ideos_developer` and `ideos_reviewer` for worker profile references in the supervisor. Omit `skills:` so CAO’s default behaviour applies.

Keep CAO’s Apache-2.0 `LICENSE` and `NOTICE` beside the copied profiles, and identify IDEOS’s changes in YAML frontmatter comments in each profile so the notice does not enter the system prompt. CAO 2.5.5’s `_scan_directory` ignores these extensionless regular files; profile lookup only reads `<name>.md` or `<name>/agent.md` there.

**Migration `2026-12-18-stock-profiles`**, running as the target user from `$HOME` after the roles:

1. Inspect `$CAO_HOME_DIR/agent-store/{code_supervisor,developer,reviewer}.md`. An absent file is done. For every present file, compare its text with the packaged built-in after removing only top-level frontmatter `provider` and `codexProfile` fields. Preserve all other text in that comparison. Any other edit fails with the path, before deleting anything and without a marker
2. When there are files to delete, require all three installed IDEOS replacements and use CAO’s `_read_agent_profile_source` from its installed Python to compare the resolved texts with those files. Missing, disabled, unregistered or differently shadowed replacements fail before deletion
3. Before deletion, inventory the remaining candidates using the shared profile-check helper, excluding the validated files pending removal. Require every remaining candidate to equal the built-in, allowing only a single top-level `x-cao-source-stem` with the matching profile name. Fail with the candidate paths before deleting anything if another difference exists
4. Remove the validated stock-name files, then use CAO’s profile-text check to require the built-ins, allowing only that same matching stem. Run this stock postcheck even when there is nothing to delete; that case does not require IDEOS replacements
5. Let the shared runner write the marker only after success. Partial retries and clean accounts succeed; a second run reports no changes. Check mode and runs limited by tags do nothing

The shared helper in `migrations/files/remove_addy_skills.py` exposes this migration through `--stock-profiles`; the Addy migration retains its original entry point and cleanup behaviour. Leave agent-context and `cao-writable.config.toml` untouched. The Addy postcheck tolerates only provider/codexProfile additions and a matching source stem, so hosts with hand-edited stock-name copies and no markers can complete all three migrations in one run; the stock-profile migration retains its strict postcheck.

**Acceptance criteria**

- The role syncs all three profiles, and CAO’s profile-text check matches each installed file
- CAO’s parser accepts the names, providers, roles and MCP servers; the developer has `codexProfile: cao-writable` and no effective `"*"` tool grant
- The supervisor references only the prefixed worker profile names
- Temporary-account migration tests cover a clean account, all three hand-edited copies, unrelated edits, missing or non-resolving replacements, a partial retry, a second run, and check/tag-limited runs
- An unrelated edit leaves every candidate intact and writes no marker; failed replacement validation also precedes all deletion
- After removal, the stock names match the built-ins apart from a matching source stem, and agent-context and Codex state retain their contents and timestamps
- Tests copy this host’s six real profile files read-only into a temporary account, cover pins at either end of frontmatter and reject wrong, nested or duplicate stems before deletion
- The drift guard permits only the specified metadata, notices, worker names and changes to the supervisor and reviewer prompts. The real Codex command builder selects `--profile cao-writable` without `--yolo` for both Codex profiles (updated by task 4)
- Both touched test suites, the playbook syntax check and `git diff --check` pass without modifying the real account or running bootstrap

### 4. Configure each CAO profile at launch

Each [IDEOS profile](../roles/ideos-cao/files/agents/) pins its provider and top-level `model`. CAO passes the model as `--model`, Codex’s `codexConfig.model_reasoning_effort` as a `-c` override and Claude Code’s `claudeConfig.effort` as `--effort`.

| Profile | Provider | Model | Effort | Sandbox or permission mode |
| --- | --- | --- | --- | --- |
| `ideos_code_supervisor` | `codex` | `gpt-6.3-astra` | `xhigh` | `read-only` |
| `ideos_developer` | `codex` | `gpt-6.3-astra` | `high` | `workspace-write` |
| `ideos_reviewer` | `claude_code` | `claude-opus-5-6` | `max` | `auto` |

Use [Claude Code 2.1.354 or later for Opus 5.6](https://code.claude.com/docs/en/model-config). An older client can parse a model string without supporting that model. The Claude Code role uses `state: present`, so bootstrap leaves an installed client at its current version.

The reviewer sets `permissionMode: auto` and pins `allowedTools` to `@builtin`, `fs_read`, `fs_list` and `@cao-mcp-server`. CAO passes native write and shell tools as [`--disallowedTools`](https://code.claude.com/docs/en/cli-reference), leaving `Read` available. CAO exempts `send_message` from its server grant check and requires the whole server for `memory_recall` and `memory_store`. Claude Code still decides whether to approve these calls.

Both Codex agents select `cao-writable` and set `sandbox_mode` and `approval_policy: never` in `codexConfig`. CAO supplies the MCP transport and these overrides for the session. Calls requiring approval are refused unless pre-approved.

- The supervisor sets `mcp_servers.cao-mcp-server.default_tools_approval_mode: approve`. Its prompt restricts `assign` and `handoff` to `ideos_developer` and `ideos_reviewer`. The Codex supervisor’s CAO tool timeout is 600 s, so the workflow uses `assign` and avoids long handoffs
- The developer saves each new task description. For a review, the supervisor gives the reviewer absolute paths to the developer’s task file, report and changed files. The reviewer returns the full text in its callback. The developer saves it verbatim under `.cao/reviews/` at the start of the next revision
- The developer sets `mcp_servers.cao-mcp-server.tools.<tool>.approval_mode: approve` for exactly `send_message`, `memory_recall` and `memory_store`. Leave the server default unset. This limits the grants IDEOS adds without revoking independent user settings

Both Codex profiles declare the same nine names in `mcpServers.cao-mcp-server.env_vars`. Keep values, including the elastic release token, out of the profiles.

| Purpose | Names |
| --- | --- |
| Sender identity and callback routing | `CAO_TERMINAL_ID`, `CAO_CALLBACK_TERMINAL_ID`, `CAO_CALLBACK_URL` |
| Elastic gateway authentication and worker completion | `CAO_ELASTIC_WORKER_ID`, `CAO_ELASTIC_RELEASE_TOKEN`, `CAO_ELASTIC_BROKER_URL` |
| Shared memory, project scope and request timeout | `CAO_MEMORY_API_URL`, `CAO_PROJECT_ID`, `CAO_MCP_REQUEST_TIMEOUT` |

**Acceptance criteria**

- CAO 2.5.5 parses temporary copies of all three profiles. Its real command builders emit the models and efforts above, including `--model claude-opus-5-6 --effort max` for the reviewer
- The reviewer command uses `--permission-mode auto` without `--dangerously-skip-permissions`. It denies native writes and shell execution while retaining reads and CAO MCP access. The drift guard checks the supervisor’s IDEOS-only delegation rule and both prompts’ review instructions
- Both Codex commands select `--profile cao-writable` without `--yolo`, set the specified sandbox and `never`, and pass all nine environment names. Only the supervisor grants server-wide approval. The developer approves exactly the three named tools
- `aws-cao` installs CAO and selects the terminal backend without creating a Codex home or touching an existing profile
- Codex CLI 0.179.0 loads both commands’ overrides with no profile file. Plain `codex --profile cao-writable` also loads configuration with the file absent or containing the two previous settings
- The developer’s command-line settings override `read-only`, `on-request` and a `prompt` override for `send_message` in the profile. Codex rejects an invalid approval mode at each configured path
- The bundled `gpt-6.3-astra` catalog supports both requested efforts. Codex accepts `high` and `xhigh` and rejects an empty effort. Claude Code lists `max` as its highest effort
- The role and migration suites, playbook syntax check and `git diff --check` pass using temporary homes, without running bootstrap or changing real account settings

**After provisioning**

1. Confirm `claude --version` reports 2.1.354 or later. If older, run `brew upgrade --cask claude-code` and check again
2. Use a fresh `ideos_code_supervisor` on Codex to assign a trivial task to `ideos_developer`. Have the developer store a test note with `memory_store` and use `send_message` to return its key and absolute paths to the task file, report and changed files. Verify both tools report success and the supervisor receives and acknowledges the key after returning to idle
3. Assign a trivial review to `ideos_reviewer` using those paths. Confirm it runs in `auto` mode, reads the files, recalls the test note with `memory_recall`, stores a review note with `memory_store` and returns the review and note key with `send_message` without waiting for a permission prompt. Confirm the idle supervisor receives and acknowledges the review. For both workers, verify explicit callbacks in the inbox. Automatic forwarding alone cannot prove delivery
4. Have the reviewer try `Write` on a new scratch path and `Bash` with `pwd`. Both tools must be unavailable or refused immediately. If any step waits for approval, the reviewer permission decision stays open. Verify that no permission prompt appears and no file is created

A possible fallback is `default` mode with Claude Code `permissions.allow` rules for `mcp__cao-mcp-server__send_message`, `mcp__cao-mcp-server__memory_recall` and `mcp__cao-mcp-server__memory_store`. This requires a settings file, which the current per-profile design excludes. Only the user can decide to adopt this fallback.

## Next: define the CAO workflow

Workflow-specific skills and further profile changes are not specified until the workflow they serve is written down. Task 3 introduced IDEOS-managed copies of the built-ins. Task 4 sets their launch defaults. Earlier drafts of this spec planned them by porting the old `code_supervisor` loop into skills. Those tasks are in git history at `40e4a36`.

The workflow definition uses two sources of evidence:

- **CAO’s built-in profiles and skills.** `code_supervisor`, `developer` and `reviewer` already cover the developer → reviewer → fix loop, task files given to workers by absolute path, and CAO memory. `cao-supervisor-protocols` and `cao-worker-protocols` cover assign, handoff and replies
- **The run that produced tasks 1 and 1a.** That run needed stages neither the old profiles nor the built-ins cover:
  - design with the user, ending in a spec in the repo
  - read-only spec review rounds before implementation
  - a check-mode diff against the real host, before specifying a role change and again after implementation
  - task status tracked in the spec
  - the user commits and provisions, host by host
  - handling workers that stop at a prompt or go idle without reporting

For each stage, the definition states who does it, what it produces, what must be true before the next stage, and which steps belong to the user. Open questions:

- Is spec review a standard stage?
- Who commits?
- Do tasks live in the spec or in separate task files?
- Which provider does each role use? The supervisor and developer use Codex. The reviewer uses Claude Code. Task 4 records the model and effort pins. Providers for any future roles remain undecided

Skills and profiles are then derived from the gaps the built-ins leave.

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
