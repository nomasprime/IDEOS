"""Repository skill contract; import with CAO's installed Python, not the controller's.

CAO load_skill returns only the body. Resource references therefore use the fixed
installed path ~/.local/share/ideos/cao/skills/<skill>/... ($HOME and absolute
home paths are also recognized). Markdown delimiters and prose punctuation are
not part of a referenced path.
"""
from pathlib import Path
import re

import frontmatter
from cli_agent_orchestrator.utils.skills import agent_skills_limit_violations, validate_skill_folder

INSTALLED_PATH = re.compile(
    r"(?:~|\$HOME|\$\{HOME\}|/[^\s`\"'<>]*?)/\.local/share/ideos/cao/skills/"
    r"([^\s`\"'<>()[\]{}]+)"
)


def validate(source):
    """Return all contract violations, including paths to the offending skills."""
    root = Path(source)
    errors = []
    for folder in sorted(root.iterdir()):
        if folder.name == ".gitkeep" and not folder.is_symlink():
            continue
        links = [entry for entry in [folder, *folder.rglob("*")] if entry.is_symlink()]
        if links:
            errors.extend(f"{entry}: symlinks are not allowed" for entry in links)
            continue
        try:
            metadata = validate_skill_folder(folder)
        except (ValueError, FileNotFoundError) as exc:
            errors.append(f"{folder}: {exc}")
            continue
        if not metadata.name.startswith("ideos-"):
            errors.append(f"{folder}: skill names must start with ideos-")
        errors.extend(f"{folder}: {code}: {message}"
                      for code, message in agent_skills_limit_violations(folder))
        body = frontmatter.loads((folder / "SKILL.md").read_text()).content
        for match in INSTALLED_PATH.finditer(body):
            relative = match.group(1).rstrip(".,;:")
            target = root / relative
            if (not target.resolve().is_relative_to(folder.resolve())
                    or not target.exists() or target.name == ".gitkeep"):
                errors.append(f"{folder}: installed path does not exist in this skill: {match.group(0)}")
    return errors
