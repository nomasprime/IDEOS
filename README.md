# IDEOS

Ansible configuration for IDEOS workstations.

## Profiles

- `human_workstations`: full interactive workstation setup for machines used
  directly by humans
- `agent_workstations`: developer/tooling subset for machines used by AI agents
  and automation, including the shared Codex and Herdr desktop apps

Both groups are children of `ideos` in `etc/hosts`.

Both groups install Claude Code, the Codex CLI and CAO with the herdr-app
terminal backend. Homebrew installs the `homebrew/cask/herdr-app` cask and the
`seshness/herdr/herdr-core` formula, which provides `hc` and `herdr-core`.
CAO runs its terminals in its own herdr-core session `cao`. Herdr.app does not
show them until that session is registered as a machine from the app's core:

```sh
hc machine add --via "sh -c" --name cao-local --session cao
```

Run this outside any CAO terminal; running it inside CAO fails with
`sh -c is this core`. This registration is manual; bootstrap does not do this yet.
On human workstations, iTerm retains its `tmux` profile for separate shell sessions.

IDEOS runs `ideos_code_supervisor` and `ideos_developer` on Codex with
`gpt-6.3-astra`. The read-only supervisor uses `xhigh` effort and can use the
whole CAO MCP server for orchestration. The developer uses `high` effort and
`workspace-write`. Neither Codex profile prompts for approval. Both refuse
calls that require approval unless they're pre-approved.
IDEOS pre-approves only `send_message`, `memory_recall` and `memory_store` for
the developer. Both profiles use `codexProfile: cao-writable` to suppress
`--yolo` and set their policies in `codexConfig`. Codex owns the optional file.

`ideos_reviewer` uses Claude Code with `claude-opus-5-6`, `max` effort and
`auto` permission mode. CAO passes `--disallowedTools` to Claude Code, which
enforces the restrictions on file edits and shell commands.
[Opus 5.6 requires Claude Code 2.1.354 or later](https://code.claude.com/docs/en/model-config).
Check `claude --version` and run `brew upgrade --cask claude-code` if needed.
Bootstrap leaves an installed client at its current version.
The profiles live in `~/.local/share/ideos/cao/agents/`. CAO's stock profiles remain available.
A migration removes stock-name local copies only after verifying the IDEOS
replacements and confirming that the copies have no other edits.

After the shared roles, full bootstrap runs apply pending migrations in ID
order, recording success under
`$XDG_STATE_HOME/ideos/migrations/` (default `~/.local/state/ideos/migrations/`).
Check mode and runs limited by tags or `--start-at-task` list pending migrations
without applying them. Failed migrations retry on the next full run.
[CAO skills and migration plan](spec/SPEC-cao-skills.md)

On existing hosts, finish and stop CAO sessions, stop `cao-server` and all
`herdr` processes, and keep them stopped while running bootstrap from a separate
shell. A running CAO server keeps the backend chosen at startup even after its
settings change. The retirement migration refuses to remove the old `herdr`
formula while either service is running or CAO still selects `herdr`; stop the
services or fix the core installation and re-run bootstrap if it fails. If CAO
is missing or its backend cannot be verified, the formula is kept until CAO is
restored. After a successful bootstrap, restart CAO to use the new terminal
backend. Viewing its terminals in Herdr.app also requires the manual registration
above.

## Local Setup

Install command line developer tools:

```
xcode-select --install
```

Create an Ansible Vault password file:

```
echo p455w0rd >> ~/.ansible_password
```

For a local human workstation, run:

```
bin/bootstrap --limit localhost
```

## Mac Mini SAM

`SAM` is an `agent_workstations` host reached over Tailscale.

Bootstrap `SAM` manually first:

```
xcode-select --install
```

Then install Homebrew and the Tailscale macOS app, sign in to Tailscale, and
enable SSH for the `sam` account. Put the Tailscale IPv4 address in
`etc/hosts` as `SAM`'s `ansible_host`.

Verify Ansible can reach it:

```
ansible SAM -i etc/hosts -m ping
```

Preview changes:

```
ansible-playbook -i etc/hosts site.yml --limit SAM --check --diff --ask-become-pass
```

Apply changes:

```
ansible-playbook -i etc/hosts site.yml --limit SAM --diff --ask-become-pass
```

The playbook installs `Codex.app` on `SAM`. The remaining Codex host setup is
interactive because it requires the Codex GUI and the intended ChatGPT/Codex
workspace identity:

1. Open `Codex.app`
2. Sign in with the intended ChatGPT/Codex workspace identity
3. Enable Codex remote access in the app
4. Pair phones from the ChatGPT mobile app using the QR-code flow shown by
   Codex on `SAM`
5. Confirm `SAM` remains awake, online, and signed in to Tailscale

Other Macs can still connect to `SAM` over Tailscale for shell access:

```
ssh sam@SAM
```

## Useful Commands

List the inventory:

```
ansible-inventory -i etc/hosts --list
```

Run only human workstations:

```
ansible-playbook -i etc/hosts site.yml --limit human_workstations --diff
```

Run only agent workstations:

```
ansible-playbook -i etc/hosts site.yml --limit agent_workstations --diff --ask-become-pass
```
