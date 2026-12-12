"""One-time removal of IDEOS's paired provider install using CAO's installed Python.

Commands and ownership rules were carried forward from the retired role's
providers.py and legacy.py. Standalone installs are reported, never retired here.
"""
from importlib import resources
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


PROFILE_NAMES = ("code_supervisor", "developer", "reviewer")
PROFILE_SIGNATURE = "~/.local/share/ideos/agent-skills/status.json"
MARKETS = {"claude": "addy-agent-skills", "codex": "agent-skills"}
CLI_TIMEOUT_SECONDS = 30


def account_path(variable, default):
    return Path(os.environ.get(variable) or default).expanduser().resolve()


def check_standalone(home, claude, state):
    agents = home / ".agents"
    lock = agents / ".skill-lock.json"
    data = json.loads(lock.read_text()) if lock.exists() else {"skills": {}}
    owned = {name for name, info in data["skills"].items()
             if info.get("source") == "addyosmani/agent-skills"}
    # The old installer also rejected untracked collisions with its skill catalog
    names = {p.parent.name for p in state.glob("versions/*/plugins/agent-skills/skills/*/SKILL.md")}
    found = []
    for name in sorted(owned | names):
        if not re.fullmatch(r"[\w-]+", name):
            raise RuntimeError(f"Invalid standalone skill name in {lock}: {name}")
        if name in owned:
            found.append(f"{lock}: skills.{name} (source addyosmani/agent-skills)")
        src, link = agents / "skills" / name, claude / "skills" / name
        if os.path.lexists(src):
            found.append(str(src))
        if os.path.lexists(link):
            label = "Claude symlink" if link.is_symlink() and link.resolve() == src.resolve() else "unmanaged Claude collision"
            found.append(f"{link} ({label})")
    if found:
        raise RuntimeError("Standalone skills require manual retirement before migration:\n" + "\n".join(found))


def leftover_configuration(folder, market):
    found = []
    if not folder.exists():
        return found
    for directory, _, files in os.walk(folder, followlinks=False):
        for name in files:
            path = Path(directory) / name
            # Only provider configuration/registration formats, never credentials or logs
            if path.suffix not in {".json", ".toml", ".yaml", ".yml"} or path.is_symlink():
                continue
            content = path.read_bytes()
            if any(word.encode() in content for word in (market, "addyosmani/agent-skills")):
                found.append(str(path))
    return sorted(found)


def cli(home, provider, *args):
    command = [provider, *args]
    try:
        result = subprocess.run(command, cwd=home, text=True, capture_output=True, timeout=CLI_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f"{' '.join(command)} timed out after {CLI_TIMEOUT_SECONDS} seconds") from error
    if result.returncode:
        raise RuntimeError(f"{provider} {' '.join(args)} failed: {result.stderr.strip() or result.stdout.strip()}")
    return json.loads(result.stdout) if args[-1] == "--json" else None


def inventory(home, provider):
    markets = cli(home, provider, "plugin", "marketplace", "list", "--json")
    if provider == "codex":
        markets = markets["marketplaces"]
        if not any(m["name"] == MARKETS[provider] for m in markets):
            return [], markets
        plugins = cli(home, provider, "plugin", "list", "--marketplace", MARKETS[provider], "--json")["installed"]
    else:
        plugins = cli(home, provider, "plugin", "list", "--json")
    return plugins, markets


def known_source(source, state):
    if source in {"addyosmani/agent-skills", "https://github.com/addyosmani/agent-skills",
                  "https://github.com/addyosmani/agent-skills.git"}:
        return True
    if not source:
        return False
    try:
        parts = Path(source).resolve().relative_to(state / "versions").parts
    except ValueError:
        return False
    return bool(parts and re.fullmatch(r"[0-9a-f]{40}", parts[0])
                and parts[1:] in ((), ("plugins", "agent-skills")))


