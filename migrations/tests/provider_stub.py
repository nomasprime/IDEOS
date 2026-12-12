"""Provider registration stub, copied to claude/codex in the temporary PATH."""
import json
import os
from pathlib import Path
import sys

provider = Path(sys.argv[0]).name
home = Path(os.environ["HOME"])
assert Path.cwd() == home, "Provider commands must run from the account home"
config = Path(os.environ["CLAUDE_CONFIG_DIR" if provider == "claude" else "CODEX_HOME"])
path = config / "registrations.json"
data = json.loads(path.read_text())
args = sys.argv[1:]
with (home / "provider-calls.jsonl").open("a") as log:
    log.write(json.dumps([provider, *args]) + "\n")
market = "addy-agent-skills" if provider == "claude" else "agent-skills"
plugin = "agent-skills@" + market
key = "id" if provider == "claude" else "pluginId"
if args == ["plugin", "marketplace", "list", "--json"]:
    print(json.dumps(data["marketplaces"] if provider == "claude" else {"marketplaces": data["marketplaces"]}))
elif provider == "codex" and args == ["plugin", "list", "--json"]:
    sys.exit("Codex plugin listing must be filtered with --marketplace agent-skills")
elif args in (["plugin", "list", "--json"], ["plugin", "list", "--marketplace", market, "--json"]):
    items = data["plugins"]
    if "--marketplace" in args:
        assert any(m["name"] == market for m in data["marketplaces"]), "Marketplace is not registered"
        items = [p for p in items if p[key].endswith("@" + market)]
    print(json.dumps(items if provider == "claude" else {"installed": items}))
else:
    assert (home / ".local/share/ideos/agent-skills").exists(), "State removed before unregistration"
    expected = (["plugin", "uninstall", "--scope", "user", "--keep-data", plugin] if provider == "claude"
                else ["plugin", "remove", plugin])
    if args == expected:
        if (home / "fail-uninstall").exists():
            sys.exit("Injected uninstall failure")
        if not (home / "keep-registration").exists():
            data["plugins"] = [p for p in data["plugins"] if p[key] != plugin]
    elif args == ["plugin", "marketplace", "remove", market]:
        data["marketplaces"] = [m for m in data["marketplaces"] if m["name"] != market]
    else:
        sys.exit("Unexpected command: " + repr(args))
    path.write_text(json.dumps(data))
