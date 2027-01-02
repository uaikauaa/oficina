"""Synthetic tests for the protected OCI inspector and signed APK comparison."""

import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


filesystem = module("scout_filesystem", "scout-filesystem.py")
apk = module("scout_apk", "scout-apk.py")
report = module("scout_report", "scout-report.py")
intake = module("scout_intake", "scout-intake.py")


class AgeIntakeTest(unittest.TestCase):
    generation = "G20261223"
    fields = {"ageGeneration": generation,
              "ageRecipientSha256": intake.AGE_RECIPIENT_SHA256[generation]}

    def extract(self, approved, metadata, *, changed_source=False, changed_cipher=False):
        context = {"repository": "uaikauaa/oficina", "sourceSha": "a" * 40,
                   "runId": 75, "runAttempt": 2, "ageGeneration": approved}
        payloads = {f"{service}.oci.tar.age": f"synthetic {service}".encode()
                    for service in ("backend", "frontend", "migrations")}
        manifest = {key: context[key] for key in ("repository", "sourceSha", "runId", "runAttempt")}
        manifest["platform"] = "linux/amd64"
        manifest["images"] = {
            name.split(".")[0]: {"manifestDigest": "sha256:" + "b" * 64,
                                 "cipherSha256": hashlib.sha256(payload).hexdigest()}
            for name, payload in payloads.items()
        }
        manifest.update(metadata)
        if changed_source:
            manifest["runAttempt"] = 1
        if changed_cipher:
            payloads["backend.oci.tar.age"] = b"changed"
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "transfer.zip"
            destination = root / "intake"
            destination.mkdir()
            payloads["transfer-manifest.json"] = json.dumps(manifest).encode()
            with zipfile.ZipFile(archive, "w") as output:
                for name, payload in payloads.items():
                    item = zipfile.ZipInfo(name)
                    item.external_attr = 0o100600 << 16
                    output.writestr(item, payload)
            intake.extract_zip(archive, destination, context)
            self.assertEqual({file.name for file in destination.iterdir()}, intake.FILES)

    def test_generation_approval_is_closed_before_api_access(self):
        env = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REPOSITORY": "uaikauaa/oficina",
               "GITHUB_REF": "refs/heads/main", "GITHUB_ACTOR": "uaikauaa",
               "GITHUB_TRIGGERING_ACTOR": "uaikauaa"}
        with patch.dict(os.environ, env, clear=True), patch.object(intake, "request_json") as request:
            for unapproved in ("", "unknown", None, ["G20261223"]):
                with self.subTest(value=unapproved), self.assertRaisesRegex(SystemExit, "unsupported owner-approved"):
                    intake.preflight({"inputs": {"approved_age_generation": unapproved}}, "test", "uaikauaa/oficina")
            request.assert_not_called()

    def test_accepts_historical_and_explicit_versioned_manifests(self):
        self.extract("LEGACY", {})
        self.extract(self.generation, self.fields)

    def test_preflight_records_the_approved_generation_for_the_exact_run(self):
        repo, source, workflow_blob = "uaikauaa/oficina", "a" * 40, "b" * 40
        actor = {"login": "uaikauaa", "id": 41}
        repository = {"full_name": repo, "owner": actor, "id": 42}
        job_names = ("Imagens backend/frontend, Trivy, SBOM e segredos",
                     "Flyway real em PostgreSQL descartavel", "Playwright - fluxos com API mockada")
        replies = [
            repository, {"commit": {"sha": source}},
            {"repository": repository, "head_repository": repository,
             "name": "Validacao Complementar - Flyway Real e E2E", "path": ".github/workflows/validation.yml",
             "workflow_id": 13, "actor": actor, "triggering_actor": actor, "status": "completed",
             "conclusion": "success", "id": 75, "run_attempt": 2, "event": "push", "head_branch": "main",
             "head_sha": source},
            {"id": 13},
            {"total_count": 3, "jobs": [{"name": name, "conclusion": "success", "run_id": 75,
                                        "run_attempt": 2} for name in job_names]},
            {"sha": workflow_blob},
            {"artifacts": [{"name": f"scout-oci-75-2-{source}", "id": 15, "size_in_bytes": 100,
                            "workflow_run": {"id": 75, "repository_id": 42,
                                             "head_repository_id": 42, "head_sha": source}}]},
        ]
        env = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REPOSITORY": repo, "GITHUB_REF": "refs/heads/main",
               "GITHUB_ACTOR": "uaikauaa", "GITHUB_TRIGGERING_ACTOR": "uaikauaa", "GITHUB_ACTOR_ID": "41",
               "GITHUB_RUN_ATTEMPT": "1", "GITHUB_SHA": source}
        inputs = {"source_run_id": "75", "approved_source_attempt": "2", "approved_source_sha": source,
                  "approved_validation_blob": workflow_blob}
        for extra, expected, checksum in (({}, "LEGACY", None),
                                          ({"approved_age_generation": self.generation}, self.generation,
                                           self.fields["ageRecipientSha256"])):
            with self.subTest(expected=expected), patch.dict(os.environ, env, clear=True), \
                    patch.object(intake, "request_json", side_effect=replies):
                context = intake.preflight({"inputs": {**inputs, **extra}}, "fixture-token", repo)
                self.assertEqual((context["ageGeneration"], context["ageRecipientSha256"]), (expected, checksum))
                self.assertEqual((context["sourceSha"], context["runAttempt"], context["artifactId"]), (source, 2, 15))

    def test_rejects_missing_partial_or_mismatched_generation_metadata(self):
        cases = (
            ("LEGACY", self.fields, "legacy transfer"),
            ("LEGACY", {"ageGeneration": None}, "legacy transfer"),
            ("LEGACY", {"ageRecipientSha256": None}, "legacy transfer"),
            (self.generation, {}, "age generation mismatch"),
            (self.generation, {"ageGeneration": self.generation}, "age recipient checksum mismatch"),
            (self.generation, {"ageRecipientSha256": self.fields["ageRecipientSha256"]}, "age generation mismatch"),
            (self.generation, {**self.fields, "ageGeneration": "LEGACY"}, "age generation mismatch"),
            (self.generation, {**self.fields, "ageRecipientSha256": "c" * 64}, "age recipient checksum mismatch"),
        )
        for approved, metadata, error in cases:
            with self.subTest(approved=approved, metadata=metadata), self.assertRaisesRegex(SystemExit, error):
                self.extract(approved, metadata)

    def test_versioned_manifest_still_requires_provenance_and_cipher_checks(self):
        for flags, error in (({"changed_source": True}, "runAttempt mismatch"),
                             ({"changed_cipher": True}, "encrypted OCI checksum mismatch")):
            with self.subTest(flags=flags), self.assertRaisesRegex(SystemExit, error):
                self.extract(self.generation, self.fields, **flags)


