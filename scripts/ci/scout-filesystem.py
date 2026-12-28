#!/usr/bin/env python3
"""Inspect validated OCI layers as data; never extract or execute image files."""

import hashlib
import json
import os
from pathlib import Path
import posixpath
import sys
import tarfile

MAX_MEMBERS = 300_000
MAX_FILE = 700_000_000
MAX_DB = 12_000_000
MAX_LINKS = 40
CHUNK = 1024 * 1024
WATCHED = {"lib/apk/db/installed", "etc/alpine-release"}
PACKAGES = ("musl", "busybox", "busybox-extras", "busybox-extras-openrc", "openrc", "sqlite", "sqlite-libs")
BINARIES = {"musl": "lib/ld-musl-x86_64.so.1", "busybox": "bin/busybox"}


def fail(message):
    raise ValueError(message)


def safe_path(value):
    if (not value or value.startswith("/") or "\x00" in value
            or any(part in ("", ".", "..") for part in value.rstrip("/").split("/"))):
        fail("unsafe OCI filesystem path")
    return value.rstrip("/")


def link_target(path, target, hard=False):
    if not target or "\x00" in target:
        fail("invalid OCI link")
    base = "" if hard or target.startswith("/") else posixpath.dirname(path)
    parts = []
    for part in (base + "/" + target.lstrip("/")).split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not parts:
                fail("OCI link escapes image root")
            parts.pop()
        else:
            parts.append(part)
    return "/".join(parts) if hard else target


def file_entry(stream, member, path):
    if member.size > MAX_FILE:
        fail("OCI file too large for static inspection")
    digest = hashlib.sha256()
    marker = False
    previous = b""
    saved = bytearray() if path in WATCHED else None
    remaining = member.size
    while remaining:
        block = stream.read(min(CHUNK, remaining))
        if not block:
            fail("truncated OCI file")
        remaining -= len(block)
        digest.update(block)
        if b".recover" in previous + block:
            marker = True
        previous = block[-7:]
        if saved is not None:
            if len(saved) + len(block) > MAX_DB:
                fail("APK database or release marker too large")
            saved.extend(block)
    return {
        "kind": "file", "sha256": digest.hexdigest(), "size": member.size,
        "mode": member.mode, "uid": member.uid, "gid": member.gid,
        "recoverMarker": marker,
        "content": bytes(saved) if saved is not None else None,
    }


def validate_hierarchy(filesystem):
    for path in filesystem:
        parts = path.split("/")
        for depth in range(1, len(parts)):
            parent = filesystem.get("/".join(parts[:depth]))
            if parent is not None and parent["kind"] != "dir":
                fail("OCI path has non-directory ancestor")


def resolve_path(filesystem, path, missing_ok=False):
    """Resolve symlinks at every component, inside the image only."""
    remaining = safe_path(path).split("/")
    current = []
    hops = 0
    while remaining:
        part = remaining.pop(0)
        if part in ("", "."):
            continue
        if part == "..":
            if not current:
                fail("OCI link escapes image root")
            current.pop()
            continue
        current.append(part)
        candidate = "/".join(current)
        entry = filesystem.get(candidate)
        if entry is not None and entry["kind"] == "sym":
            hops += 1
            if hops > MAX_LINKS:
                fail("OCI link cycle or resolution limit exceeded")
            target = entry["target"]
            remaining = target.split("/") + remaining
            current = [] if target.startswith("/") else current[:-1]
        elif entry is None and not any(name.startswith(candidate + "/") for name in filesystem):
            if missing_ok and hops == 0:
                return None, None
            fail("OCI link target is missing")
        elif entry is not None and entry["kind"] != "dir" and remaining:
            fail("OCI link path crosses non-directory")
    result = "/".join(current)
    return result, filesystem.get(result, {"kind": "dir", "implicit": True})


