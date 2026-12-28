#!/usr/bin/env python3
"""Bounded, allowlisted evidence from validated OCI data."""
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys
import tarfile

spec = importlib.util.spec_from_file_location("evidence_filesystem", Path(__file__).with_name("scout-filesystem.py"))
fs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fs)
MAX_BYTES = 160_000
MAX_LAYERS = 64
SHA = re.compile(r"sha256:[0-9a-f]{64}\Z")
VERSION = re.compile(r"[0-9][0-9A-Za-z.+:~_-]{0,79}\Z")
FONT_NAMES = (
    "DejaVuMathTeXGyre", "DejaVuSans", "DejaVuSans-Bold", "DejaVuSans-BoldOblique",
    "DejaVuSans-ExtraLight", "DejaVuSans-Oblique", "DejaVuSansCondensed",
    "DejaVuSansCondensed-Bold", "DejaVuSansCondensed-BoldOblique", "DejaVuSansCondensed-Oblique",
    "DejaVuSansMono", "DejaVuSansMono-Bold", "DejaVuSansMono-BoldOblique", "DejaVuSansMono-Oblique",
    "DejaVuSerif", "DejaVuSerif-Bold", "DejaVuSerif-BoldItalic", "DejaVuSerif-Italic",
    "DejaVuSerifCondensed", "DejaVuSerifCondensed-Bold", "DejaVuSerifCondensed-BoldItalic",
    "DejaVuSerifCondensed-Italic",
)
CONSUMERS = ("server/config.js", "compiled/conf/index.js", "server/dev/parse-version-info.js",
             "lib/verify-typescript-setup.js", "lib/typescript/writeConfigurationDefaults.js")
PATHS = {
    "app.jar": "app/app.jar",
    "font.configuration": "opt/oficina/fonts/fontconfig.properties",
    "font.hashes": "opt/oficina/fonts/fonts.sha256",
    "expat": "usr/lib/libexpat.so.1",
    "expat.base": "usr/lib/libexpat.so.1.13.0",
    "expat.updated": "usr/lib/libexpat.so.1.14.0",
    "fontconfig": "usr/lib/libfontconfig.so.1",
    "fontconfig.binary": "usr/lib/libfontconfig.so.1.16.1",
    "coreutils": "bin/coreutils",
    "uniq": "usr/bin/uniq", "unexpand": "usr/bin/unexpand", "chroot": "usr/sbin/chroot",
    "busybox": "bin/busybox",
    "semver.bundle": "app/node_modules/next/dist/compiled/semver/index.js",
}
PATHS.update({"font." + name: "opt/oficina/fonts/" + name + ".ttf" for name in FONT_NAMES})
PATHS.update({"semver.consumer." + str(i): "app/node_modules/next/dist/" + name
              for i, name in enumerate(CONSUMERS)})
VERSIONS = {"next": "app/node_modules/next/package.json",
            "semver": "app/node_modules/semver/package.json",
            "sharp.semver": "app/node_modules/sharp/node_modules/semver/package.json"}
fs.WATCHED.update(VERSIONS.values())


def fail():
    raise ValueError("invalid or excessive sanitized OCI evidence")


def blob(root, descriptor):
    if (not isinstance(descriptor, dict) or not SHA.fullmatch(descriptor.get("digest", ""))
            or type(descriptor.get("size")) is not int or not 0 < descriptor["size"] <= 220_000_000):
        fail()
    file = root / "blobs/sha256" / descriptor["digest"][7:]
    if file.stat().st_size != descriptor["size"]:
        fail()
    with file.open("rb") as stream:
        if "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest() != descriptor["digest"]:
            fail()
    return file


def records(filesystem):
    result = {}
    allowed_targets = set(PATHS.values())
    for label, path in PATHS.items():
        try:
            target, item = fs.resolve_path(filesystem, path, missing_ok=True)
        except ValueError as error:
            if str(error) != "OCI link target is missing":
                raise
            result[label] = {"state": "inconclusive"}
            continue
        if item is None:
            result[label] = {"state": "absent"}
            continue
        if target not in allowed_targets or item["kind"] != "file":
            fail()
        result[label] = {"state": "file", "target": next(k for k, v in PATHS.items() if v == target),
                         "sha256": item["sha256"], "size": item["size"]}
    return result


def whiteout_labels(path, previous):
    """Return only allowed labels, distinguishing direct and ancestor removals."""
    parent, _, name = path.rpartition("/")
    opaque = name == ".wh..wh..opq"
    if not name.startswith(".wh."):
        return [], []
    removed = parent if opaque else "/".join(filter(None, (parent, name[4:])))
    direct, indirect = [], []
    for label, allowed in PATHS.items():
        paths = {allowed}
        if previous[label]["state"] == "file":
            paths.add(PATHS[previous[label]["target"]])
        if not opaque and removed in paths:
            direct.append(label)
        elif any(value.startswith(removed + "/") for value in paths):
            indirect.append(label)
    return direct, indirect


