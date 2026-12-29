#!/usr/bin/env -S uv run --script
# /// script
# dependencies = ["ruamel.yaml"]
# ///
"""Seals a sops file's secrets in place: everything else in its text stays as written.

`mac_only_encrypted` must be `true`: the MAC then covers only those values.

A secret can come from a file: `prod.keys: { inline_xz: !file ~/dumps/prod.keys }` (from the
file's folder, `~` allowed). Under a key ending in xz it's `xz -c FILE | base64`, else its text.

sops gets the data as JSON, types and key order kept. The plaintext of values already sealed
comes from the file's version in git's index (HEAD's, unless staged), its MAC checked, then from
the file for those sealed since: once values changed or went away the file's MAC no longer holds,
but each value stays authenticated with its key path. Values can so move to other keys.

While the metadata matches the file's creation rule, sops re-encrypts through `sops edit`, with
the same data key: unchanged values keep their ciphertexts, and a diff shows only what changed.
On a first seal, or a new rule or recipients, everything is encrypted with a new data key.

    sops-seal.py FILE...    seal the secrets written in clear under their keys (SOPS_CONFIG: the rules)
"""

import base64
import json
import lzma
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from ruamel.yaml import YAML
from ruamel.yaml.nodes import MappingNode, Node, SequenceNode

CONFIG = os.environ.get("SOPS_CONFIG") or sys.exit("SOPS_CONFIG is not set (mise sets it)")
yaml = YAML(typ="safe", pure=True)  # YAML 1.2, as sops reads it


class FileRef(str):
    """`!file PATH`: a secret to read from a file (from the YAML file's folder, `~` allowed)."""


yaml.constructor.add_constructor("!file", lambda _, node: FileRef(node.value))


class Sealed:
    """A sops YAML text: its secret values, by path, with their nodes (positions)."""

    def __init__(self, text: str, regex: str | None = None):
        if len(list(yaml.load_all(text))) != 1:
            raise SystemExit("one YAML document only")
        self.text, self.root, self.data = text, yaml.compose(text), yaml.load(text)
        self.meta = self.data.pop("sops", None)
        meta_key = next((k for k, _ in self.root.value if k.value == "sops"), None)
        start = meta_key.start_mark.index if meta_key else len(text)
        self.body = text[: text.rfind("\n", 0, start) + 1] if meta_key else text
        regex = regex or (self.meta or {}).get("encrypted_regex")
        self.regex = re.compile(regex) if regex else None
        self.secrets: dict[tuple, Node] = {}
        self.flow: set[tuple] = set()
        self._walk(self.root, (), False, False)
        nodes = [id(n) for n in self.secrets.values()]
        if len(nodes) != len(set(nodes)):
            raise SystemExit("a secret is under a YAML alias: write it out")
        if stray := [p for p in refs(self.data) if p not in self.secrets]:
            raise SystemExit(f"{fmt(stray[0])}: !file, but its key isn't sealed")

    def _walk(self, node, path, secret, flow):
        if isinstance(node, MappingNode):
            for key, value in node.value:
                if path or key.value != "sops":  # sops's rule: a matching key seals all below it
                    sub = secret or bool(self.regex and self.regex.search(key.value))
                    self._walk(value, (*path, key.value), sub, node.flow_style)
        elif isinstance(node, SequenceNode):
            for index, value in enumerate(node.value):
                self._walk(value, (*path, index), secret, node.flow_style)
        elif secret:
            if node.tag == "tag:yaml.org,2002:timestamp":
                raise SystemExit(f"{fmt(path)}: a timestamp, which JSON has no type for: quote it")
            self.secrets[path] = node
            if flow:
                self.flow.add(path)

    def clear(self) -> list[tuple]:
        return [p for p in self.secrets if not is_sealed(get(self.data, p))]

    def sealed(self) -> list[tuple]:
        return [p for p in self.secrets if is_sealed(get(self.data, p))]

    def without_clear(self, keep: list[tuple] | None = None) -> dict:
        """The data and metadata, null for the clear secrets sops refuses (and sealed ones not kept)."""
        data = json.loads(json.dumps(self.data))
        for path in self.clear() + [p for p in self.sealed() if keep is not None and p not in keep]:
            get(data, path[:-1])[path[-1]] = None
        return {**data, "sops": self.meta}


def is_sealed(value) -> bool:
    """A sops ciphertext: what tells a value sealed before from one to seal."""
    return isinstance(value, str) and value.startswith("ENC[")


def refs(tree, path: tuple = ()) -> list[tuple]:
    """The paths of the `!file` values."""
    if isinstance(tree, FileRef):
        return [path]
    items = tree.items() if isinstance(tree, dict) else enumerate(tree) if isinstance(tree, list) else []
    return [p for key, value in items for p in refs(value, (*path, key))]


def read(ref: FileRef, key, folder: Path) -> str:
    """A `!file`'s value: `xz -c FILE | base64` under a key ending in xz (`inline_xz`, `fw.uf2.xz`),
    else its text."""
    path = folder / Path(ref).expanduser()
    if not path.is_file():
        raise SystemExit(f"!file {ref}: no such file ({path})")
    data = path.read_bytes()
    if str(key).endswith("xz"):
        return base64.b64encode(lzma.compress(data)).decode()
    try:
        return data.decode()
    except UnicodeDecodeError:
        raise SystemExit(f"{ref}: not text, which only a key ending in xz takes (xz, then base64)") from None


def fmt(path: tuple) -> str:
    return ".".join(str(k) for k in path)


def get(tree, path: tuple):
    for key in path:
        tree = tree[key]
    return tree