def read_layer(blob, compressed, filesystem):
    additions = {}
    whiteouts = []
    whiteout_paths = set()
    count = 0
    mode = "r:gz" if compressed else "r:"
    with tarfile.open(blob, mode=mode) as archive:
        for member in archive:
            count += 1
            if count > MAX_MEMBERS:
                fail("too many OCI layer members")
            path = safe_path(member.name)
            if any(key.startswith("GNU.sparse") for key in member.pax_headers):
                fail("OCI sparse file is unsupported")
            parent, base = posixpath.split(path)
            if base == ".wh..wh..opq":
                if not parent:
                    fail("opaque root is unsupported")
                if not member.isfile() or member.size != 0 or member.linkname:
                    fail("OCI opaque whiteout must be an empty regular file")
                if path in whiteout_paths:
                    fail("duplicate OCI whiteout")
                whiteout_paths.add(path)
                whiteouts.append(("opaque", parent))
                continue
            if base.startswith(".wh."):
                if base[4:] in ("", ".", ".."):
                    fail("empty OCI whiteout target")
                if not member.isfile() or member.size != 0 or member.linkname:
                    fail("OCI whiteout must be an empty regular file")
                if path in whiteout_paths:
                    fail("duplicate OCI whiteout")
                whiteout_paths.add(path)
                whiteouts.append(("remove", posixpath.join(parent, base[4:])))
                continue
            if path in additions:
                fail("duplicate path within OCI layer")
            if member.isfile():
                entry = file_entry(archive.extractfile(member), member, path)
            elif member.isdir():
                entry = {"kind": "dir", "mode": member.mode,
                         "uid": member.uid, "gid": member.gid}
            elif member.issym() or member.islnk():
                if member.islnk() and member.size != 0:
                    fail("OCI hard link has content")
                entry = {"kind": "hard" if member.islnk() else "sym",
                         "target": link_target(path, member.linkname, member.islnk()),
                         "mode": member.mode, "uid": member.uid, "gid": member.gid}
            else:
                fail("OCI special file is forbidden")
            additions[path] = entry
    # Evaluate removals against lower paths once. Whiteouts never hide same-layer additions.
    removed = {target for kind, target in whiteouts if kind == "remove"}
    opaque = {target for kind, target in whiteouts if kind == "opaque"}
    replaced = {path for path, entry in additions.items() if entry["kind"] != "dir"}

    def hidden(path):
        parts = path.split("/")
        for depth in range(1, len(parts) + 1):
            prefix = "/".join(parts[:depth])
            if prefix in removed:
                return True
            if depth < len(parts) and (prefix in opaque or prefix in replaced):
                return True
        return False

    result = {path: entry for path, entry in filesystem.items() if not hidden(path)}
    result.update(additions)
    validate_hierarchy(result)
    for kind, target in whiteouts:
        parent = target if kind == "opaque" else posixpath.dirname(target)
        if parent:
            try:
                effective, entry = resolve_path(result, parent)
            except ValueError as error:
                if str(error) != "OCI link target is missing" or not any(
                        name.startswith(parent + "/") for name in filesystem):
                    raise
            else:
                if effective != parent or entry["kind"] != "dir":
                    fail("OCI whiteout parent is not a directory")

    def resolve_hard(path, seen):
        if path in seen or len(seen) > MAX_LINKS:
            fail("OCI hard link cycle or resolution limit exceeded")
        entry = result.get(path)
        if entry is None:
            fail("OCI hard link target is missing")
        if entry["kind"] == "hard":
            source = resolve_hard(entry["target"], seen | {path})
            if any(entry[key] != source[key] for key in ("mode", "uid", "gid")):
                fail("OCI hard link metadata differs from target")
            result[path] = source.copy()
            return result[path]
        if entry["kind"] != "file":
            fail("OCI hard link target is not a regular file")
        return entry

    for path, entry in list(result.items()):
        if entry["kind"] == "hard":
            resolve_hard(path, set())
    filesystem.clear()
    filesystem.update(result)
    return count


def apk_database(data):
    if data is None:
        fail("Alpine APK database missing")
    packages = {}
    owners = {}
    for stanza in data.decode("utf-8", "strict").split("\n\n"):
        if not stanza.strip():
            continue
        fields = {}
        directory = None
        paths = []
        for line in stanza.splitlines():
            if len(line) < 2 or line[1] != ":":
                fail("invalid APK database record")
            key, value = line[0], line[2:]
            if key == "F":
                directory = safe_path(value)
            elif key == "R":
                if directory is None:
                    fail("APK file without directory")
                paths.append(safe_path(directory + "/" + value))
            elif key in ("P", "V", "A", "o", "D", "p"):
                if key in fields:
                    fail("duplicate APK package field")
                fields[key] = value
        name = fields.get("P")
        if not name or name in packages or not fields.get("V") or not fields.get("A"):
            fail("invalid or duplicate APK package")
        packages[name] = fields
        for path in paths:
            if path in owners:
                fail("duplicate APK file owner")
            owners[path] = name
    return packages, owners


