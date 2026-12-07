"""Synthetic tests for the protected OCI inspector and signed APK comparison."""

import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


filesystem = module("scout_filesystem", "scout-filesystem.py")
apk = module("scout_apk", "scout-apk.py")
report = module("scout_report", "scout-report.py")


def layer(entries):
    memory = io.BytesIO()
    with tarfile.open(fileobj=memory, mode="w:gz") as output:
        for path, kind, value in entries:
            item = tarfile.TarInfo(path)
            if kind == "file":
                item.size = len(value)
                item.mode = 0o755 if path.startswith("bin/") else 0o644
                output.addfile(item, io.BytesIO(value))
            elif kind == "sym":
                item.type = tarfile.SYMTYPE
                item.linkname = value
                output.addfile(item)
            elif kind == "hard":
                item.type = tarfile.LNKTYPE
                item.linkname = value
                output.addfile(item)
            elif kind == "dir":
                item.type = tarfile.DIRTYPE
                output.addfile(item)
            else:
                raise AssertionError(kind)
    return memory.getvalue()


DB = (b"P:musl\nV:1.2.6-r3\nA:x86_64\no:musl\nF:lib\nR:ld-musl-x86_64.so.1\n\n"
      b"P:busybox\nV:1.37.0-r32\nA:x86_64\no:busybox\nF:bin\nR:busybox\n\n"
      b"P:sqlite-libs\nV:3.53.4-r0\nA:x86_64\no:sqlite\np:so:libsqlite3.so.0=0\n"
      b"F:usr/lib\nR:libsqlite3.so.0\n\n"
      b"P:consumer\nV:1-r0\nA:x86_64\nD:so:libsqlite3.so.0\n\n")


class FilesystemTest(unittest.TestCase):
    def test_reject_traversal_and_special_links(self):
        for path in ("/absolute", "../escape", "a//b", "a/./b", "a/../b", ""):
            with self.subTest(path=path), self.assertRaises(ValueError):
                filesystem.safe_path(path)
        with self.assertRaises(ValueError):
            filesystem.link_target("bin/alias", "../../../escape")
        self.assertEqual(filesystem.link_target("bin/alias", "../lib/tool"), "lib/tool")

    def test_ordered_layers_whiteouts_links_and_alt_cli(self):
        first = layer([
            ("etc/alpine-release", "file", b"3.24.3\n"),
            ("lib/apk/db/installed", "file", DB),
            ("lib/ld-musl-x86_64.so.1", "file", b"MUSL"),
            ("bin/busybox", "file", b"BUSYBOX"),
            ("bin/renamed-cli", "file", b"SQLite .recover command"),
            ("usr/bin/sqlite3", "sym", "../../bin/renamed-cli"),
            ("var/cache/old", "file", b"old"),
        ])
        second = layer([
            ("var/cache/.wh..wh..opq", "file", b""),
            ("bin/.wh.renamed-cli", "file", b""),
            ("usr/bin/.wh.sqlite3", "file", b""),
            ("bin/busybox-copy", "hard", "bin/busybox"),
        ])
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp)
            fs = {}
            (p / "one").write_bytes(first)
            (p / "two").write_bytes(second)
            filesystem.read_layer(p / "one", True, fs)
            self.assertTrue(fs["bin/renamed-cli"]["recoverMarker"])
            self.assertEqual(fs["usr/bin/sqlite3"]["target"], "bin/renamed-cli")
            filesystem.read_layer(p / "two", True, fs)
            self.assertNotIn("bin/renamed-cli", fs)
            self.assertNotIn("usr/bin/sqlite3", fs)
            self.assertNotIn("var/cache/old", fs)
            self.assertEqual(fs["bin/busybox-copy"]["sha256"], hashlib.sha256(b"BUSYBOX").hexdigest())

    def test_detect_cli_and_parse_apk_ownership(self):
        packages, owners = filesystem.apk_database(DB)
        self.assertEqual(packages["sqlite-libs"]["o"], "sqlite")
        self.assertNotIn("sqlite", packages)
        self.assertEqual(owners["bin/busybox"], "busybox")
        with self.assertRaises(ValueError):
            filesystem.apk_database(DB + DB)

    def test_reject_malformed_layer(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp) / "bad.tar.gz"
            p.write_bytes(layer([("../escape", "file", b"x")]))
            with self.assertRaises(ValueError):
                filesystem.read_layer(p, True, {})
            p.write_bytes(layer([("bin/escape", "sym", "../../host")]))
            with self.assertRaises(ValueError):
                filesystem.read_layer(p, True, {})


