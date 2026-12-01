"""Retire only Addy skills whose installed contents still match the skills CLI lock."""
import hashlib
import json
import os
import re
import tempfile


def write_json(path, value):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
        json.dump(value, tmp, indent=2)
        tmp.write("\n")
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, path)


def object_id(kind, content):
    header = kind + b" " + str(len(content)).encode() + b"\0"
    return hashlib.sha1(header + content).digest()


def tree_id(path):
    # Git orders subtrees as if their names ended in a slash.
    entries = []
    for child in path.iterdir():
        name = os.fsencode(child.name)
        sort_name = name
        if child.is_symlink():
            mode, digest = b"120000", object_id(b"blob", os.fsencode(os.readlink(child)))
        elif child.is_dir():
            sort_name += b"/"
            mode, digest = b"40000", tree_id(child)
        elif child.is_file():
            mode = b"100755" if child.stat().st_mode & 0o100 else b"100644"
            digest = object_id(b"blob", child.read_bytes())
        else:
            raise ValueError(f"Unexpected file type in skill: {child}")
        entries.append((sort_name, mode + b" " + name + b"\0" + digest))
    return object_id(b"tree", b"".join(entry for _, entry in sorted(entries)))


def retire_standalone(agents, claude, archive, names, *, inspect_only=False):
    lock = agents / ".skill-lock.json"
    data = json.loads(lock.read_text()) if lock.exists() else {"skills": {}}
    skills = data["skills"]
    owned = {name for name, info in skills.items() if info.get("source") == "addyosmani/agent-skills"}
    moves = []
    for name in sorted(owned | names):
        if not re.fullmatch(r"[\w-]+", name):
            raise ValueError(f"Invalid skill name: {name}")
        src, dest = agents / "skills" / name, archive / name
        link = claude / "skills" / name
        if name not in owned:
            if os.path.lexists(src) or os.path.lexists(link):
                raise ValueError(f"Unmanaged skill collision: {name}")
            continue
        if os.path.lexists(link) and (not link.is_symlink() or link.resolve() != src.resolve()):
            raise ValueError(f"Unmanaged Claude skill: {name}")
        if src.is_symlink() or (os.path.lexists(src) and not src.is_dir()):
            raise ValueError(f"Unexpected standalone skill: {name}")
        if src.exists() and dest.exists():
            raise ValueError(f"Existing retirement backup for {name}: {dest}")
        existing = src if src.exists() else dest
        if existing.exists() and (existing.is_symlink() or tree_id(existing).hex() != skills[name].get("skillFolderHash")):
            raise ValueError(f"Edited standalone skill: {name}. Preserve or relocate it before retrying.")
        moves.append((name, src, dest, link))

    if not moves or inspect_only:
        return bool(moves)
    archive.mkdir(parents=True, exist_ok=True)
    for name, src, dest, link in moves:
        if link.is_symlink():
            link.unlink()
        if src.exists():
            src.rename(dest)
        del skills[name]
    write_json(lock, data)
    return True