def sops(*args: str, data: str = "", env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["sops", "--config", CONFIG, *args],
        input=data,
        text=True,
        capture_output=True,
        env={**os.environ, **(env or {})},
        check=False,
    )


def decrypt(sealed: Sealed, keep: list[tuple] | None = None) -> dict:
    """ciphertext: plaintext, for the sealed values (all, or `keep` without the file's MAC)."""
    args = ["--ignore-mac"] if keep is not None else []
    result = sops(
        "decrypt", *args, "--input-type", "json", "--output-type", "json", data=json.dumps(sealed.without_clear(keep))
    )
    if result.returncode:
        raise SystemExit(f"sops decrypt: {result.stderr.strip()}")
    plain = json.loads(result.stdout)
    return {get(sealed.data, p): get(plain, p) for p in (keep if keep is not None else sealed.sealed())}


def rule(file: Path) -> dict:
    """The first creation rule whose path_regex matches the file, as sops picks it: on its path, less
    the config's folder."""
    relative = str(file).removeprefix(f"{Path(CONFIG).resolve().parent}/")
    for creation in yaml.load(Path(CONFIG).read_text())["creation_rules"]:
        if re.search(creation.get("path_regex", ""), relative):
            if not creation.get("encrypted_regex") or not creation.get("mac_only_encrypted"):
                raise SystemExit(f"{relative}: its sops rule needs encrypted_regex and mac_only_encrypted")
            return creation
    raise SystemExit(f"{relative}: no sops creation rule matches it")


def staged(file: Path) -> str | None:
    """The file's version in git's index."""
    result = subprocess.run(
        ["git", "-C", str(file.parent), "show", f":./{file.name}"], capture_output=True, text=True, check=False
    )
    return result.stdout if result.returncode == 0 else None


def seal(file: Path) -> None:
    creation = rule(file)
    current = Sealed(file.read_text(), creation["encrypted_regex"])

    # Plaintexts of the values already sealed: from the staged version, its MAC checked, then from
    # the file for those sealed since (without its MAC, which no longer holds). None of the staged
    # ciphertexts left (all written in clear and sealed again, say for a new key): nothing to decrypt.
    plain, base, old = {}, None, staged(file)
    if current.sealed() and old and (previous := Sealed(old)).meta:
        values = {get(previous.data, p) for p in previous.sealed()}
        if any(get(current.data, p) in values for p in current.sealed()):  # not all sealed again since
            plain, base = decrypt(previous), previous
    if since := [p for p in current.sealed() if get(current.data, p) not in plain]:
        if not current.meta:
            raise SystemExit(f"{file}: sealed values but no sops metadata")
        plain |= decrypt(current, since)
        base = base or current
    target = json.loads(json.dumps(current.data))
    for path in current.sealed():
        get(target, path[:-1])[path[-1]] = plain[get(current.data, path)]
    for path in refs(current.data):
        get(target, path[:-1])[path[-1]] = read(get(current.data, path), path[-1], file.parent)

    age = creation.get("age", [])
    same = (
        base is not None
        and base.meta.get("encrypted_regex") == creation["encrypted_regex"]
        and sorted(age.split(",") if isinstance(age, str) else age) == sorted(a["recipient"] for a in base.meta["age"])
    )
    with tempfile.TemporaryDirectory() as tmp:
        if same:  # sops edit keeps the data key: unchanged values keep their ciphertexts
            work, editor = Path(tmp, "base.yaml"), Path(tmp, "editor")  # JSON is YAML
            work.write_text(json.dumps(base.without_clear()))
            Path(tmp, "target.json").write_text(json.dumps(target))
            editor.write_text(f'#!/bin/sh\nexec cp "{tmp}/target.json" "$1"\n')
            editor.chmod(0o700)
            unchanged = base.without_clear()
            for path in base.sealed():
                get(unchanged, path[:-1])[path[-1]] = plain[get(base.data, path)]
            del unchanged["sops"]
            if target == unchanged:  # sops would still write a new MAC and date
                out = base.text
            else:
                args = ["--ignore-mac"] if base is current else []
                result = sops("edit", *args, str(work), env={"EDITOR": str(editor), "SOPS_EDITOR": str(editor)})
                if result.returncode not in (0, 200):  # 200: sops saw no change
                    raise SystemExit(f"sops edit: {result.stderr.strip()}")
                out = work.read_text() if result.returncode == 0 else base.text
        else:  # first seal, or a new rule or recipients: a new data key
            args = ["--input-type", "json", "--output-type", "yaml", "--filename-override", str(file)]
            result = sops("encrypt", *args, data=json.dumps(target))
            if result.returncode:
                raise SystemExit(f"sops encrypt: {result.stderr.strip()}")
            out = result.stdout
    # sops's YAML output: its ciphertexts by path, and its metadata as sops lays it out.
    written = Sealed(out)
    body = current.body
    for path, node in sorted(current.secrets.items(), key=lambda item: -item[1].start_mark.index):
        start = node.start_mark.index
        end = start + len(body[start : node.end_mark.index].rstrip())
        value = get(written.data, path)
        body = body[:start] + (json.dumps(value) if path in current.flow else value) + body[end:]
    text = body.rstrip("\n") + "\n" + out[len(written.body) :]
    if text == current.text:
        print(f"{file}: nothing to seal")
        return
    file.write_text(text)
    changed = sum(get(written.data, p) != get(current.data, p) for p in current.secrets)
    print(f"{file}: {len(current.clear())} value(s) sealed, {changed} ciphertext(s) changed")


def main() -> None:
    if not sys.argv[1:]:
        raise SystemExit(__doc__)
    for arg in sys.argv[1:]:
        seal(Path(arg).resolve())


if __name__ == "__main__":
    main()