def unregister(home, folders, state):
    before = {}
    # Inventory and validate both providers before changing either one
    for provider, folder in folders.items():
        market = MARKETS[provider]
        if not shutil.which(provider):
            leftovers = leftover_configuration(folder, market)
            if leftovers:
                raise RuntimeError(f"{provider} CLI is missing but Addy configuration remains:\n" + "\n".join(leftovers))
            continue
        plugins, markets = inventory(home, provider)
        key = "id" if provider == "claude" else "pluginId"
        for plugin in plugins:
            if plugin[key].endswith("@" + market):
                if plugin[key] != "agent-skills@" + market or (provider == "claude" and plugin["scope"] != "user"):
                    raise RuntimeError(f"Unmanaged plugin in Addy's marketplace: {plugin[key]}")
        for entry in markets:
            if entry["name"] == market:
                source = (entry.get("path") or entry.get("repo") or entry.get("url")) if provider == "claude" else entry.get("marketplaceSource", {}).get("source")
                if not known_source(source, state):
                    raise RuntimeError(f"Unmanaged marketplace collision: {provider} {market}")
        before[provider] = plugins, markets

    changed = False
    for provider, (plugins, markets) in before.items():
        market = MARKETS[provider]
        plugin_id = "agent-skills@" + market
        key = "id" if provider == "claude" else "pluginId"
        if any(p[key] == plugin_id for p in plugins):
            if provider == "claude":
                cli(home, provider, "plugin", "uninstall", "--scope", "user", "--keep-data", plugin_id)
            else:
                cli(home, provider, "plugin", "remove", plugin_id)
            changed = True
        if any(m["name"] == market for m in markets):
            cli(home, provider, "plugin", "marketplace", "remove", market)
            changed = True

    for provider in before:
        plugins, markets = inventory(home, provider)
        market = MARKETS[provider]
        key = "id" if provider == "claude" else "pluginId"
        if any(p[key].endswith("@" + market) for p in plugins) or any(m["name"] == market for m in markets):
            raise RuntimeError(f"Addy registrations remain after removal: {provider} {market}")
    return changed


def restore_profiles():
    from cli_agent_orchestrator.constants import AGENT_CONTEXT_DIR, CAO_HOME_DIR, LOCAL_AGENT_STORE_DIR
    from cli_agent_orchestrator.services.settings_service import (
        get_disabled_agent_dirs, get_extra_agent_dirs, installed_context_lookup_dirs, usable_agent_dirs,
    )
    from cli_agent_orchestrator.utils.agent_profiles import _read_agent_profile_source
    from cli_agent_orchestrator.utils.paths import normalized_path

    settings = CAO_HOME_DIR / "settings.json"
    if settings.exists() and not isinstance(json.loads(settings.read_text()), dict):
        raise RuntimeError(f"Invalid CAO settings: {settings}")
    changed = False
    for folder in [LOCAL_AGENT_STORE_DIR, *installed_context_lookup_dirs(AGENT_CONTEXT_DIR)]:
        for name in PROFILE_NAMES:
            # CAO supports both flat and nested profiles in the context folder
            for path in [folder / f"{name}.md", folder / name / "agent.md"]:
                if path.is_file() and PROFILE_SIGNATURE in path.read_text():
                    path.unlink()
                    if path.name == "agent.md" and not any(path.parent.iterdir()):
                        path.parent.rmdir()
                    changed = True

    packaged = resources.files("cli_agent_orchestrator.agent_store")
    disabled = {normalized_path(d) for d in get_disabled_agent_dirs()}
    folders = [LOCAL_AGENT_STORE_DIR, *map(Path, usable_agent_dirs().values()), *map(Path, get_extra_agent_dirs())]
    failures = []
    for name in PROFILE_NAMES:
        if _read_agent_profile_source(name) != (packaged / f"{name}.md").read_text():
            candidates = sorted({str(path) for folder in folders if normalized_path(folder) not in disabled
                                 for path in [folder / f"{name}.md", folder / name / "agent.md"] if path.is_file()})
            failures.append(f"CAO profile still overrides the built-in: {name}\n" + "\n".join(candidates))
    if failures:
        raise RuntimeError("\n".join(failures))
    return changed


def migrate():
    home = Path.home().resolve()
    os.chdir(home)
    state = home / ".local/share/ideos/agent-skills"
    folders = {"claude": account_path("CLAUDE_CONFIG_DIR", home / ".claude"),
               "codex": account_path("CODEX_HOME", home / ".codex")}
    check_standalone(home, folders["claude"], state)
    changed = unregister(home, folders, state)
    changed = restore_profiles() or changed
    retired, destination = state / "retired-skills", state.parent / "retired-skills"
    if os.path.lexists(retired):
        if os.path.lexists(destination):
            raise RuntimeError(f"Retirement destination already exists: {destination}; left both folders unchanged")
        retired.rename(destination)
        changed = True
    if state.exists():
        shutil.rmtree(state)
        changed = True
    return changed


if __name__ == "__main__":
    try:
        print(json.dumps({"changed": migrate()}))
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(str(error))
