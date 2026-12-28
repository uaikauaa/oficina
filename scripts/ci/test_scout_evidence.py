"""Synthetic evidence contract, isolation and integrity regressions."""
import copy
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest

def module(name, file):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(file))
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value

evidence = module("directed_evidence", "scout-evidence.py")
report = module("directed_report", "scout-report.py")


class EvidenceTest(unittest.TestCase):
    def fixture(self, root):
        blobs = root / "blobs/sha256"
        blobs.mkdir(parents=True)
        def store(raw):
            digest = hashlib.sha256(raw).hexdigest()
            (blobs / digest).write_bytes(raw)
            return {"digest": "sha256:" + digest, "size": len(raw)}
        layers = []
        filesystem = {}
        for files in (
            {"bin/coreutils": b"synthetic GNU", "app/app.jar": b"jar", "private/secret": b"DO_NOT_EXPORT"},
            {"bin/.wh.coreutils": b"", "opt/oficina/fonts/fontconfig.properties": b"private config"},
        ):
            stream = io.BytesIO()
            with tarfile.open(fileobj=stream, mode="w") as archive:
                for name, data in files.items():
                    info = tarfile.TarInfo(name)
                    info.size = len(data)
                    archive.addfile(info, io.BytesIO(data))
            descriptor = store(stream.getvalue())
            descriptor["mediaType"] = "application/vnd.oci.image.layer.v1.tar"
            layers.append(descriptor)
            evidence.fs.read_layer(blobs / descriptor["digest"][7:], False, filesystem)
        config = store(json.dumps({"architecture": "amd64", "os": "linux", "config": {"Env": ["PASSWORD=DO_NOT_EXPORT"]},
                                  "history": [{"created_by": "DO_NOT_EXPORT"}],
                                  "rootfs": {"diff_ids": [x["digest"] for x in layers]}}).encode())
        manifest = store(json.dumps({"config": config, "layers": layers}).encode())
        fs_hash = hashlib.sha256(json.dumps({
            k: {field: value for field, value in entry.items() if field != "content"}
            for k, entry in sorted(filesystem.items())
        }, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        return {"manifestDigest": manifest["digest"], "configDigest": config["digest"], "filesystemSha256": fs_hash}

    def test_whitelist_whiteouts_and_determinism(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            identity = self.fixture(root)
            value = evidence.collect(root, identity)
            self.assertEqual(value, evidence.collect(root, identity))
            self.assertEqual(value["files"]["coreutils"], {"state": "absent"})
            self.assertEqual(value["history"][0]["files"]["coreutils"]["state"], "file")
            self.assertIn("coreutils", value["history"][1]["whiteouts"])
            self.assertNotIn("DO_NOT_EXPORT", json.dumps(value))
            self.assertNotIn("private/secret", json.dumps(value))
            evidence.validate(value)
            report.validate_directed(identity | {"directedEvidence": value})

    def test_reject_identity_and_tampered_blob(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            identity = self.fixture(root)
            with self.assertRaises(ValueError):
                evidence.collect(root, identity | {"configDigest": "sha256:" + "0" * 64})
            with self.assertRaises(ValueError):
                evidence.collect(root, identity | {"filesystemSha256": "0" * 64})
            manifest = root / "blobs/sha256" / identity["manifestDigest"][7:]
            manifest.write_bytes(manifest.read_bytes() + b" ")
            with self.assertRaises(ValueError):
                evidence.collect(root, identity)

    def test_closed_schema_and_bounds(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            identity = self.fixture(root)
            value = evidence.collect(root, identity)
            for key, replacement in (("Env", []), ("history", [value["history"][0]] * 65),
                                     ("versions", {"secret": "untrusted"})):
                bad = copy.deepcopy(value)
                bad[key] = replacement
                with self.assertRaises(ValueError):
                    evidence.validate(bad)
            bad = copy.deepcopy(value)
            bad["files"]["app.jar"]["target"] = "../../private"
            with self.assertRaises(ValueError):
                evidence.validate(bad)
            bad = copy.deepcopy(value)
            del bad["files"]["app.jar"]["sha256"]
            with self.assertRaises(ValueError):
                evidence.validate(bad)
            report.validate_directed(identity)  # Legacy schema remains supported.
            with self.assertRaises(SystemExit):
                report.validate_directed(identity | {"configDigest": "sha256:" + "0" * 64,
                                                     "directedEvidence": value})
            with self.assertRaises(SystemExit):
                report.write_report(root / "oversize.json", {"data": "x" * 4_000_000})

    def test_diff_id_tampering_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            identity = self.fixture(root)
            blobs = root / "blobs/sha256"
            manifest = json.loads((blobs / identity["manifestDigest"][7:]).read_text())
            config = json.loads((blobs / identity["configDigest"][7:]).read_text())
            config["rootfs"]["diff_ids"][0] = "sha256:" + "0" * 64
            raw = json.dumps(config).encode()
            digest = "sha256:" + hashlib.sha256(raw).hexdigest()
            (blobs / digest[7:]).write_bytes(raw)
            manifest["config"].update(digest=digest, size=len(raw))
            raw = json.dumps(manifest).encode()
            manifest_digest = "sha256:" + hashlib.sha256(raw).hexdigest()
            (blobs / manifest_digest[7:]).write_bytes(raw)
            with self.assertRaises(ValueError):
                evidence.collect(root, identity | {"manifestDigest": manifest_digest, "configDigest": digest})

    def test_links_are_confined_to_allowed_targets(self):
        target = {"kind": "file", "sha256": "a" * 64, "size": 10}
        files = {"bin/busybox": target, "usr/bin/uniq": {"kind": "sym", "target": "/bin/busybox"}}
        self.assertEqual(evidence.records(files)["uniq"]["target"], "busybox")
        for link in ("../../../../secret", "/private/secret", "/usr/bin/uniq"):
            files["usr/bin/uniq"]["target"] = link
            files["private/secret"] = target
            with self.assertRaises(ValueError):
                evidence.records(files)

    def test_disposition_gate_remains_closed_without_decisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            destination = Path(tmp) / "report.json"
            for severity in ("HIGH", "CRITICAL", "UNSPECIFIED"):
                report.write_report(destination, {"reports": {}, "dispositions": []})
                with self.assertRaises(SystemExit):
                    report.review({("backend", "CVE-2026-1", "pkg:test"): {"severity": severity}},
                                  {}, {}, {"inputs": {"dispositions": ""}})
                self.assertEqual(json.loads(destination.read_text())["dispositions"], [])


if __name__ == "__main__":
    unittest.main()
