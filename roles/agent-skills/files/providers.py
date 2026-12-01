"""Install and probe the two native plugin marketplaces as the target account."""
import json
from pathlib import Path
import re
import subprocess

from legacy import tree_id


CLAUDE_MARKET = "addy-agent-skills"
CODEX_MARKET = "agent-skills"
CLAUDE_PLUGIN = "agent-skills@" + CLAUDE_MARKET
CODEX_PLUGIN = "agent-skills@" + CODEX_MARKET
COMMANDS = set("a11y build code-simplify constraints plan review ship spec test webperf".split())
SHIP_AGENTS = {"code-reviewer", "security-auditor", "test-engineer"}


def read_json(path):
    return json.loads(path.read_text())


def run(args, env=None, cwd=None):
    result = subprocess.run(args, env=env, cwd=cwd, text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError(f"{' '.join(map(str, args))}: {result.stderr.strip() or result.stdout.strip()}")
    return result.stdout


def require(condition, message):
    if not condition:
        raise ValueError(message)


def paths(root, value):
    result = [root / part for part in ([value] if isinstance(value, str) else value)]
    for path in result:
        require(path.resolve().is_relative_to(root.resolve()) and path.exists(),
                f"Missing or external component: {path}")
    return result


def component_files(locations):
    files = {}
    for path in locations:
        for file in ([path] if path.is_file() else path.rglob("*.md")):
            if file.suffix == ".md":
                name = file.parent.name if file.name == "SKILL.md" else file.stem
                files.setdefault(name, file)
    return files


def check_copy(source, installed):
    require(installed.exists(), f"Missing plugin content: {installed}")
    if source.resolve() != installed.resolve():
        if source.is_dir():
            require(installed.is_dir() and tree_id(source) == tree_id(installed), f"Stale plugin content: {installed}")
        else:
            require(installed.is_file() and source.read_bytes() == installed.read_bytes(), f"Stale component: {installed}")


class Providers:
    def __init__(self, market, env, agent_store):
        self.market = market
        self.payload = market / "plugins/agent-skills"
        self.env = env
        self.agent_store = agent_store
        self.manifest = read_json(self.payload / ".claude-plugin/plugin.json")
        self.codex_home = Path(env["CODEX_HOME"])

    def cli(self, *args):
        # A neutral working directory excludes repository-local marketplace overrides.
        return run(args, env=self.env, cwd=self.market)

    def inventory(self, *args):
        return json.loads(self.cli(*args, "--json"))

    def skill_names(self, profile, *, required=True):
        body = (self.agent_store / (profile + ".md")).read_text()
        names = set(re.findall(r"(?<!/)\bagent-skills:([a-z0-9-]+)", body))
        require(names or not required, f"No namespaced skills declared in {profile}")
        return names

    def validate_skills(self, root, names):
        for name in names:
            skill = root / name / "SKILL.md"
            require(skill.is_file(), f"Missing required skill {name}: {skill}")
            for relative in re.findall(r"(?:\.\./)*(?:references/)[\w./-]+\.md", skill.read_text()):
                require((skill.parent / relative).is_file(), f"{skill}: missing {relative}")

    def check_claude(self):
        listing = self.inventory("claude", "plugin", "list")
        item = next((p for p in listing if p["id"] == CLAUDE_PLUGIN and p["scope"] == "user"), {})
        require(item.get("enabled"), f"{CLAUDE_PLUGIN} is not enabled at user scope")
        root = Path(item.get("readFromFolder") or item["installPath"])
        details = self.cli("claude", "plugin", "details", "agent-skills")
        require(f"Source: {CLAUDE_PLUGIN}" in details, "Claude resolved another agent-skills plugin")
        command_paths = paths(self.payload, self.manifest.get("commands", "./commands"))
        command_files = component_files(command_paths)
        commands = set(command_files)
        require(COMMANDS <= commands, f"Missing operator commands: {sorted(COMMANDS - commands)}")
        agents = paths(self.payload, self.manifest.get("agents", "./agents"))
        personas = set(component_files(agents))
        ship = command_files["ship"]
        declared = set(re.findall(r"^\d+\. \*\*`([\w-]+)`\*\*", ship.read_text(), re.M))
        expected = declared or SHIP_AGENTS
        require(expected <= personas, f"Missing shipping personas: {sorted(expected - personas)}")
        skills = self.skill_names("reviewer") | self.skill_names("code_supervisor", required=False)
        for label, needed in [("Skills", commands | skills), ("Agents", personas)]:
            inventory = re.search(rf"^\s*{label} \(\d+\)\s+(.+)$", details, flags=re.M)
            loaded = set(inventory.group(1).split(", ")) if inventory else set()
            require(needed <= loaded, f"Claude {label} missing: {sorted(needed - loaded)}")
        for source in [*command_paths, *agents, self.payload / "skills", self.payload / "references"]:
            if source.exists():
                check_copy(source, root / source.relative_to(self.payload))
        check_copy(self.payload / ".claude-plugin/plugin.json", root / ".claude-plugin/plugin.json")
        self.validate_skills(root / "skills", skills)

    def check_codex(self):
        entries = self.inventory("codex", "plugin", "list", "--marketplace", CODEX_MARKET)["installed"]
        require(any(p["pluginId"] == CODEX_PLUGIN and p["enabled"] for p in entries),
                f"{CODEX_PLUGIN} is not enabled")
        prompt = json.loads(self.cli("codex", "--profile", self.codex_profile(), "debug", "prompt-input"))
        content = "\n".join(part.get("text", "") for entry in prompt for part in entry.get("content", []))
        aliases = dict(re.findall(r"^- `(r\d+)` = `([^`]+)`$", content, re.M))
        skills = self.skill_names("developer")
        cache = self.codex_home / "plugins/cache" / CODEX_MARKET / "agent-skills"
        roots = set()
        for name in skills:
            match = re.search(rf"^- agent-skills:{re.escape(name)}: .*\(file: ([^\n]+)\)$", content, re.M)
            require(match, f"Codex did not expose agent-skills:{name}")
            path = Path(match[1])
            if not path.is_absolute() and path.parts[0] in aliases:
                path = Path(aliases[path.parts[0]]).joinpath(*path.parts[1:])
            path = path.resolve()
            require(path.is_relative_to(cache.resolve()) and path.parts[-2:] == (name, "SKILL.md"),
                    f"Unexpected model-visible skill path: {path}")
            roots.add(path.parent.parent)
        require(len(roots) == 1, "Codex loaded skills from multiple plugin roots")
        root = roots.pop()
        check_copy(self.payload / "skills", root)
        check_copy(self.payload / ".codex-plugin/plugin.json", root.parent / ".codex-plugin/plugin.json")
        self.validate_skills(root, skills)

    def codex_profile(self):
        value = re.search(r"^codexProfile:[ \t]*([\w-]+)[ \t]*$",
                          (self.agent_store / "developer.md").read_text(), re.M)
        require(value, "Developer has no valid named Codex profile")
        return value[1]

    def sources(self):
        claude = next((m for m in self.inventory("claude", "plugin", "marketplace", "list")
                       if m["name"] == CLAUDE_MARKET), {})
        codex = next((m for m in self.inventory("codex", "plugin", "marketplace", "list")["marketplaces"]
                      if m["name"] == CODEX_MARKET), {})
        return claude, codex

    def known_source(self, value):
        if value in ("addyosmani/agent-skills", "https://github.com/addyosmani/agent-skills",
                     "https://github.com/addyosmani/agent-skills.git"):
            return True
        if not value:
            return False
        path = Path(value).resolve()
        versions = self.market.parent
        if not path.is_relative_to(versions):
            return False
        parts = path.relative_to(versions).parts
        return bool(parts and re.fullmatch(r"[0-9a-f]{40}", parts[0])
                    and parts[1:] in ((), ("plugins", "agent-skills")))

    def check_sources(self):
        claude, codex = self.sources()
        for entry, source in [(claude, claude.get("path") or claude.get("repo") or claude.get("url")),
                              (codex, codex.get("marketplaceSource", {}).get("source"))]:
            if entry:
                require(self.known_source(source), f"Unmanaged marketplace collision: {entry['name']}")
        return claude, codex

    def verify(self):
        claude, codex = self.check_sources()
        require(claude.get("path") == str(self.market), "Claude marketplace needs registration")
        require(codex.get("root") == str(self.payload), "Codex marketplace needs registration")
        self.check_claude()
        self.check_codex()

    def install(self):
        claude, codex = self.check_sources()
        if claude.get("path") != str(self.market):
            self.cli("claude", "plugin", "marketplace", "add", str(self.market), "--scope", "user")
        existing = self.inventory("claude", "plugin", "list")
        if any(p["id"] == CLAUDE_PLUGIN and p["scope"] == "user" for p in existing):
            self.cli("claude", "plugin", "uninstall", "--scope", "user", "--keep-data", CLAUDE_PLUGIN)
        self.cli("claude", "plugin", "install", "--scope", "user", CLAUDE_PLUGIN)
        if codex:
            installed = self.inventory("codex", "plugin", "list", "--marketplace", CODEX_MARKET)["installed"]
            require(all(i["pluginId"] == CODEX_PLUGIN for i in installed),
                    "Another installed Codex plugin uses Addy's marketplace")
            if installed:
                self.cli("codex", "plugin", "remove", CODEX_PLUGIN)
            if codex.get("root") != str(self.payload):
                self.cli("codex", "plugin", "marketplace", "remove", CODEX_MARKET)
        if codex.get("root") != str(self.payload):
            self.cli("codex", "plugin", "marketplace", "add", str(self.payload))
        self.cli("codex", "plugin", "add", CODEX_PLUGIN)
        self.verify()
