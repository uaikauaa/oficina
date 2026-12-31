"""Synthetic SARIF diagnostics and integration with the unchanged disposition gate."""
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


report = module("sarif_test_report", "scout-report.py")
sarif = report.sarif
IDENTITY = {"manifestDigest": "sha256:" + "1" * 64, "configDigest": "sha256:" + "2" * 64}
PURL = "pkg:apk/alpine/synthetic@1-r0"
CVE = "CVE-2099-0001"  # Public-format identifier, synthetic and not an advisory claim.


def document(severity="MEDIUM", purl=PURL):
    return {"version": "2.1.0", "runs": [{"tool": {"driver": {"rules": [
        {"id": CVE, "properties": {"cvssV3_severity": severity, "purls": [purl]}}
    ]}}, "results": [{"ruleId": CVE, "ruleIndex": 0}]}]}


class SarifDiagnosticTest(unittest.TestCase):
    def rejected(self, value, expected):
        with self.assertRaises(sarif.Rejected) as captured:
            sarif.parse(value, "backend", IDENTITY, {PURL: {}})
        service = captured.exception.services[0]
        codes = {e["code"] for e in service["errors"]}
        self.assertIn(expected, codes)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "diagnostic.json"
            sarif.write_diagnostic(path, [service])
            saved = json.loads(path.read_text())
            sarif.validate(saved)
            self.assertFalse(saved["auditComplete"])
            self.assertFalse(saved["dispositionsEvaluated"])
        return service

    def test_valid_sarif_and_explicit_matching_index(self):
        rules, results = sarif.parse(document(), "backend", IDENTITY, {PURL: {}})
        self.assertEqual(set(rules), {CVE})
        self.assertEqual(results, [{"ruleId": CVE, "ruleIndex": 0}])

    def test_non_cve_public_identifiers_remain_rejected(self):
        for value in ("GHSA-cfgh-jmpq-2345", "ALPINE-12345"):
            with self.subTest(value=value):
                data = document()
                data["runs"][0]["tool"]["driver"]["rules"][0]["id"] = value
                data["runs"][0]["results"][0]["ruleId"] = value
                result = self.rejected(data, "RESULT_ID_NOT_CVE")
                issue = next(e for e in result["errors"] if e["code"] == "RESULT_ID_NOT_CVE")
                self.assertEqual(issue["identifier"]["publicId"], value)
                self.assertTrue(issue["matchingRulePresent"])

    def test_result_missing_empty_null_and_wrong_identifier_types(self):
        for value, code in ((None, "NULL"), ("", "EMPTY"), ([], "TYPE"), ({}, "TYPE"),
                            (1, "TYPE"), (True, "TYPE"), (1.5, "TYPE"), ("x" * 129, "TOO_LONG")):
            with self.subTest(value=value):
                data = document()
                data["runs"][0]["results"][0]["ruleId"] = value
                self.rejected(data, "RESULT_ID_" + code)
        data = document()
        del data["runs"][0]["results"][0]["ruleId"]
        self.rejected(data, "RESULT_ID_MISSING")

    def test_rule_missing_empty_null_and_wrong_identifier_types(self):
        for value, code in ((None, "NULL"), ("", "EMPTY"), ([], "TYPE"), ({}, "TYPE"),
                            (1, "TYPE"), (False, "TYPE"), ("x" * 129, "TOO_LONG")):
            with self.subTest(value=value):
                data = document()
                data["runs"][0]["tool"]["driver"]["rules"][0]["id"] = value
                self.rejected(data, "RULE_ID_" + code)
        data = document()
        del data["runs"][0]["tool"]["driver"]["rules"][0]["id"]
        self.rejected(data, "RULE_ID_MISSING")

    def test_missing_descriptor_is_distinct_from_invalid_identifier(self):
        data = document()
        data["runs"][0]["tool"]["driver"]["rules"] = []
        issue = self.rejected(data, "RESULT_RULE_MISSING")["errors"][0]
        self.assertFalse(issue["matchingRulePresent"])
        self.assertEqual(issue["identifier"]["publicId"], CVE)

    def test_duplicate_and_nonobject_rules_and_results(self):
        for value in (CVE, "GHSA-cfgh-jmpq-2345"):
            data = document()
            data["runs"][0]["tool"]["driver"]["rules"][0]["id"] = value
            data["runs"][0]["tool"]["driver"]["rules"] *= 2
            self.rejected(data, "RULE_DUPLICATE")
        for section, value, expected in (("rules", None, "RULE_NOT_OBJECT"),
                                         ("results", [], "RESULT_NOT_OBJECT")):
            data = document()
            parent = data["runs"][0]["tool"]["driver"] if section == "rules" else data["runs"][0]
            parent[section] = [value]
            self.rejected(data, expected)

    def test_unknown_severity_and_missing_or_unknown_purl(self):
        for severity in ("UNKNOWN", "high", None, {}, []):
            with self.subTest(severity=severity):
                self.rejected(document(severity), "RULE_SEVERITY_INVALID")
        data = document()
        del data["runs"][0]["tool"]["driver"]["rules"][0]["properties"]["purls"]
        self.rejected(data, "RULE_PURLS_INVALID")
        for purls in ([], "not-a-list", [None], [{}], [PURL] * 1001):
            data = document()
            data["runs"][0]["tool"]["driver"]["rules"][0]["properties"]["purls"] = purls
            self.rejected(data, "RULE_PURLS_INVALID")
        self.rejected(document(purl="pkg:apk/alpine/not-in-inventory@1"), "RULE_PURL_NOT_IN_INVENTORY")

    def test_unsupported_versions_shapes_and_rule_properties(self):
        for version in (None, "2.0.0", "2.2.0", {}, "2.1.0\nsecret"):
            data = document()
            data["version"] = version
            self.rejected(data, "SARIF_VERSION_UNSUPPORTED")
        self.rejected([], "SARIF_ROOT_INVALID")
        data = document()
        data["runs"] = []
        self.rejected(data, "SARIF_RUNS_INVALID")
        for part, replacement, code in (("tool", [], "SARIF_TOOL_INVALID"),
                                         ("rules", {}, "SARIF_RULES_INVALID"),
                                         ("results", None, "SARIF_RESULTS_INVALID"),
                                         ("properties", [], "RULE_PROPERTIES_INVALID")):
            data = document()
            run = data["runs"][0]
            if part == "tool": run[part] = replacement
            elif part == "rules": run["tool"]["driver"][part] = replacement
            elif part == "results": run[part] = replacement
            else: run["tool"]["driver"]["rules"][0][part] = replacement
            self.rejected(data, code)

    def test_reference_variants_never_infer_a_cve(self):
        for index in (-1, 1, True, "0", None):
            data = document()
            data["runs"][0]["results"][0]["ruleIndex"] = index
            self.rejected(data, "RESULT_INDEX_INVALID")
        data = document()
        data["runs"][0]["results"][0]["rule"] = {"id": CVE}
        self.rejected(data, "RESULT_REFERENCE_UNSUPPORTED")
        del data["runs"][0]["results"][0]["ruleId"]
        self.rejected(data, "RESULT_ID_MISSING")

    def test_load_rejects_malformed_duplicate_nonfinite_deep_and_excessive_json(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "input.json"
            for value in (b'{"secret":', b'{"runs":[],"runs":[]}', b'{"secret":NaN}', b'\xff'):
                path.write_bytes(value)
                with self.subTest(value=value[:30]):
                    with self.assertRaises(sarif.Rejected) as captured:
                        sarif.load(path, "backend", IDENTITY)
                    self.assertEqual(captured.exception.services[0]["errors"][0]["code"], "SARIF_MALFORMED_JSON")
            path.write_bytes(b'[' * 2000 + b']' * 2000)
            with self.assertRaises(sarif.Rejected) as captured:
                sarif.load(path, "backend", IDENTITY)
            self.assertEqual(captured.exception.services[0]["errors"][0]["code"], "SARIF_TOO_COMPLEX")
            path.write_text(json.dumps({"quoted": '[' * 2000 + '\\"' + ']' * 2000}))
            self.assertIn("quoted", sarif.load(path, "backend", IDENTITY))
            path.write_bytes(b' ' * (sarif.MAX_BYTES + 1))
            with self.assertRaises(sarif.Rejected) as captured:
                sarif.load(path, "backend", IDENTITY)
            self.assertEqual(captured.exception.services[0]["errors"][0]["code"], "SARIF_TOO_LARGE")
            path.unlink()
            with self.assertRaises(sarif.Rejected) as captured:
                sarif.load(path, "backend", IDENTITY)
            self.assertEqual(captured.exception.services[0]["errors"][0]["code"], "SARIF_UNREADABLE")

    def test_excessive_counts_and_diagnostic_truncation_remain_fail_closed(self):
        data = document()
        data["runs"][0]["tool"]["driver"]["rules"] *= sarif.MAX_RULES + 1
        self.rejected(data, "SARIF_COLLECTION_TOO_LARGE")
        data = document()
        data["runs"][0]["results"] *= sarif.MAX_RESULTS + 1
        self.rejected(data, "SARIF_COLLECTION_TOO_LARGE")
        data = document()
        data["runs"][0]["results"] = [{"ruleId": "secret-invalid"}] * 100
        service = self.rejected(data, "RESULT_ID_NOT_CVE")
        self.assertEqual(len(service["errors"]), sarif.MAX_ERRORS)
        self.assertTrue(service["truncated"])

    def test_diagnostic_never_exports_injected_identifier_messages_or_paths(self):
        for value in ("secret-value\n::warning::injected /private/key", "CVE-2099-0001\nsecret",
                      "GHSA-cfgh-jmpq-2345/invalid-suffix", "GHSA-abcd-efgh-1234", "\ud800", "secret" * 100):
            data = document()
            data["runs"][0]["results"][0]["ruleId"] = value
            service = self.rejected(data, "RESULT_ID_NOT_CVE" if len(value) <= sarif.MAX_ID else "RESULT_ID_TOO_LONG")
            serialized = json.dumps(service)
            self.assertNotIn("secret", serialized)
            self.assertNotIn("/private", serialized)
            self.assertNotIn("::warning", serialized)
            self.assertIsNone(service["errors"][0]["identifier"]["publicId"])
            self.assertEqual(service["errors"][0]["identifier"]["sha256"], hashlib.sha256(value.encode('utf-8', errors='surrogatepass')).hexdigest())

    def test_diagnostic_validator_has_closed_fields_and_fixed_incomplete_state(self):
        evidence = sarif.Evidence("backend", {"manifestDigest": "/secret", "configDigest": []})
        evidence.add("RESULT_ID_NOT_CVE", "secret")
        value = {"schemaVersion": 1, "kind": "incomplete_sarif_diagnostic", "auditComplete": False,
                 "dispositionsEvaluated": False, "services": [evidence.data]}
        sarif.validate(value)
        self.assertIsNone(value["services"][0]["manifestDigest"])
        for mutate in (lambda d: d.update(message="secret"), lambda d: d.update(auditComplete=True),
                       lambda d: d["services"][0]["errors"][0].update(code="secret"),
                       lambda d: d["services"][0]["errors"][0]["identifier"].update(publicId="secret"),
                       lambda d: d["services"][0].update(manifestDigest="/private/key")):
            altered = copy.deepcopy(value)
            mutate(altered)
            with self.assertRaises(ValueError): sarif.validate(altered)


def fixture(root, severity="MEDIUM"):
    context = {"sourceSha": "a" * 40, "approvedWorkflowBlob": "b" * 40,
               "runId": 1, "runAttempt": 1, "artifactId": 2}
    transfer = {"images": {}}
    for service in report.SERVICES:
        identity = {"service": service, **IDENTITY, "tarSha256": "3" * 64,
                    "filesystemInspected": True, "sqliteCliPaths": [], "sqliteCliCandidates": [],
                    "alpineRelease": "3.24.3", "architecture": "x86_64",
                    "apkPackages": {}, "binaryEvidence": {}, "packageProof": {"packages": {}}}
        packages = []
        for name, version in (("musl", "1.2.6-r3"), ("busybox", "1.37.0-r35")):
            identity["apkPackages"][name] = {"V": version, "o": name}
            identity["binaryEvidence"][name] = {"sha256": "4" * 64}
            identity["packageProof"]["packages"][name] = {"signatureVerified": True, "binarySha256": "4" * 64}
            packages.append({"type": "apk", "name": name, "version": version,
                             "purl": f"pkg:apk/alpine/{name}@{version}?arch=x86_64&os_name=alpine&os_version=3.24"})
        for index in range(8):
            packages.append({"type": "deb" if service == "migrations" else "apk", "name": f"synthetic-{index}",
                             "version": "1-r0", "purl": PURL + f"?synthetic={index}"})
        sbom = {"source": {"image": {"digest": identity["manifestDigest"], "manifest": {"config": {"digest": identity["configDigest"]}}}}, "artifacts": packages}
        for name, data in (("identity", identity), ("scout", sbom)):
            suffix = ".sbom" if name == "scout" else ""
            (root / f"{name}-{service}{suffix}.json").write_text(json.dumps(data))
        (root / f"scout-{service}.sarif.json").write_text(json.dumps(document(severity, packages[-1]["purl"])))
        transfer["images"][service] = {key: identity[key] for key in ("manifestDigest", "tarSha256")}
    (root / "transfer-manifest.json").write_text(json.dumps(transfer))
    (root / "context.json").write_text(json.dumps(context))
    return context, transfer


class CollectorIntegrationTest(unittest.TestCase):
    def invoke(self, root, dispositions=""):
        event = root / "event.json"
        event.write_text(json.dumps({"inputs": {"dispositions": dispositions}}))
        env = dict(os.environ, GITHUB_EVENT_PATH=str(event), GITHUB_EVENT_NAME="workflow_dispatch",
                   GITHUB_ACTOR="uaikauaa", GITHUB_REF="refs/heads/main", PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run([sys.executable, str(Path(__file__).with_name("scout-report.py")),
                               str(root), str(root / "context.json"), str(root / "scout-report.json")],
                              env=env, capture_output=True, text=True)

    def test_valid_collection_remains_an_audit_report(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fixture(root)
            process = self.invoke(root)
            self.assertEqual(process.returncode, 0, process.stderr)
            audit = json.loads((root / "scout-report.json").read_text())
            self.assertEqual(set(audit["reports"]), set(report.SERVICES))
            self.assertFalse((root / "scout-diagnostic.json").exists())

    def test_four_synthetic_non_cve_advisories_survive_failure_and_input_cleanup(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fixture(root)
            ids = {"backend": ["GHSA-cfgh-jmpq-2345", "GHSA-cfgh-jmpq-6789", "GHSA-cfgh-jmpq-cfgh"],
                   "frontend": ["GHSA-cfgh-jmpq-jmpq"]}
            for service, values in ids.items():
                data = document()
                original = data["runs"][0]["tool"]["driver"]["rules"][0]
                data["runs"][0]["tool"]["driver"]["rules"] = [{**original, "id": x} for x in values]
                data["runs"][0]["results"] = [{"ruleId": x} for x in values]
                (root / f"scout-{service}.sarif.json").write_text(json.dumps(data))
            process = self.invoke(root)
            self.assertNotEqual(process.returncode, 0)
            self.assertFalse((root / "scout-report.json").exists())
            path = root / "scout-diagnostic.json"
            diagnostic = json.loads(path.read_text())
            sarif.validate(diagnostic)
            self.assertEqual({s["service"] for s in diagnostic["services"]}, set(ids))
            exported = {e["identifier"]["publicId"] for s in diagnostic["services"] for e in s["errors"]}
            self.assertEqual(exported, set(ids["backend"] + ids["frontend"]))
            for raw in root.glob("*.sarif.json"): raw.unlink()
            self.assertTrue(path.exists())
            self.assertNotIn(str(root), path.read_text())

    def test_malformed_sarif_preserves_diagnostic_and_nonzero_exit(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fixture(root)
            (root / "scout-backend.sarif.json").write_text('{"secret":"incomplete')
            process = self.invoke(root)
            self.assertNotEqual(process.returncode, 0)
            self.assertFalse((root / "scout-report.json").exists())
            diagnostic = (root / "scout-diagnostic.json").read_text()
            self.assertIn("SARIF_MALFORMED_JSON", diagnostic)
            self.assertNotIn("secret", diagnostic)

    def test_missing_dispositions_still_fail_after_valid_collection(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fixture(root, "HIGH")
            process = self.invoke(root)
            self.assertNotEqual(process.returncode, 0)
            self.assertIn("require explicit owner dispositions", process.stderr)
            self.assertTrue((root / "scout-report.json").exists())
            self.assertFalse((root / "scout-diagnostic.json").exists())

    def test_incorrect_duplicate_missing_and_excess_dispositions_still_fail(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            context, transfer = fixture(root, "HIGH")
            _, flagged = report.collect(root, context, transfer)
            decisions = [{**{k: f[k] for k in ("service", "cve", "purl", "packageName", "installedVersion", "manifestDigest", "configDigest")},
                          "status": "FIXED", "reason": "Synthetic contract test only, no real disposition.",
                          "supplierAdvisory": "https://example.invalid/advisory", "evidenceSha256": "5" * 64}
                         for f in flagged.values()]
            payload = {**context, "reviewer": "uaikauaa", "decisions": decisions}
            env = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_ACTOR": "uaikauaa", "GITHUB_REF": "refs/heads/main"}
            with patch.dict(os.environ, env, clear=True):
                self.assertEqual(len(report.review(flagged, context, transfer, {"inputs": {"dispositions": json.dumps(payload)}})), 3)
            for case in ("missing", "duplicate", "excess", "digest", "reviewer", "risk"):
                value = copy.deepcopy(payload)
                if case == "missing": value["decisions"].pop()
                elif case == "duplicate": value["decisions"].append(value["decisions"][0])
                elif case == "excess": value["decisions"].append({**value["decisions"][0], "cve": "CVE-2099-9999"})
                elif case == "digest": value["decisions"][0]["manifestDigest"] = "sha256:" + "0" * 64
                elif case == "reviewer": value["reviewer"] = "not-owner"
                else: value["decisions"][0]["status"] = "ACCEPTED_RISK"
                with self.subTest(case=case):
                    process = self.invoke(root, json.dumps(value))
                    self.assertNotEqual(process.returncode, 0)
                    self.assertEqual(json.loads((root / "scout-report.json").read_text())["dispositions"], [])


if __name__ == "__main__":
    unittest.main()