class ApkProofTest(unittest.TestCase):
    def test_signature_and_binary_match_are_required(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp)
            identity_path = p / "identity.json"
            identity = {
                "service": "backend", "filesystemInspected": True,
                "apkPackages": {
                    "musl": {"P": "musl", "V": "1.2.6-r3", "A": "x86_64", "o": "musl"},
                    "busybox": {"P": "busybox", "V": "1.37.0-r32", "A": "x86_64", "o": "busybox"},
                },
                "binaryEvidence": {
                    name: {"sha256": hashlib.sha256(name.encode()).hexdigest()}
                    for name in ("musl", "busybox")
                },
            }
            identity_path.write_text(json.dumps(identity))

            def fake_download(name, version, directory):
                target = directory / f"{name}-{version}.apk"
                target.write_bytes(name.encode())
                return target

            def fake_verify(directory):
                for name, (_, relative) in apk.PACKAGES.items():
                    target = directory / "extracted" / name / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(name.encode())

            with patch.object(apk, "download", side_effect=fake_download), \
                 patch.object(apk, "verify_keys"), patch.object(apk, "verify", side_effect=fake_verify):
                apk.attest(p / "proof", [identity_path])
            attested = json.loads(identity_path.read_text())
            self.assertTrue(attested["packageProof"]["packages"]["musl"]["signatureVerified"])
            identity["binaryEvidence"]["musl"]["sha256"] = "0" * 64
            identity_path.write_text(json.dumps(identity))
            with patch.object(apk, "download", side_effect=fake_download), \
                 patch.object(apk, "verify_keys"), patch.object(apk, "verify", side_effect=fake_verify):
                with self.assertRaises(ValueError):
                    apk.attest(p / "different", [identity_path])
            with patch.object(apk, "download", side_effect=fake_download), \
                 patch.object(apk, "verify_keys", side_effect=ValueError("signature mismatch")):
                with self.assertRaises(ValueError):
                    apk.attest(p / "bad-signature", [identity_path])


class DispositionTest(unittest.TestCase):
    def test_alpine_sbom_requires_matching_signed_package_identity(self):
        identity = {"apkPackages": {
            "musl": {"V": "1.2.6-r3", "o": "musl"},
            "busybox": {"V": "1.37.0-r32", "o": "busybox"},
        }}
        packages = [{"type": "apk", "name": name, "version": record["V"],
                     "purl": f"pkg:apk/alpine/{name}@{record['V']}?arch=x86_64&os_name=alpine&os_version=3.24"}
                    for name, record in identity["apkPackages"].items()]
        report.check_alpine_sbom("backend", identity, packages)
        packages[0]["purl"] = packages[0]["purl"].replace("arch=x86_64", "arch=aarch64")
        with self.assertRaises(SystemExit):
            report.check_alpine_sbom("backend", identity, packages)

    def test_sqlite_not_affected_rejected_when_cli_or_package_present(self):
        finding = {
            "service": "backend", "cve": "CVE-2026-119586", "purl": "pkg:apk/alpine/sqlite@1",
            "packageName": "sqlite", "installedVersion": "1", "manifestDigest": "sha256:" + "1" * 64,
            "configDigest": "sha256:" + "2" * 64, "sqliteCliPaths": [],
            "sqliteCliCandidates": ["bin/renamed-cli"], "sqlitePackageInstalled": False,
        }
        context = {"sourceSha": "a", "approvedWorkflowBlob": "b", "runId": 1,
                   "runAttempt": 1, "artifactId": 2}
        decision = {**context, "reviewer": "uaikauaa", "decisions": [{
            **{key: finding[key] for key in ("service", "cve", "purl", "packageName",
                                            "installedVersion", "manifestDigest", "configDigest")},
            "status": "NOT_AFFECTED", "reason": "Static inspection excludes CLI use.",
            "supplierAdvisory": "https://www.sqlite.org/cves.html",
            "evidenceSha256": "3" * 64,
        }]}
        event = {"inputs": {"dispositions": json.dumps(decision)}}
        env = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_ACTOR": "uaikauaa",
               "GITHUB_REF": "refs/heads/main"}
        with patch.dict(report.os.environ, env):
            with self.assertRaises(SystemExit):
                report.review({("backend", finding["cve"], finding["purl"]): finding},
                              context, {}, event)
            finding["sqliteCliCandidates"] = []
            finding["sqlitePackageInstalled"] = True
            with self.assertRaises(SystemExit):
                report.review({("backend", finding["cve"], finding["purl"]): finding},
                              context, {}, event)


if __name__ == "__main__":
    unittest.main()
