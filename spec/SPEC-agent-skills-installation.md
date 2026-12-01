# Install Addy’s skills for Claude Code and Codex

Status: Implemented in IDEOS. Live provisioning is pending.

## Objective

An IDEOS bootstrap gives the target user a working Codex CLI, Claude Code, and the same Addy skills on either workstation group. Older workstations may have a separately installed Claude plugin alongside standalone skills in `~/.agents/skills/` and symlinks under `~/.claude/skills/`. Those older copies can have broken links to the Definition of Done and security checklists.

Install the latest skills from the upstream default branch on each bootstrap or managed refresh. An upstream update should reach both providers on the next run without an IDEOS edit. [Upstream repository](https://github.com/addyosmani/agent-skills)

## Provisioning and updates

The shared `ideos` play provisions the Homebrew `codex` CLI and `claude-code` casks. The `agent-skills` role runs after the CAO profiles have been installed. It checks `codex --version` on the target account’s provisioning PATH. The operator signs in to each provider for interactive sessions. [Homebrew CLI cask](https://formulae.brew.sh/cask/codex)

On each bootstrap or managed refresh, fetch the current upstream default branch once. Keep the complete fetched plugin in a target-user directory outside project checkouts. Store a candidate and the last revision that passed discovery in both providers. The observed Git revision identifies their contents for diagnostics and recovery. Each subsequent refresh resolves upstream again.

- **Claude Code** — Register a local marketplace named `addy-agent-skills` and enable `agent-skills@addy-agent-skills`. Its catalog entry points to the saved plugin by a relative path such as `./plugins/agent-skills`. The upstream catalog entry points back to GitHub, so copying that catalog alone would fetch from the network during recovery. Keep the plugin payload intact. [Claude local marketplace sources](https://code.claude.com/docs/en/plugins/create-marketplace) · [Addy’s Claude catalog](https://github.com/addyosmani/agent-skills/blob/main/.claude-plugin/marketplace.json)
- **Codex** — Register that same saved plugin directory as a local marketplace with the native CLI. Its bundled catalog already resolves the plugin relative to itself. Install `agent-skills@agent-skills`. [Addy’s Codex catalog](https://github.com/addyosmani/agent-skills/blob/main/.agents/plugins/marketplace.json)

### Success and recovery on every refresh

1. Serialize managed refreshes for the target account. Stage the candidate in isolated local marketplace registrations and probe it with the managed profiles. During activation, mark the per-user install as being refreshed, switch only Addy’s entries and start fresh provider processes as the CAO user. Retain the previous working source and registration until both providers pass
2. Check the managed interface below on **every refresh**, including a run at the same upstream revision. Compare the actually loaded command, persona, skill and reference files used by the profiles with the candidate content. Reconcile a stale provider cache for this plugin even if its manifest version is unchanged. A matching version string or catalog listing alone is insufficient
3. Record success only when both providers resolve the candidate. On a partial update, interrupted activation, or failed probe, restore both registrations to the saved working local source, refresh or reinstall Addy’s entry as needed, and repeat the same probes. Report the rejected revision and failed check. Recovery must work with the upstream host unavailable. If no working pair exists on a first install, or recovery itself fails, report the installation as unverified

If Claude still loads the old files after an update, point the managed local source at the desired saved payload and reinstall just this user-scoped plugin. The same commands apply when restoring the last working payload. Check the loaded files and command inventory afterwards.

```sh
claude plugin uninstall --scope user --keep-data agent-skills@addy-agent-skills
claude plugin install --scope user agent-skills@addy-agent-skills
claude plugin details agent-skills
```

Mark the pair ready for CAO dispatch only after both target-user probes pass. An interrupted activation retains its refresh marker until recovery finishes. Preserve unrelated marketplace registrations, plugins, scopes and user settings throughout.

## Provider interface

| Consumer | Observable result on the target account |
| --- | --- |
| Claude supervisor | The enabled plugin exposes the workflow’s operator entry points under `/agent-skills:…`, including `build`, `constraints` and `ship`. Claude can resolve the command files and the specialist instructions referenced by the installed shipping command |
| Codex developer | The developer profile requests `agent-skills:incremental-implementation` and `agent-skills:test-driven-development`. Both resolve to the native plugin cache with readable shared checklists |
| Claude reviewer | Claude can invoke `agent-skills:code-review-and-quality` and open its referenced checklists |

The IDEOS profiles reference namespaced skills explicitly. Check each named skill and the ten operator commands `a11y`, `build`, `code-simplify`, `constraints`, `plan`, `review`, `ship`, `spec`, `test` and `webperf`. Discover additions from the Claude command directories declared in the fetched manifest. Each required name must resolve in the native provider, with its referenced shared checklists readable. If upstream renames a skill used by a profile, the probe reports the missing name.

## Repository conventions

`site.yml` imports `hosts.yml`. The shared `ideos` play covers `human_workstations` and `agent_workstations`. Keep the installation in that shared scope. The existing CAO profile and Codex sandbox files live under `roles/aws-cao/files/`.

Use the target account’s configured paths when installing user files. The existing profile copy follows this convention.

```yaml
ansible.builtin.copy:
  src: agent-store/
  dest: "{{ ansible_env.CAO_HOME_DIR | default(ansible_env.HOME ~ '/.aws/cli-agent-orchestrator', true) }}/agent-store/"
```

The role keeps the fetched Git objects, local marketplaces, verified revision and migration backups under `~/.local/share/ideos/agent-skills/`. CAO profiles consult `status.json` before starting or dispatching work. A `ready` record includes the verified upstream commit. A worker receives the same revision in its assignment. A refresh that cannot verify both plugins fails the Ansible task. Rerun the role to recover an interrupted switch. If it reports an edited standalone skill, preserve or relocate that copy before retrying. Retired originals remain under `retired-skills/`.

## Commands and acceptance checks

From the IDEOS checkout, use the existing syntax check and provisioning entry points. The second and third commands target different machines.

```sh
ansible-playbook -i etc/hosts site.yml --syntax-check
bin/bootstrap --limit localhost
ansible-playbook -i etc/hosts site.yml --limit SAM --diff --ask-become-pass
```

Use native discovery as the CAO account during refresh. The CLI output supplies the enabled plugin, component inventory and model-visible names. Follow the resolved paths to check the actual contents. On a provisioned target also exercise the real CAO entry point with the authenticated providers.

```sh
claude --version
codex --version
claude plugin list --json
claude plugin details agent-skills
codex plugin list --marketplace agent-skills --json
codex --profile cao-writable debug prompt-input
cao profile list
```

- On a clean account, verify the provider interface above after provisioning and normal sign-in. Follow the installed skills’ references to their completion criteria, testing guidance and security checklist
- On an account with Addy Osmani’s `addy-agent-skills` marketplace already enabled, migrate its registration to the managed local source under the same name. Verify discovery before retiring older Addy directories, Claude symlinks and matching `~/.agents/.skill-lock.json` entries. A user-edited or ambiguous collision needs a decision before replacement. Verify unrelated plugins, skills and lock entries such as `pulumi-*` and `find-skills` survive
- Change skill content while keeping its manifest version. Both running inventories must resolve the changed content after refresh. A repeat against unchanged content runs both probes and reports no managed changes
- In a test marketplace, rename a required skill, then separately interrupt the update after one provider switches. With upstream unavailable, recover the previous content in both providers, including Claude’s slash commands and Codex’s named skills. A later refresh must still check upstream for new work

## Verification status

The regression suite uses temporary accounts, a local Git fixture, and the installed Claude and Codex CLIs. Run it from the IDEOS checkout.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s roles/agent-skills/tests -v
```

An isolated Ansible run with Claude Code 2.1.323 and Codex 0.171.0 installed upstream revision `e997ac5` over an existing GitHub-backed Claude registration. It migrated copies of 25 standalone skills, preserved an unrelated plugin in each provider, and reported zero changes on a second run. The revision identifies the test input. Each bootstrap fetches upstream again. Authenticated CAO sessions on the live workstations still need a rollout check.
