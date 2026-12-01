"""Refresh Addy's native plugins together, recovering the last verified local pair."""
import argparse
import fcntl
import os
from pathlib import Path
import shutil
import sys
import tempfile

from legacy import retire_standalone, tree_id, write_json
from providers import Providers, read_json, require, run

SOURCE = "https://github.com/addyosmani/agent-skills.git"


def fetch_revision(state, source):
    mirror = state / "upstream.git"
    if not mirror.exists():
        run(["git", "init", "--bare", str(mirror)])
    git = ["git", "--git-dir", str(mirror)]
    # Fetch HEAD itself so renaming the upstream default branch also works.
    run([*git, "fetch", "--no-tags", "--force", source, "HEAD:refs/ideos/upstream"])
    return run([*git, "rev-parse", "refs/ideos/upstream^{commit}"]).strip()


def local_catalog(payload):
    catalog = read_json(payload / ".claude-plugin/marketplace.json")
    plugins = [p for p in catalog["plugins"] if p["name"] == "agent-skills"]
    require(len(plugins) == 1 and catalog["name"] == "addy-agent-skills", "Unexpected Claude catalog")
    plugins[0]["source"] = "./plugins/agent-skills"
    catalog["plugins"] = plugins
    return catalog


def snapshot(state, revision):
    git = ["git", "--git-dir", str(state / "upstream.git")]
    versions = state / "versions"
    versions.mkdir(exist_ok=True)
    market = versions / revision
    if not market.exists():
        with tempfile.TemporaryDirectory(dir=versions) as directory:
            temp = Path(directory) / "market"
            payload = temp / "plugins/agent-skills"
            payload.mkdir(parents=True)
            run([*git, "--work-tree", str(payload), "restore", "--source", revision, "--worktree", "--", "."])
            (temp / ".claude-plugin").mkdir()
            write_json(temp / ".claude-plugin/marketplace.json", local_catalog(payload))
            run([*git, "update-ref", "refs/ideos/snapshots/" + revision, revision])
            temp.rename(market)
    payload = market / "plugins/agent-skills"
    expected = run([*git, "rev-parse", revision + "^{tree}"]).strip()
    require(tree_id(payload).hex() == expected, f"Managed plugin changed on disk: {payload}")
    require(read_json(market / ".claude-plugin/marketplace.json") == local_catalog(payload),
            f"Managed catalog changed on disk: {market}")
    catalog = read_json(payload / ".agents/plugins/marketplace.json")
    entries = [p["source"] for p in catalog["plugins"] if p["name"] == "agent-skills"]
    require(catalog["name"] == "agent-skills" and len(entries) == 1
            and entries[0].get("source") == "local"
            and (payload / entries[0]["path"]).resolve() == payload,
            "Codex catalog must install agent-skills from the saved local payload")
    return market


def staged_probe(market, env, store, state):
    with tempfile.TemporaryDirectory(prefix="probe-", dir=state) as tmp:
        codex = Path(tmp) / "codex"
        codex.mkdir()
        # Use the exact provisioned CAO shell/sandbox profile in the isolated probe.
        isolated = dict(env, CODEX_HOME=str(codex), CLAUDE_CONFIG_DIR=str(Path(tmp) / "claude"))
        pair = Providers(market, isolated, store)
        filename = pair.codex_profile() + ".config.toml"
        shutil.copyfile(Path(env["CODEX_HOME"]) / filename, codex / filename)
        pair.install()


def refresh(state, source, env, store, agents):
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (state / "refresh.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        status = state / "status.json"
        previous = read_json(status) if status.is_file() else {}
        good = previous.get("revision")
        claude = Path(env["CLAUDE_CONFIG_DIR"])

        def record(phase, revision, **extra):
            write_json(status, {"status": phase, "revision": revision, **extra})

        def restore():
            if good:
                prior = Providers(snapshot(state, good), env, store)
                try:
                    prior.verify()
                except Exception:
                    record("refreshing", good, candidate=candidate)
                    prior.install()
                record("ready", good)
            else:
                record("unverified", None)

        candidate = previous.get("candidate")
        try:
            if previous.get("status") == "refreshing":
                restore()
            run(["codex", "--version"], env=env)
            candidate = fetch_revision(state, source)
            target = Providers(snapshot(state, candidate), env, store)
            names = {p.parent.name for p in (target.payload / "skills").glob("*/SKILL.md")}
            archive = state / "retired-skills"
            migrate = retire_standalone(agents, claude, archive, names, inspect_only=True)
            staged_probe(target.market, env, store, state)
            needs_install = True
            try:
                target.verify()
                needs_install = False
            except (ValueError, KeyError, RuntimeError, OSError):
                pass
            if not needs_install and not migrate and candidate == good and previous.get("status") == "ready":
                return f"unchanged {good}"
            record("refreshing", good, candidate=candidate)
            if needs_install:
                target.install()
            retire_standalone(agents, claude, archive, names)
            target.verify()
            record("ready", candidate)
            return f"changed {candidate}"
        # Roll back even if a provider changes its output schema during activation.
        # Process interruption leaves the refresh marker for the next invocation.
        except Exception as error:
            try:
                restore()
            except Exception as recovery:
                record("unverified", good, candidate=candidate)
                raise RuntimeError(f"Refresh {candidate or source} failed: {error}. Recovery failed: {recovery}") from recovery
            outcome = f"restored {good}" if good else "no verified install"
            raise RuntimeError(f"Refresh {candidate or source} failed: {error} ({outcome})") from error


def main():
    os.umask(0o077)
    home = Path.home()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, default=home / ".local/share/ideos/agent-skills")
    parser.add_argument("--source", default=SOURCE)
    parser.add_argument("--agent-store", type=Path, required=True)
    parser.add_argument("--agents-dir", type=Path, default=home / ".agents")
    args = parser.parse_args()
    env = dict(os.environ)
    env.setdefault("CODEX_HOME", str(home / ".codex"))
    env.setdefault("CLAUDE_CONFIG_DIR", str(home / ".claude"))
    print(refresh(args.state_dir.resolve(), args.source, env, args.agent_store.resolve(), args.agents_dir))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, RuntimeError, OSError) as error:
        sys.exit(str(error))
