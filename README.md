# IDEOS

Ansible configuration for IDEOS workstations.

## Profiles

- `human_workstations`: full interactive workstation setup for machines used
  directly by humans.
- `agent_workstations`: non-GUI developer/tooling subset for machines used by
  AI agents and automation.

Both groups are children of `ideos` in `etc/hosts`.

Both groups install Claude Code, the Codex CLI and stock CAO with the herdr
terminal backend. After the shared roles, full bootstrap runs apply pending
migrations in ID order, recording success under
`$XDG_STATE_HOME/ideos/migrations/` (default `~/.local/state/ideos/migrations/`).
Check mode and runs limited by tags or `--start-at-task` list pending migrations
without applying them. Failed migrations retry on the next full run.
[CAO skills and migration plan](spec/SPEC-cao-skills.md)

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

For iOS shell access to herdr sessions, bootstrap installs `mosh`, Moshi's
host helper (`moshi-hook`), and its Claude Code and Codex hooks. It also turns
off Codex's shared background server so hook installation is non-interactive.
Connect Tailscale on your phone, then pair Moshi with `SAM` using Easy Pair:

1. On `SAM`, turn off Tailscale SSH with `tailscale set --ssh=false` and keep
   macOS Remote Login enabled for `sam` — Easy Pair relies on the OS sshd and
   the account's `authorized_keys`
2. Run `moshi-hook host setup` on `SAM` (not from the phone)
3. In Moshi on your phone, open Easy Pair and scan the QR code shown on `SAM`
   — treat the QR as a temporary access token and do not share it
4. Run `moshi-hook doctor` on `SAM` to check the setup

Connect to `sam@<SAM tailscale IP>`. If `mosh-server` is not found on PATH,
set the client's server command to `/opt/homebrew/bin/mosh-server`. If the
macOS firewall is enabled, allow incoming connections for `mosh-server`.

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