def layer(entries):
    memory = io.BytesIO()
    with tarfile.open(fileobj=memory, mode="w:gz") as output:
        for record in entries:
            path, kind, value = record[:3]
            item = tarfile.TarInfo(path)
            item.mode = record[3] if len(record) > 3 else (0o755 if path.startswith("bin/") else 0o644)
            if kind == "file":
                item.size = len(value)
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
      b"P:busybox\nV:1.37.0-r35\nA:x86_64\no:busybox\nF:bin\nR:busybox\n\n"
      b"P:sqlite-libs\nV:3.53.4-r0\nA:x86_64\no:sqlite\np:so:libsqlite3.so.0=0\n"
      b"F:usr/lib\nR:libsqlite3.so.0\n\n"
      b"P:consumer\nV:1-r0\nA:x86_64\nD:so:libsqlite3.so.0\n\n")


class FilesystemTest(unittest.TestCase):
    def test_parent_component_after_intermediate_symlink(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp) / "links.tar.gz"
            p.write_bytes(layer([
                ("a", "dir", None), ("b/inner", "dir", None),
                ("a/tool", "file", b"wrong"), ("b/tool", "file", b"correct"),
                ("a/link", "sym", "../b/inner"),
                ("alias", "sym", "a/link/../tool"),
                ("a/root", "sym", "/"),
                ("escape", "sym", "a/root/../tool"),
            ]))
            fs = {}
            filesystem.read_layer(p, True, fs)
            path, entry = filesystem.resolve_path(fs, "alias")
            self.assertEqual(path, "b/tool")
            self.assertEqual(entry["sha256"], hashlib.sha256(b"correct").hexdigest())
            with self.assertRaises(ValueError):
                filesystem.resolve_path(fs, "escape")

    def test_directory_replaced_by_link_or_file_removes_old_descendants(self):
        original = layer([("opt/tool", "dir", None),
                          ("opt/tool/old", "file", b"stale")])
        for replacement in (("sym", "../new"), ("file", b"new")):
            with self.subTest(replacement=replacement[0]), tempfile.TemporaryDirectory() as temp:
                p = Path(temp)
                (p / "one").write_bytes(original)
                (p / "two").write_bytes(layer([("opt/tool", *replacement)]))
                fs = {}
                filesystem.read_layer(p / "one", True, fs)
                filesystem.read_layer(p / "two", True, fs)
                self.assertNotIn("opt/tool/old", fs)

    def test_nonempty_whiteout_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp) / "bad.tar.gz"
            for record in (("opt/.wh.tool", "file", b"not empty"),
                           ("opt/.wh.tool", "sym", "target"),
                           ("opt/.wh..wh..opq", "dir", None),
                           ("opt/.wh..", "file", b"")):
                with self.subTest(record=record):
                    p.write_bytes(layer([record]))
                    with self.assertRaises(ValueError):
                        filesystem.read_layer(p, True, {})

    def test_whiteouts_preserve_same_layer_additions_and_opaque_dirs(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp)
            (p / "base").write_bytes(layer([
                ("opt/tools", "dir", None),
                ("opt/tools/old", "file", b"old"),
                ("opt/tools/keep", "file", b"lower"),
            ]))
            (p / "next").write_bytes(layer([
                ("opt/tools/new", "file", b"new"),
                ("opt/tools/.wh..wh..opq", "file", b""),
                ("opt/tools/keep", "file", b"replacement"),
            ]))
            fs = {}
            filesystem.read_layer(p / "base", True, fs)
            filesystem.read_layer(p / "next", True, fs)
            self.assertNotIn("opt/tools/old", fs)
            self.assertEqual(fs["opt/tools/new"]["sha256"], hashlib.sha256(b"new").hexdigest())
            self.assertEqual(fs["opt/tools/keep"]["sha256"], hashlib.sha256(b"replacement").hexdigest())
            (p / "remove").write_bytes(layer([
                ("opt/tools/keep", "file", b"same layer"),
                ("opt/tools/.wh.keep", "file", b""),
            ]))
            filesystem.read_layer(p / "remove", True, fs)
            self.assertEqual(fs["opt/tools/keep"]["sha256"], hashlib.sha256(b"same layer").hexdigest())

    def test_relative_absolute_ancestor_chains_cycles_and_missing_links(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp) / "links.tar.gz"
            p.write_bytes(layer([
                ("real/bin/tool", "file", b"tool"),
                ("alias", "sym", "/real"),
                ("chain", "sym", "alias"),
                ("real/bin/sqlite3", "sym", "tool"),
                ("cycle-a", "sym", "cycle-b"),
                ("cycle-b", "sym", "cycle-a"),
                ("missing", "sym", "absent"),
            ]))
            fs = {}
            filesystem.read_layer(p, True, fs)
            self.assertEqual(filesystem.resolve_path(fs, "chain/bin/tool")[0], "real/bin/tool")
            self.assertEqual(filesystem.resolve_path(fs, "real/bin/sqlite3")[0], "real/bin/tool")
            self.assertEqual(filesystem.resolve_path(fs, "alias")[1]["kind"], "dir")
            for path in ("cycle-a", "missing"):
                with self.subTest(path=path), self.assertRaises(ValueError):
                    filesystem.resolve_path(fs, path)

    def test_hard_links_metadata_and_ambiguous_ancestry_fail_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp)
            (p / "base").write_bytes(layer([
                ("bin/tool", "file", b"binary"),
                ("real", "dir", None),
                ("alias", "sym", "real"),
            ]))
            fs = {}
            filesystem.read_layer(p / "base", True, fs)
            (p / "good").write_bytes(layer([("bin/copy", "hard", "bin/tool")]))
            filesystem.read_layer(p / "good", True, fs)
            self.assertEqual(fs["bin/copy"]["sha256"], fs["bin/tool"]["sha256"])
            (p / "replace").write_bytes(layer([("bin/tool", "file", b"new binary")]))
            filesystem.read_layer(p / "replace", True, fs)
            self.assertNotEqual(fs["bin/copy"]["sha256"], fs["bin/tool"]["sha256"])
            old = fs.copy()
            for record in (("bin/bad", "hard", "bin/tool", 0o644),
                           ("alias/child", "file", b"ambiguous")):
                with self.subTest(record=record):
                    (p / "bad").write_bytes(layer([record]))
                    with self.assertRaises(ValueError):
                        filesystem.read_layer(p / "bad", True, fs)
                    self.assertEqual(fs, old)
            (p / "bad").write_bytes(layer([
                ("same", "file", b"parent"), ("same/child", "file", b"child")]))
            with self.assertRaises(ValueError):
                filesystem.read_layer(p / "bad", True, fs)
            self.assertEqual(fs, old)
            for records in ([('alias/.wh.child', 'file', b'')],
                            [('bin/loop-a', 'hard', 'bin/loop-b'),
                             ('bin/loop-b', 'hard', 'bin/loop-a')]):
                (p / "bad").write_bytes(layer(records))
                with self.assertRaises(ValueError):
                    filesystem.read_layer(p / "bad", True, fs)
                self.assertEqual(fs, old)

    def test_reject_traversal_and_special_links(self):
        for path in ("/absolute", "../escape", "a//b", "a/./b", "a/../b", ""):
            with self.subTest(path=path), self.assertRaises(ValueError):
                filesystem.safe_path(path)
        with self.assertRaises(ValueError):
            filesystem.link_target("bin/alias", "../../../escape")
        self.assertEqual(filesystem.link_target("bin/alias", "../lib/tool"), "../lib/tool")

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
            self.assertEqual(fs["usr/bin/sqlite3"]["target"], "../../bin/renamed-cli")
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
    def test_helper_errors_are_classified_without_raw_output(self):
        cases = (
            ("permission denied for /private/location", "permission denied"),
            ("UNTRUSTED signature for /private/location", "signature or integrity invalid"),
            ("corrupt archive at /private/location", "APK corrupted"),
            ("no such file /private/location", "file unavailable"),
        )
        for stderr, category in cases:
            with self.subTest(category=category), patch.object(
                apk.subprocess, "run", side_effect=subprocess.CalledProcessError(
                    1, ["docker"], stderr=stderr
                )
            ):
                with self.assertRaisesRegex(ValueError, category) as failure:
                    apk.helper(Path("/proof"), "apk", "verify", "/proof/test.apk")
                self.assertNotIn("/private/location", str(failure.exception))
        with patch.object(apk.subprocess, "run", side_effect=subprocess.TimeoutExpired(["docker"], 60)):
            with self.assertRaisesRegex(ValueError, "timeout"):
                apk.helper(Path("/proof"), "apk", "verify", "/proof/test.apk")
        with patch.object(apk.subprocess, "run", side_effect=OSError("private host path")):
            with self.assertRaisesRegex(ValueError, "execution failed"):
                apk.helper(Path("/proof"), "apk", "verify", "/proof/test.apk")

    def test_signature_and_binary_match_are_required(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp)
            identity_path = p / "identity.json"
            identity = {
                "service": "backend", "filesystemInspected": True,
                "alpineRelease": "3.24.3", "architecture": "x86_64",
                "apkPackages": {
                    "musl": {"P": "musl", "V": "1.2.6-r3", "A": "x86_64", "o": "musl"},
                    "busybox": {"P": "busybox", "V": "1.37.0-r35", "A": "x86_64", "o": "busybox"},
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

            def fake_verify(directory, selected):
                for name, (_, relative) in selected.items():
                    target = directory / "extracted" / name / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(name.encode())

            with patch.object(apk, "download", side_effect=fake_download), \
                 patch.object(apk, "verify_keys"), patch.object(apk, "verify", side_effect=fake_verify):
                apk.attest(p / "proof", [identity_path])
            attested = json.loads(identity_path.read_text())
            self.assertTrue(attested["packageProof"]["packages"]["musl"]["signatureVerified"])
            self.assertEqual(attested["packageProof"]["packages"]["musl"]["version"], "1.2.6-r3")
            patched = json.loads(json.dumps(identity))
            patched["apkPackages"]["musl"]["V"] = "1.2.6-r5"
            identity_path.write_text(json.dumps(patched))
            with patch.object(apk, "download", side_effect=fake_download), \
                 patch.object(apk, "verify_keys"), patch.object(apk, "verify", side_effect=fake_verify):
                apk.attest(p / "r5", [identity_path])
            self.assertEqual(json.loads(identity_path.read_text())["packageProof"]["packages"]["musl"]["version"],
                             "1.2.6-r5")
            patched["apkPackages"]["musl"]["V"] = "1.2.6-r99"
            identity_path.write_text(json.dumps(patched))
            with patch.object(apk, "download") as download:
                with self.assertRaisesRegex(ValueError, "revision not on"):
                    apk.attest(p / "invalid-revision", [identity_path])
                download.assert_not_called()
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
    def test_protected_evidence_binds_service_image_package_and_inspection(self):
        context = {"sourceSha": "a" * 40, "approvedWorkflowBlob": "b" * 40,
                   "runId": 1, "runAttempt": 1, "artifactId": 2}
        identity = {
            "filesystemInspected": True, "filesystemSha256": "1" * 64,
            "apkDatabaseSha256": "2" * 64, "alpineRelease": "3.24.3",
            "architecture": "x86_64", "apkPackages": {}, "binaryEvidence": {},
            "packageProof": {"helper": apk.HELPER, "keySha256": apk.KEYS, "packages": {}},
        }
        for cve, package, version in (("CVE-2026-107891", "musl", "1.2.6-r3"),
                                      ("CVE-2026-140044", "busybox", "1.37.0-r35")):
            with self.subTest(cve=cve):
                identity["apkPackages"][package] = {"P": package, "V": version,
                                                     "A": "x86_64", "o": package}
                identity["binaryEvidence"][package] = {"path": "bin/tool", "sha256": "3" * 64}
                identity["packageProof"]["packages"][package] = {
                    "version": version, "apkSha256": "4" * 64,
                    "binarySha256": "3" * 64, "signatureVerified": True,
                    "source": "https://dl-cdn.alpinelinux.org/package.apk"}
                finding = {"service": "backend", "cve": cve, "purl": "pkg:apk/alpine/" + package,
                           "packageName": package, "installedVersion": version,
                           "manifestDigest": "sha256:" + "5" * 64,
                           "configDigest": "sha256:" + "6" * 64}
                identity.update({key: finding[key] for key in
                                 ("service", "manifestDigest", "configDigest")})
                expected = report.protected_evidence(finding, identity, context)
                self.assertEqual(len(expected), 64)
                with self.assertRaises(SystemExit):
                    report.protected_evidence(
                        {**finding, "manifestDigest": "sha256:" + "7" * 64}, identity, context)
                self.assertNotEqual(expected, report.protected_evidence(
                    finding, {**identity, "filesystemSha256": "8" * 64}, context))
                self.assertNotEqual(expected, report.protected_evidence(
                    finding, identity, {**context, "runId": 3}))
                with self.assertRaises(SystemExit):
                    report.protected_evidence({**finding, "installedVersion": "wrong"}, identity, context)
                altered = json.loads(json.dumps(identity))
                altered["packageProof"]["packages"][package]["signatureVerified"] = False
                with self.assertRaises(SystemExit):
                    report.protected_evidence(finding, altered, context)

    def test_sqlite_evidence_requires_complete_library_and_cli_inspection(self):
        context = {"sourceSha": "a" * 40, "approvedWorkflowBlob": "b" * 40,
                   "runId": 1, "runAttempt": 1, "artifactId": 2}
        finding = {"service": "backend", "cve": "CVE-2026-119586",
                   "purl": "pkg:apk/alpine/sqlite@3.53.4-r0", "packageName": "sqlite",
                   "installedVersion": "3.53.4-r0", "manifestDigest": "sha256:" + "1" * 64,
                   "configDigest": "sha256:" + "2" * 64}
        identity = {"filesystemInspected": True, "filesystemSha256": "3" * 64,
                    "apkDatabaseSha256": "4" * 64, "alpineRelease": "3.24.3",
                    "architecture": "x86_64", "sqliteInspectionComplete": True,
                    "sqliteCliCandidates": [], "sqliteCliPaths": [],
                    "sqliteReverseDependencies": ["gpg"], "danglingLinkCount": 1,
                    "apkPackages": {"sqlite": None, "sqlite-libs": {
                        "P": "sqlite-libs", "V": "3.53.4-r0", "o": "sqlite"}}}
        identity.update({key: finding[key] for key in
                         ("service", "manifestDigest", "configDigest")})
        expected = report.protected_evidence(finding, identity, context)
        self.assertNotEqual(expected, report.protected_evidence(
            finding, {**identity, "sqliteCliCandidates": ["bin/renamed"]}, context))
        with self.assertRaises(SystemExit):
            report.protected_evidence(finding, {**identity, "sqliteInspectionComplete": False}, context)
        with self.assertRaises(SystemExit):
            report.protected_evidence(finding, {**identity, "apkPackages": {"sqlite-libs": None}}, context)

    def test_alpine_sbom_requires_matching_signed_package_identity(self):
        identity = {"apkPackages": {
            "musl": {"V": "1.2.6-r3", "o": "musl"},
            "busybox": {"V": "1.37.0-r35", "o": "busybox"},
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
            "sqliteInspectionComplete": True, "evidenceSha256": "4" * 64,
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
            finding["sqlitePackageInstalled"] = False
            finding["sqliteInspectionComplete"] = False
            with self.assertRaises(SystemExit):
                report.review({("backend", finding["cve"], finding["purl"]): finding},
                              context, {}, event)
            finding["sqliteInspectionComplete"] = True
            with self.assertRaises(SystemExit):
                report.review({("backend", finding["cve"], finding["purl"]): finding},
                              context, {}, event)
            decision["decisions"][0]["evidenceSha256"] = finding["evidenceSha256"]
            decision["decisions"][0]["externalEvidenceSha256"] = "5" * 64
            event["inputs"]["dispositions"] = json.dumps(decision)
            self.assertEqual(len(report.review({("backend", finding["cve"], finding["purl"]): finding},
                                               context, {}, event)), 1)
            decision["decisions"][0]["externalEvidenceSha256"] = "0" * 64
            event["inputs"]["dispositions"] = json.dumps(decision)
            with self.assertRaises(SystemExit):
                report.review({("backend", finding["cve"], finding["purl"]): finding},
                              context, {}, event)


if __name__ == "__main__":
    unittest.main()
