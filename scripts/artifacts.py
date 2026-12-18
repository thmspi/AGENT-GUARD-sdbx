"""Deployment artifact integrity.

Purpose:
    Seal and restore exact plan files, rejecting unsafe or altered members.

Responsibilities:
    - Bundle the approved Terraform plan and exact deployment artifacts.
    - Verify integrity and reject unsafe archive members during restoration.
"""

import hashlib
import json
import sys
import tarfile
from pathlib import Path


def digest(data):
    return hashlib.sha256(data).hexdigest()


def pack(root: Path, plan: Path, target: Path):
    files = {"plan": plan.read_bytes()}
    files.update(
        {
            p.relative_to(root).as_posix(): p.read_bytes()
            for p in sorted((root / "artifacts").rglob("*"))
            if p.is_file()
        }
    )
    import io

    manifest = json.dumps(
        {name: digest(data) for name, data in files.items()}, sort_keys=True
    ).encode()
    with tarfile.open(target, "w") as archive:
        for name, data in {**files, "hashes.json": manifest}.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o600
            archive.addfile(info, io.BytesIO(data))


def restore(bundle: Path, root: Path, plan: Path):
    with tarfile.open(bundle) as archive:
        files = {}
        for member in archive:
            path = Path(member.name)
            if (
                not member.isfile()
                or path.is_absolute()
                or ".." in path.parts
                or member.name in files
                or not (
                    member.name in {"hashes.json", "plan"}
                    or member.name.startswith("artifacts/")
                )
            ):
                raise ValueError("Unsafe deployment archive")
            files[member.name] = archive.extractfile(member).read()
    expected = json.loads(files.pop("hashes.json"))
    if "plan" not in files or expected != {
        name: digest(data) for name, data in files.items()
    }:
        raise ValueError("Deployment checksum mismatch")
    # Verify everything before writing any deployment input.

    for name, data in files.items():
        target = plan if name == "plan" else root / name
        if target.is_symlink() or any(parent.is_symlink() for parent in target.parents):
            raise ValueError("Symlink in deployment destination")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


if __name__ == "__main__":
    operation, root, plan, bundle = sys.argv[1:]
    if operation == "pack":
        pack(Path(root), Path(plan), Path(bundle))
    elif operation == "restore":
        restore(Path(bundle), Path(root), Path(plan))
    else:
        raise ValueError("Unknown operation")