def collect(root, identity):
    digest = identity["manifestDigest"]
    if not SHA.fullmatch(digest) or not SHA.fullmatch(identity["configDigest"]):
        fail()
    manifest_file = root / "blobs/sha256" / digest[7:]
    raw = manifest_file.read_bytes()
    if len(raw) > 100_000 or "sha256:" + hashlib.sha256(raw).hexdigest() != digest:
        fail()
    manifest = json.loads(raw)
    if manifest["config"]["digest"] != identity["configDigest"]:
        fail()
    config = json.loads(blob(root, manifest["config"]).read_bytes())
    layers = manifest["layers"]
    diffs = config["rootfs"]["diff_ids"]
    if (config.get("architecture") != "amd64" or config.get("os") != "linux"
            or not 0 < len(layers) <= MAX_LAYERS or len(diffs) != len(layers)):
        fail()
    filesystem = {}
    history = []
    descriptors = []
    count = 0
    for index, (layer, diff) in enumerate(zip(layers, diffs)):
        if not SHA.fullmatch(diff):
            fail()
        media = layer["mediaType"]
        if media not in ("application/vnd.oci.image.layer.v1.tar+gzip", "application/vnd.oci.image.layer.v1.tar"):
            fail()
        file = blob(root, layer)
        # Inspect tar data only. No image entrypoint or code is executed.
        previous = records(filesystem)
        count += fs.read_layer(file, media.endswith("+gzip"), filesystem)
        if count > fs.MAX_MEMBERS:
            fail()
        with tarfile.open(file, mode="r:gz" if media.endswith("+gzip") else "r:") as archive:
            h = hashlib.sha256()
            # Validate the uncompressed layer identity independently of its descriptor.
            import gzip
            opener = gzip.open if media.endswith("+gzip") else open
            with opener(file, "rb") as stream:
                while block := stream.read(fs.CHUNK):
                    h.update(block)
            if "sha256:" + h.hexdigest() != diff:
                fail()
            whiteouts = []
            ancestor_whiteouts = []
            for member in archive:
                path = fs.safe_path(member.name)
                direct, indirect = whiteout_labels(path, previous)
                whiteouts.extend(direct)
                ancestor_whiteouts.extend(indirect)
        history.append({"layer": index, "files": records(filesystem), "whiteouts": sorted(set(whiteouts)),
                        "ancestorWhiteouts": sorted(set(ancestor_whiteouts))})
        descriptors.append({"digest": layer["digest"], "size": layer["size"], "mediaType": media, "diffId": diff})
    packages = None
    if "lib/apk/db/installed" in filesystem:
        installed, _ = fs.apk_database(filesystem["lib/apk/db/installed"]["content"])
        packages = {}
        for name in ("libexpat", "fontconfig", "coreutils", "busybox", "musl"):
            version = installed.get(name, {}).get("V")
            if version is not None and not VERSION.fullmatch(version):
                fail()
            packages[name] = version
    versions = {}
    for name, path in VERSIONS.items():
        _, item = fs.resolve_path(filesystem, path, missing_ok=True)
        if item is None:
            versions[name] = None
            continue
        if item["kind"] != "file" or item["content"] is None:
            fail()
        version = json.loads(item["content"]).get("version")
        if not isinstance(version, str) or not VERSION.fullmatch(version):
            fail()
        versions[name] = version
    # Reuse the existing filesystem hash representation exactly.
    effective = hashlib.sha256(json.dumps({
        p: {k: v for k, v in entry.items() if k != "content"}
        for p, entry in sorted(filesystem.items())
    }, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if effective != identity["filesystemSha256"]:
        fail()
    output = {"schemaVersion": 1, "manifestDigest": digest, "configDigest": identity["configDigest"],
              "filesystemSha256": effective, "layers": descriptors, "files": records(filesystem),
              "history": history, "packages": packages, "versions": versions}
    validate(output)
    return output


def validate(value):
    schema = json.loads(Path(__file__).with_name("scout-evidence.schema.json").read_text())
    def check(item, rule):
        if "$ref" in rule:
            return check(item, schema["$defs"][rule["$ref"].removeprefix("#/$defs/")])
        kind = rule.get("type")
        if isinstance(kind, list):
            if item is None and "null" in kind:
                return
            rule = dict(rule, type=next(x for x in kind if x != "null"))
            return check(item, rule)
        expected = {"object": dict, "array": list, "string": str, "integer": int}
        if type(item) is not expected[kind]:
            fail()
        if "enum" in rule and item not in rule["enum"]:
            fail()
        if kind == "object":
            if item.get("state") == "file" and set(item) != {"state", "target", "sha256", "size"}:
                fail()
            if item.get("state") in ("absent", "inconclusive") and set(item) != {"state"}:
                fail()
            if set(item) - set(rule["properties"]) or set(rule.get("required", [])) - set(item):
                fail()
            for key, child in item.items():
                check(child, rule["properties"][key])
        elif kind == "array":
            if len(item) > rule["maxItems"]:
                fail()
            for child in item:
                check(child, rule["items"])
        elif kind == "string":
            if len(item) > rule["maxLength"] or ("pattern" in rule and not re.fullmatch(rule["pattern"], item)):
                fail()
        elif kind == "integer" and not rule["minimum"] <= item <= rule["maximum"]:
            fail()
    if len(json.dumps(value, sort_keys=True).encode()) > MAX_BYTES:
        fail()
    check(value, schema)


if __name__ == "__main__":
    root, identity_path = Path(sys.argv[1]), Path(sys.argv[2])
    identity = json.loads(identity_path.read_text())
    identity["directedEvidence"] = collect(root, identity)
    identity_path.write_text(json.dumps(identity, sort_keys=True) + "\n")
