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
OVE = "OVE-20261229-0001"  # Published advisory; all packages/digests below remain synthetic.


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
        value = {"schemaVersion": 2, "kind": "incomplete_sarif_diagnostic", "auditComplete": False,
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


class PublicAdvisoryTest(unittest.TestCase):
    rejected = SarifDiagnosticTest.rejected
    def test_public_ove_exact_hash_and_no_cve_alias(self):
        self.assertEqual(hashlib.sha256(OVE.encode()).hexdigest(),
                         "397a95531db433318941516f064ad9870c25f4c9729f7b54aaceb7da87df134d")
        self.assertEqual(sarif.PUBLIC_ADVISORIES[OVE]["namespace"], "OVE")
        self.assertEqual(sarif.PUBLIC_ADVISORIES[OVE]["aliases"], [])
        self.assertEqual(sarif.identifier(OVE)["publicId"], OVE)

    def ove_document(self):
        value = document()
        value["runs"][0]["tool"]["driver"]["rules"][0]["id"] = OVE
        value["runs"][0]["results"][0]["ruleId"] = OVE
        return value

    def test_only_verified_ove_and_musl_inventory_are_accepted(self):
        inventory = {PURL: {"type": "apk", "name": "musl"}}
        rules, results = sarif.parse(self.ove_document(), "backend", IDENTITY, inventory)
        self.assertEqual(set(rules), {OVE})
        self.assertEqual(results[0]["ruleId"], OVE)
        for value in ("OVE-20990101-0001", OVE + "\n", "SECRET-0000000000"):
            data = self.ove_document()
            data["runs"][0]["tool"]["driver"]["rules"][0]["id"] = value
            data["runs"][0]["results"][0]["ruleId"] = value
            self.rejected(data, "RESULT_ID_NOT_CVE")
        for service, packages in (("migrations", inventory), ("frontend", {PURL: {"type": "apk", "name": "wrong"}})):
            with self.assertRaises(sarif.Rejected):
                sarif.parse(self.ove_document(), service, IDENTITY, packages)

    def test_scanner_aliases_never_establish_public_aliases(self):
        for aliases in ([CVE], [CVE, "CVE-2099-0002"], None, "secret", {}, ["secret\n/path"]):
            data = self.ove_document()
            data["runs"][0]["tool"]["driver"]["rules"][0]["properties"]["aliases"] = aliases
            self.rejected(data, "RULE_ALIAS_UNVERIFIED")

    def test_public_advisory_without_a_result_is_not_silently_dropped(self):
        data = self.ove_document()
        data["runs"][0]["results"] = []
        service = self.rejected(data, "RULE_ADVISORY_RESULT_MISSING")
        self.assertEqual(service["retainedResults"], [])

    def test_valid_unversioned_purl_and_encoded_scope_match_inventory(self):
        for purl in ("pkg:npm/%40example/example", "pkg:maven/org.example/library@1.0#subdir"):
            rules, _ = sarif.parse(document(purl=purl), "backend", IDENTITY, {purl: {}})
            self.assertEqual(rules[CVE]["properties"]["purls"], [purl])

    def test_public_advisory_rejects_malicious_fixed_version_without_exporting_it(self):
        for fixed in ({"secret": "private"}, ["secret"], "1-r0\n::error::secret", "secret" * 100):
            data = self.ove_document()
            data["runs"][0]["tool"]["driver"]["rules"][0]["properties"]["fixed_version"] = fixed
            service = self.rejected(data, "RULE_FIXED_VERSION_INVALID")
            self.assertNotIn("secret", json.dumps(service))
            self.assertEqual(service["retainedResults"], [])

    def test_duplicate_results_are_rejected_at_every_severity(self):
        for severity in sarif.SEVERITIES:
            data = document(severity)
            data["runs"][0]["results"] *= 2
            service = self.rejected(data, "RESULT_DUPLICATE")
            self.assertEqual(service["retainedResults"], [])

    def test_invalid_purl_is_rejected_even_if_present_in_inventory(self):
        for purl in ("/private/key", "pkg:apk/name@", "pkg:npm/%xx", PURL + "\nsecret", "pkg:x/" + "a" * 2049):
            with self.assertRaises(sarif.Rejected) as caught:
                sarif.parse(document(purl=purl), "backend", IDENTITY, {purl: {}})
            self.assertIn("RULE_PURLS_INVALID", {e["code"] for e in caught.exception.services[0]["errors"]})
            self.assertEqual(caught.exception.services[0]["retainedResults"], [])

    def test_unknown_identifier_retains_valid_record_without_approving_partial_collection(self):
        data = document("HIGH")
        run = data["runs"][0]
        run["tool"]["driver"]["rules"].append({"id": "private unknown", "properties": {"secret": "/private/key"}})
        run["results"].append({"ruleId": "private unknown", "message": {"text": "::error::secret"}})
        service = self.rejected(data, "RULE_ID_NOT_CVE")
        self.assertEqual(service["retainedResults"], [{"ruleIndex": 0, "resultIndex": 0,
            "identifier": CVE, "namespace": "CVE", "severity": "HIGH",
            "purlSha256": [hashlib.sha256(PURL.encode()).hexdigest()]}])
        encoded = json.dumps(service)
        for forbidden in ("private unknown", "secret", PURL, "::error::", "/private/key"):
            self.assertNotIn(forbidden, encoded)

    def test_partial_records_are_bounded_and_ambiguous_rules_not_retained(self):
        data = document()
        run = data["runs"][0]
        run["tool"]["driver"]["rules"] = [{"id": f"CVE-2099-{i:04}", "properties": {
            "cvssV3_severity": "HIGH", "purls": [PURL]}} for i in range(sarif.MAX_RETAINED + 12)]
        run["results"] = [{"ruleId": r["id"]} for r in run["tool"]["driver"]["rules"]]
        run["results"].append({"ruleId": "unknown"})
        service = self.rejected(data, "RESULT_ID_NOT_CVE")
        self.assertEqual(len(service["retainedResults"]), sarif.MAX_RETAINED)
        self.assertTrue(service["retainedResultsTruncated"])
        run["tool"]["driver"]["rules"] = [run["tool"]["driver"]["rules"][0]] * 2
        run["results"] = [{"ruleId": "CVE-2099-0000"}]
        service = self.rejected(data, "RULE_DUPLICATE")
        self.assertEqual(service["retainedResults"], [])

    def test_schema_v2_rejects_partial_record_injection_and_complete_claims(self):
        data = document()
        data["runs"][0]["results"].append({"ruleId": "unknown"})
        service = self.rejected(data, "RESULT_ID_NOT_CVE")
        value = {"schemaVersion": 2, "kind": "incomplete_sarif_diagnostic", "auditComplete": False,
                 "dispositionsEvaluated": False, "services": [service]}
        for field, payload in (("identifier", "secret"), ("namespace", "OTHER"), ("severity", "UNKNOWN"),
                               ("purlSha256", [PURL]), ("ruleIndex", True), ("message", "secret")):
            bad = copy.deepcopy(value)
            bad["services"][0]["retainedResults"][0][field] = payload
            with self.assertRaises(ValueError): sarif.validate(bad)
        bad = copy.deepcopy(value)
        bad["services"][0]["retainedResults"] *= 2
        with self.assertRaises(ValueError): sarif.validate(bad)

    def test_schema_v1_historical_diagnostics_remain_readable(self):
        service = self.rejected({"version": "invalid"}, "SARIF_VERSION_UNSUPPORTED")
        del service["retainedResults"]
        del service["retainedResultsTruncated"]
        sarif.validate({"schemaVersion": 1, "kind": "incomplete_sarif_diagnostic", "auditComplete": False,
                        "dispositionsEvaluated": False, "services": [service]})

    def test_byte_budget_preserves_errors_and_explicitly_marks_partial_record_truncation(self):
        services = []
        for name in sarif.SERVICES:
            evidence = sarif.Evidence(name, IDENTITY)
            for i in range(sarif.MAX_ERRORS):
                evidence.add("RESULT_ID_NOT_CVE", "unknown" + str(i))
            evidence.data["retainedResults"] = [{"ruleIndex": i, "resultIndex": i,
                "identifier": "CVE-2099-" + str(i), "namespace": "CVE", "severity": "HIGH",
                "purlSha256": ["a" * 64] * 4} for i in range(sarif.MAX_RETAINED)]
            services.append(evidence.data)
        untouched = copy.deepcopy(services)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "partial.json"
            sarif.write_diagnostic(path, services)
            saved = json.loads(path.read_text())
            sarif.validate(saved)
            self.assertLessEqual(path.stat().st_size, sarif.MAX_DIAGNOSTIC)
            self.assertTrue(all(s["retainedResultsTruncated"] for s in saved["services"]))
            self.assertTrue(all(len(s["errors"]) == sarif.MAX_ERRORS for s in saved["services"]))
            self.assertEqual(services, untouched)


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
            self.assertEqual({s["service"] for s in diagnostic["services"] if s["errors"]}, set(ids))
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

    def test_public_ove_preserves_identity_and_requires_explicit_bound_owner_decision(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            context, transfer = fixture(root)
            identity_path = root / "identity-backend.json"
            identity = json.loads(identity_path.read_text())
            identity.update(service="backend", filesystemSha256="6" * 64, apkDatabaseSha256="7" * 64)
            identity["apkPackages"]["musl"]["V"] = "1.2.6-r5"
            identity["packageProof"].update(helper={"synthetic": True}, keySha256=["8" * 64])
            identity["packageProof"]["packages"]["musl"].update(version="1.2.6-r5", apkSha256="9" * 64)
            identity_path.write_text(json.dumps(identity))
            sbom_path = root / "scout-backend.sbom.json"
            sbom = json.loads(sbom_path.read_text().replace("1.2.6-r3", "1.2.6-r5"))
            sbom_path.write_text(json.dumps(sbom))
            purl = sbom["artifacts"][0]["purl"]
            data = document("HIGH", purl)
            data["runs"][0]["tool"]["driver"]["rules"][0]["id"] = OVE
            data["runs"][0]["results"][0]["ruleId"] = OVE
            (root / "scout-backend.sarif.json").write_text(json.dumps(data))
            process = self.invoke(root)
            self.assertNotEqual(process.returncode, 0)
            self.assertIn("require explicit owner dispositions", process.stderr)
            output = json.loads((root / "scout-report.json").read_text())
            finding = output["reports"]["backend"]["findings"][0]
            self.assertEqual((finding["cve"], finding["advisoryId"], finding["advisoryNamespace"], finding["aliases"]),
                             (None, OVE, "OVE", []))
            self.assertEqual(output["dispositions"], [])
            self.assertEqual(len(finding["evidenceSha256"]), 64)
            decision = {k: finding[k] for k in ("service", "cve", "advisoryId", "advisoryNamespace", "aliases",
                "purl", "packageName", "installedVersion", "manifestDigest", "configDigest", "evidenceSha256", "supplierAdvisory")}
            decision.update(status="FIXED", reason="Synthetic gate test only; not a real security decision.")
            payload = {**context, "reviewer": "uaikauaa", "decisions": [decision]}
            # This is a local synthetic contract test, not submission of a decision.
            process = self.invoke(root, json.dumps(payload))
            self.assertEqual(process.returncode, 0, process.stderr)
            for field, value in (("advisoryId", "OVE-20990101-0001"), ("advisoryNamespace", "CVE"),
                                  ("cve", CVE), ("aliases", [CVE]), ("evidenceSha256", "a" * 64),
                                  ("installedVersion", "1.2.6-r3"),
                                  ("supplierAdvisory", "https://example.invalid/"),
                                  ("configDigest", "sha256:" + "0" * 64), ("status", "ACCEPTED_RISK")):
                altered = copy.deepcopy(payload)
                altered["decisions"][0][field] = value
                with self.subTest(field=field):
                    self.assertNotEqual(self.invoke(root, json.dumps(altered)).returncode, 0)
            for decisions in ([], [decision, decision], [decision, {**decision, "advisoryId": "OVE-20990101-0001"}]):
                altered = {**payload, "decisions": decisions}
                self.assertNotEqual(self.invoke(root, json.dumps(altered)).returncode, 0)
            wrong_namespace = {k: v for k, v in decision.items() if k not in ("advisoryId", "advisoryNamespace", "aliases")}
            wrong_namespace["cve"] = OVE
            self.assertNotEqual(self.invoke(root, json.dumps({**payload, "decisions": [wrong_namespace]})).returncode, 0)
            # Even matching signed evidence does not prove an affected revision fixed.
            affected = {**finding, "installedVersion": "1.2.6-r3"}
            affected_decision = {**decision, "installedVersion": "1.2.6-r3"}
            flagged = {("backend", OVE, purl): affected}
            with patch.dict(os.environ, {"GITHUB_EVENT_NAME": "workflow_dispatch",
                                         "GITHUB_ACTOR": "uaikauaa", "GITHUB_REF": "refs/heads/main"}):
                with self.assertRaisesRegex(SystemExit, "fix not verified"):
                    report.review(flagged, context, transfer,
                                  {"inputs": {"dispositions": json.dumps({**payload, "decisions": [affected_decision]})}})

    def test_failed_report_write_cannot_approve_collection(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fixture(root)
            (root / "scout-report.json").mkdir()
            result = self.invoke(root)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((root / "scout-report.json").is_file())
            self.assertFalse((root / "scout-diagnostic.json").exists())

    def test_partial_known_findings_in_all_services_survive_unknown_id_and_cleanup(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fixture(root, "HIGH")
            path = root / "scout-backend.sarif.json"
            data = json.loads(path.read_text())
            data["runs"][0]["results"].append({"ruleId": "private unknown"})
            path.write_text(json.dumps(data))
            process = self.invoke(root)
            self.assertNotEqual(process.returncode, 0)
            self.assertFalse((root / "scout-report.json").exists())
            diagnostic_path = root / "scout-diagnostic.json"
            diagnostic = json.loads(diagnostic_path.read_text())
            sarif.validate(diagnostic)
            self.assertEqual(len(diagnostic["services"]), 3)
            self.assertTrue(all(s["retainedResults"][0]["identifier"] == CVE for s in diagnostic["services"]))
            for raw in root.glob("*.sarif.json"): raw.unlink()
            self.assertTrue(diagnostic_path.exists())
            self.assertNotIn("private unknown", diagnostic_path.read_text())


if __name__ == "__main__":
    unittest.main()