def inspect(root, identity):
    digest = identity["manifestDigest"]
    config_digest = identity["configDigest"]
    manifest = json.loads((root / "blobs/sha256" / digest[7:]).read_text())
    if manifest["config"]["digest"] != config_digest:
        fail("config digest changed after OCI validation")
    config = json.loads((root / "blobs/sha256" / config_digest[7:]).read_text())
    if (config.get("architecture"), config.get("os")) != ("amd64", "linux"):
        fail("OCI platform mismatch")
    filesystem = {}
    count = 0
    for layer in manifest["layers"]:
        media = layer["mediaType"]
        if media not in ("application/vnd.oci.image.layer.v1.tar+gzip",
                         "application/vnd.oci.image.layer.v1.tar"):
            fail("unsupported OCI layer")
        count += read_layer(root / "blobs/sha256" / layer["digest"][7:],
                            media.endswith("+gzip"), filesystem)
        if count > MAX_MEMBERS:
            fail("too many OCI filesystem members")
    filesystem_hash = hashlib.sha256(json.dumps({
        path: {key: value for key, value in entry.items() if key != "content"}
        for path, entry in sorted(filesystem.items())
    }, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if identity["service"] == "migrations":
        return {"filesystemInspected": True, "filesystemMemberCount": len(filesystem),
                "filesystemSha256": filesystem_hash}
    _, release = resolve_path(filesystem, "etc/alpine-release")
    if release is None or release["kind"] != "file" or release["content"] is None:
        fail("Alpine release marker missing")
    version = release["content"].decode("ascii", "strict").strip()
    if not version.startswith("3.24."):
        fail("unexpected Alpine release")
    _, record = resolve_path(filesystem, "lib/apk/db/installed")
    if record is None or record["kind"] != "file":
        fail("APK database absent from final filesystem")
    packages, owners = apk_database(record["content"])
    watched = {}
    for name, path in BINARIES.items():
        effective, item = resolve_path(filesystem, path)
        if item["kind"] != "file" or owners.get(path) != name:
            fail("critical Alpine binary missing or not owned by expected APK")
        watched[name] = {"path": path, "effectivePath": effective,
                         "sha256": item["sha256"], "owner": name}
    candidates = []
    dangling = 0
    for path, item in filesystem.items():
        name = posixpath.basename(path)
        if item["kind"] == "sym":
            try:
                resolve_path(filesystem, path)
            except ValueError as error:
                if str(error) != "OCI link target is missing":
                    raise
                dangling += 1
        if item["kind"] == "file" and (name in ("sqlite3", "sqlite")
                                       or (item["mode"] & 0o111 and item["recoverMarker"])
                                       or (owners.get(path) == "sqlite" and item["mode"] & 0o111)):
            candidates.append(path)
        elif item["kind"] == "sym" and (name in ("sqlite3", "sqlite")
                                         or owners.get(path) == "sqlite"):
            candidates.append(path)
    if len(candidates) > 20:
        fail("too many SQLite CLI candidates")
    sqlite = packages.get("sqlite-libs", {})
    provides = {token.split("=")[0] for token in sqlite.get("p", "").split()}
    providers = {"sqlite", "sqlite-libs", *provides}
    reverse = sorted(name for name, fields in packages.items()
                     if name != "sqlite-libs" and providers.intersection(
                         token.split("=")[0] for token in fields.get("D", "").split()))
    return {
        "filesystemInspected": True,
        "sqliteInspectionComplete": True,
        "filesystemMemberCount": len(filesystem),
        "filesystemSha256": filesystem_hash,
        "danglingLinkCount": dangling,
        "alpineRelease": version, "architecture": "x86_64",
        "apkDatabaseSha256": record["sha256"],
        "apkPackages": {name: ({key: packages[name].get(key) for key in ("P", "V", "A", "o")}
                              if name in packages else None) for name in PACKAGES},
        "binaryEvidence": watched,
        "busyboxHttpdInitPresent": "etc/init.d/httpd" in filesystem,
        "sqliteCliCandidates": sorted(candidates),
        "sqliteReverseDependencies": reverse,
    }


if __name__ == "__main__":
    root = Path(sys.argv[1])
    identity_path = Path(sys.argv[2])
    identity = json.loads(identity_path.read_text())
    identity.update(inspect(root, identity))
    identity_path.write_text(json.dumps(identity, sort_keys=True) + "\n")
