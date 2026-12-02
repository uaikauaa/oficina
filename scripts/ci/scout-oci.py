#!/usr/bin/env python3
"""Validate and materialize a bounded OCI tar without trusting archive paths."""

import hashlib
import gzip
import json
from pathlib import Path
import re
import sys
import tarfile

SHA = re.compile(r"^[a-f0-9]{64}$")
MAX_TAR = 300_000_000
MAX_BLOB = 220_000_000
MAX_TOTAL = 600_000_000
MAX_ENTRIES = 80
MAX_LAYER_EXPANDED = 700_000_000
MAX_IMAGE_EXPANDED = 1_500_000_000


def safe_image_path(name):
    return bool(name) and not name.startswith("/") and all(part not in ("", ".", "..") for part in name.rstrip("/").split("/"))


def safe_link(name, link):
    if not link:
        return False
    parts = [] if link.startswith("/") else name.split("/")[:-1]
    for part in link.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not parts:
                return False
            parts.pop()
        else:
            parts.append(part)
    return True


def verify_layer(blob, media_type, expected_diff_id, remaining_budget, filesystem_paths):
    if not digest_ok(expected_diff_id):
        fail("OCI diff ID invalid")
    opener = gzip.open if media_type.endswith("+gzip") else open
    expanded = 0
    h = hashlib.sha256()
    with opener(blob, "rb") as stream:
        while chunk := stream.read(1024 * 1024):
            expanded += len(chunk)
            if expanded > MAX_LAYER_EXPANDED or expanded > remaining_budget:
                fail("OCI layer extraction limit exceeded")
            h.update(chunk)
    if h.hexdigest() != expected_diff_id[7:]:
        fail("OCI uncompressed diff ID mismatch")
    with tarfile.open(blob, mode="r:gz" if media_type.endswith("+gzip") else "r:") as layer_tar:
        count = 0
        additions = set()
        whiteouts = []
        for member in layer_tar:
            count += 1
            if count > 150_000 or not safe_image_path(member.name):
                fail("OCI layer path invalid or excessive")
            if member.size > MAX_LAYER_EXPANDED or member.isdev() or member.isfifo():
                fail("OCI layer special entry or size invalid")
            if (member.issym() or member.islnk()) and not safe_link(member.name, member.linkname):
                fail("OCI layer link escapes image root")
            base = member.name.rsplit("/", 1)[-1]
            parent = member.name.rsplit("/", 1)[0] + "/" if "/" in member.name else ""
            if base == ".wh..wh..opq":
                whiteouts.append((parent, True))
            elif base.startswith(".wh."):
                whiteouts.append((parent + base[4:], False))
            else:
                additions.add(member.name.rstrip("/"))
        for target, opaque in whiteouts:
            filesystem_paths.difference_update({path for path in filesystem_paths if path.startswith(target) and (opaque or path == target or path.startswith(target + "/"))})
        filesystem_paths.update(additions)
    return expanded


def fail(message):
    raise SystemExit(message)


def digest_ok(value):
    return isinstance(value, str) and value.startswith("sha256:") and SHA.fullmatch(value[7:]) is not None


def materialize(archive, target, source_sha, expected_digest, expected_tar_sha):
    if archive.stat().st_size > MAX_TAR or archive.stat().st_size == 0:
        fail("OCI archive size invalid")
    with archive.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != expected_tar_sha:
            fail("OCI archive SHA-256 mismatch")
    target.mkdir(mode=0o700, parents=True, exist_ok=False)
    entries = {}
    total = 0
    with tarfile.open(archive, mode="r:") as tf:
        for member in tf:
            name = member.name
            if name in entries or len(entries) >= MAX_ENTRIES:
                fail("duplicate or excessive OCI entry")
            if name in ("blobs", "blobs/sha256") and member.isdir():
                entries[name] = None
                continue
            if name not in ("index.json", "oci-layout") and not (name.startswith("blobs/sha256/") and SHA.fullmatch(name[13:])):
                fail("OCI path not allowed")
            if not member.isfile() or member.size < 1 or member.size > MAX_BLOB:
                fail("OCI symlink, special entry or invalid size")
            total += member.size
            if total > MAX_TOTAL:
                fail("OCI expanded size exceeded")
            dest = target / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256()
            remaining = member.size
            with tf.extractfile(member) as source, dest.open("xb") as output:
                while remaining:
                    chunk = source.read(min(1024 * 1024, remaining))
                    if not chunk:
                        fail("OCI entry truncated")
                    remaining -= len(chunk)
                    digest.update(chunk)
                    output.write(chunk)
            if name.startswith("blobs/sha256/") and digest.hexdigest() != name[13:]:
                fail("OCI blob SHA-256 mismatch")
            entries[name] = member.size
    if "index.json" not in entries or "oci-layout" not in entries:
        fail("OCI index or layout missing")
    layout = json.loads((target / "oci-layout").read_text())
    index = json.loads((target / "index.json").read_text())
    if layout.get("imageLayoutVersion") != "1.0.0" or len(index.get("manifests", [])) != 1:
        fail("OCI layout or manifest count invalid")
    descriptor = index["manifests"][0]
    if descriptor.get("digest") != expected_digest or descriptor.get("platform") != {"architecture": "amd64", "os": "linux"} or descriptor.get("mediaType") != "application/vnd.oci.image.manifest.v1+json" or descriptor.get("urls"):
        fail("OCI digest or platform mismatch")
    if not digest_ok(expected_digest):
        fail("invalid manifest digest")
    manifest = json.loads((target / "blobs/sha256" / expected_digest[7:]).read_text())
    if descriptor.get("size") != entries["blobs/sha256/" + expected_digest[7:]]:
        fail("OCI manifest size mismatch")
    config_digest = manifest.get("config", {}).get("digest")
    layers = manifest.get("layers")
    if not digest_ok(config_digest) or not isinstance(layers, list) or not layers or len(layers) > 50:
        fail("OCI config or layers invalid")
    if manifest["config"].get("mediaType") != "application/vnd.oci.image.config.v1+json" or manifest["config"].get("urls") or manifest["config"].get("size") != entries.get("blobs/sha256/" + config_digest[7:]):
        fail("OCI config reference invalid")
    expected_blobs = {expected_digest[7:], config_digest[7:]}
    for layer in layers:
        digest = layer.get("digest")
        if not digest_ok(digest) or layer.get("mediaType") not in ("application/vnd.oci.image.layer.v1.tar+gzip", "application/vnd.oci.image.layer.v1.tar") or layer.get("urls") or layer.get("size") != entries.get("blobs/sha256/" + digest[7:]):
            fail("OCI layer descriptor invalid")
        expected_blobs.add(digest[7:])
    actual_blobs = {name[13:] for name in entries if name.startswith("blobs/sha256/")}
    if actual_blobs != expected_blobs:
        fail("OCI missing or extra blob")
    config = json.loads((target / "blobs/sha256" / config_digest[7:]).read_text())
    if config.get("architecture") != "amd64" or config.get("os") != "linux" or config.get("config", {}).get("Labels", {}).get("org.opencontainers.image.revision") != source_sha:
        fail("OCI config/revision mismatch")
    if len(config.get("rootfs", {}).get("diff_ids", [])) != len(layers):
        fail("OCI diff ID count mismatch")
    expanded = 0
    filesystem_paths = set()
    for layer, diff_id in zip(layers, config["rootfs"]["diff_ids"]):
        expanded += verify_layer(target / "blobs/sha256" / layer["digest"][7:], layer["mediaType"], diff_id, MAX_IMAGE_EXPANDED - expanded, filesystem_paths)
    sqlite_cli_paths = sorted(path for path in filesystem_paths if path.rsplit("/", 1)[-1] == "sqlite3")
    return {"manifestDigest": expected_digest, "configDigest": config_digest, "layerCount": len(layers), "tarSha256": expected_tar_sha, "sqliteCliPaths": sqlite_cli_paths}


if __name__ == "__main__":
    root = Path(sys.argv[1]); manifest = json.loads((root / "transfer-manifest.json").read_text())
    service = sys.argv[2]
    if service not in ("backend", "frontend", "migrations"):
        fail("invalid service")
    item = manifest["images"][service]
    result = materialize(Path(sys.argv[3]), Path(sys.argv[4]), manifest["sourceSha"], item["manifestDigest"], item["tarSha256"])
    print(json.dumps({"service": service, **result}, sort_keys=True))
