#!/usr/bin/env python3
"""Bind Scout findings and optional owner dispositions to one exact source run."""

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import parse_qs, urlparse

SERVICES = ("backend", "frontend", "migrations")
SEVERITIES = {"CRITICAL", "HIGH", "MEDIUM", "LOW", "UNSPECIFIED"}
CVE = re.compile(r"^CVE-\d{4}-\d+$")
SHA = re.compile(r"^[a-f0-9]{64}$")
KNOWN_ADVISORIES = {
    "CVE-2026-107891": "https://github.com/alpinelinux/aports/blob/3.24-stable/main/musl/APKBUILD",
    "CVE-2026-140044": "https://github.com/alpinelinux/aports/blob/3.24-stable/main/busybox/APKBUILD",
    "CVE-2026-119586": "https://www.sqlite.org/cves.html",
}
PROTECTED_FINDINGS = {
    "CVE-2026-107891": "musl",
    "CVE-2026-140044": "busybox",
    "CVE-2026-119586": "sqlite",
}

_sarif_spec = importlib.util.spec_from_file_location("scout_sarif", Path(__file__).with_name("scout-sarif.py"))
sarif = importlib.util.module_from_spec(_sarif_spec)
_sarif_spec.loader.exec_module(sarif)


def fail(message):
    raise SystemExit(message)


def load(path):
    return json.loads(Path(path).read_text())


def validate_directed(identity):
    if "directedEvidence" not in identity:
        return
    spec = importlib.util.spec_from_file_location("report_evidence", Path(__file__).with_name("scout-evidence.py"))
    evidence = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(evidence)
    value = identity["directedEvidence"]
    evidence.validate(value)
    for field in ("manifestDigest", "configDigest", "filesystemSha256"):
        if value[field] != identity[field]:
            fail("directed evidence identity mismatch")


def write_report(path, output):
    data = json.dumps(output, indent=2, sort_keys=True) + "\n"
    if len(data.encode()) > 4_000_000:
        fail("sanitized report exceeds size limit")
    Path(path).write_text(data)


def check_alpine_sbom(service, identity, packages):
    for name in ("musl", "busybox"):
        installed = identity["apkPackages"][name]
        matches = [p for p in packages if p.get("type") == "apk" and p.get("name") == name]
        if len(matches) != 1 or installed is None or installed.get("o") != name:
            fail(f"{service}: {name} APK origin or Scout inventory mismatch")
        package = matches[0]
        prefix = f"pkg:apk/alpine/{name}@{installed['V']}?"
        if package.get("version") != installed["V"] or not package["purl"].startswith(prefix):
            fail(f"{service}: {name} PURL/version differs from APK database")
        qualifiers = parse_qs(package["purl"][len(prefix):], strict_parsing=True)
        if any(qualifiers.get(key) != [expected] for key, expected in
               (("arch", "x86_64"), ("os_name", "alpine"), ("os_version", "3.24"))):
            fail(f"{service}: {name} PURL distribution/architecture mismatch")


def protected_evidence(finding, identity, context):
    """Hash the inspected claim, not a user-supplied evidence filename or digest."""
    advisory = finding_id(finding)
    package = ("musl" if advisory in sarif.PUBLIC_ADVISORIES else PROTECTED_FINDINGS.get(finding["cve"]))
    if package is None:
        return None
    if (finding["service"] == "migrations" or not identity.get("filesystemInspected")
            or any(finding[key] != identity.get(key) for key in
                   ("service", "manifestDigest", "configDigest"))):
        fail("protected finding lacks Alpine filesystem inspection")
    if (not SHA.fullmatch(identity.get("filesystemSha256", ""))
            or not SHA.fullmatch(identity.get("apkDatabaseSha256", ""))):
        fail("protected finding lacks filesystem/APK evidence digest")
    claim = {"context": {key: context[key] for key in
                          ("sourceSha", "approvedWorkflowBlob", "runId", "runAttempt", "artifactId")},
             "finding": {key: finding[key] for key in
                         ("service", "cve", "purl", "packageName", "installedVersion",
                          "manifestDigest", "configDigest")},
             "filesystemSha256": identity["filesystemSha256"],
             "apkDatabaseSha256": identity["apkDatabaseSha256"],
             "alpineRelease": identity["alpineRelease"],
             "architecture": identity["architecture"]}
    if advisory in sarif.PUBLIC_ADVISORIES:
        claim["publicAdvisory"] = {"id": advisory, **sarif.PUBLIC_ADVISORIES[advisory]}
    if package == "sqlite":
        sqlite_libraries = identity.get("apkPackages", {}).get("sqlite-libs")
        if (finding["packageName"] != "sqlite" or not identity.get("sqliteInspectionComplete")
                or sqlite_libraries is None or sqlite_libraries.get("o") != "sqlite"
                or sqlite_libraries.get("V") != finding["installedVersion"]
                or not isinstance(identity.get("sqliteCliCandidates"), list)
                or not isinstance(identity.get("sqliteReverseDependencies"), list)):
            fail("SQLite finding lacks complete matching CLI/library inspection")
        claim["inspection"] = {
            "cliCandidates": identity["sqliteCliCandidates"],
            "cliPaths": identity["sqliteCliPaths"],
            "cliPackage": identity["apkPackages"].get("sqlite"),
            "libraries": sqlite_libraries,
            "reverseDependencies": identity["sqliteReverseDependencies"],
            "danglingLinkCount": identity["danglingLinkCount"],
        }
    else:
        installed = identity.get("apkPackages", {}).get(package)
        binary = identity.get("binaryEvidence", {}).get(package)
        proof = identity.get("packageProof", {}).get("packages", {}).get(package)
        if (finding["packageName"] != package or installed is None or binary is None
                or proof is None or installed.get("V") != finding["installedVersion"]
                or proof.get("version") != finding["installedVersion"]
                or proof.get("binarySha256") != binary.get("sha256")
                or proof.get("signatureVerified") is not True
                or not SHA.fullmatch(proof.get("apkSha256", ""))):
            fail(f"{package}: signed package evidence does not match Scout finding")
        claim["inspection"] = {"package": installed, "binary": binary,
                               "signedApk": proof,
                               "verificationHelper": identity["packageProof"]["helper"],
                               "verificationKeys": identity["packageProof"]["keySha256"]}
    return hashlib.sha256(json.dumps(claim, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def finding_id(finding):
    """Keep the CVE disposition contract unchanged; no implicit CVE alias."""
    value = finding.get("advisoryId")
    if value is not None:
        if (type(value) is not str or value not in sarif.PUBLIC_ADVISORIES
                or "cve" not in finding or finding["cve"] is not None
                or finding.get("advisoryNamespace") != sarif.PUBLIC_ADVISORIES[value]["namespace"]
                or finding.get("aliases") != sarif.PUBLIC_ADVISORIES[value]["aliases"]):
            fail("public advisory identity mismatch")
        return value
    cve = finding.get("cve")
    if type(cve) is not str or not sarif.CVE.fullmatch(cve) or len(cve) > sarif.MAX_ID:
        fail("CVE identity mismatch")
    return cve


def collect(root, context, transfer, diagnostic_path=None):
    reports = {}
    flagged = {}
    sarif_errors = []
    diagnostics = []
    for service in SERVICES:
        sbom = load(root / f"scout-{service}.sbom.json")
        identity = load(root / f"identity-{service}.json")
        validate_directed(identity)
        item = transfer["images"][service]
        if identity["manifestDigest"] != item["manifestDigest"] or identity["tarSha256"] != item["tarSha256"]:
            fail(f"{service}: OCI identity mismatch")
        if not isinstance(identity.get("sqliteCliPaths"), list):
            fail(f"{service}: final filesystem inspection missing")
        if identity.get("filesystemInspected") is not True:
            fail(f"{service}: expanded final filesystem inspection missing")
        if service != "migrations":
            proof = identity.get("packageProof", {}).get("packages", {})
            for name in ("musl", "busybox"):
                expected = identity.get("binaryEvidence", {}).get(name, {}).get("sha256")
                item_proof = proof.get(name, {})
                if (identity.get("alpineRelease", "")[:5] != "3.24."
                        or identity.get("architecture") != "x86_64"
                        or not re.fullmatch(r"[a-f0-9]{64}", expected or "")
                        or item_proof.get("binarySha256") != expected
                        or item_proof.get("signatureVerified") is not True):
                    fail(f"{service}: signed {name} binary proof missing")
            if not isinstance(identity.get("sqliteCliCandidates"), list):
                fail(f"{service}: SQLite CLI inspection missing")
        if sbom.get("source", {}).get("image", {}).get("digest") != identity["manifestDigest"] or sbom["source"]["image"].get("manifest", {}).get("config", {}).get("digest") != identity["configDigest"]:
            fail(f"{service}: Scout SBOM identity mismatch")
        packages = sbom.get("artifacts")
        if not isinstance(packages, list) or len(packages) < 10:
            fail(f"{service}: empty Scout inventory")
        if any(not isinstance(p, dict) or any(not isinstance(p.get(k), str) or not p[k] for k in ("type", "name", "version", "purl")) for p in packages):
            fail(f"{service}: incomplete Scout package")
        if service == "migrations":
            if not any(p.get("type") == "deb" for p in packages):
                fail("migrations: OS inventory missing")
        elif not any(p.get("type") == "apk" and p.get("name") == "musl" for p in packages):
            fail(f"{service}: Alpine inventory missing")
        if service != "migrations":
            check_alpine_sbom(service, identity, packages)
        package_by_purl = {p.get("purl"): p for p in packages if isinstance(p, dict) and p.get("purl")}
        if len(package_by_purl) != len(packages):
            fail(f"{service}: duplicate package PURL")
        try:
            document = sarif.load(root / f"scout-{service}.sarif.json", service, identity)
            rules_by_id, results = sarif.parse(document, service, identity, package_by_purl, diagnostics)
        except sarif.Rejected as rejected:
            # Keep diagnostic-only bounded public records, never an approvable report.
            sarif_errors.extend(rejected.services)
            for item in rejected.services:
                if not any(item is saved for saved in diagnostics):
                    diagnostics.append(item)
            if diagnostic_path is not None:
                try:
                    sarif.write_diagnostic(diagnostic_path, diagnostics)
                except (OSError, ValueError):
                    fail("sanitized SARIF diagnostic could not be stored")
            continue
        findings = []
        for result in results:
            cve = result.get("ruleId")
            rule = rules_by_id.get(cve)
            if not sarif.supported_id(cve) or not rule:
                fail(f"{service}: invalid SARIF rule")
            severity = rule.get("properties", {}).get("cvssV3_severity")
            if severity not in SEVERITIES:
                fail(f"{service}: severity missing or unknown")
            purls = rule.get("properties", {}).get("purls")
            if not isinstance(purls, list) or not purls or any(purl not in package_by_purl for purl in purls):
                fail(f"{service}: affected package absent from inventory")
            for purl in purls:
                package = package_by_purl[purl]
                finding = {"service": service, "cve": cve, "purl": purl, "packageName": package.get("name"), "installedVersion": package.get("version"), "severity": severity, "fixedVersion": rule.get("properties", {}).get("fixed_version"), "manifestDigest": identity["manifestDigest"], "configDigest": identity["configDigest"], "sqliteCliPaths": identity["sqliteCliPaths"], "sqliteCliCandidates": identity.get("sqliteCliCandidates", []), "sqlitePackageInstalled": identity.get("apkPackages", {}).get("sqlite") is not None, "sqliteInspectionComplete": identity.get("sqliteInspectionComplete") is True}
                if cve in sarif.PUBLIC_ADVISORIES:
                    finding.update(cve=None, advisoryId=cve, advisoryNamespace="OVE", aliases=[],
                                   supplierAdvisory=sarif.PUBLIC_ADVISORIES[cve]["supplierAdvisory"])
                evidence_hash = protected_evidence(finding, identity, context)
                if evidence_hash is not None:
                    finding["evidenceSha256"] = evidence_hash
                findings.append(finding)
                if severity in {"HIGH", "CRITICAL", "UNSPECIFIED"}:
                    key = (service, cve, purl)
                    if key in flagged:
                        fail("duplicate flagged finding")
                    flagged[key] = finding
        reports[service] = {"identity": identity, "packageCount": len(packages), "packages": [{k: p.get(k) for k in ("type", "name", "version", "purl")} for p in packages], "findings": findings}
    if sarif_errors:
        if diagnostic_path is not None:
            sarif.write_diagnostic(diagnostic_path, diagnostics)
        raise sarif.Rejected(sarif_errors)
    return reports, flagged


def review(flagged, context, transfer, event):
    data = event.get("inputs", {}).get("dispositions", "")
    if not data:
        if flagged:
            fail(f"{len(flagged)} HIGH/CRITICAL/UNSPECIFIED findings require explicit owner dispositions")
        return []
    if os.environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch" or os.environ.get("GITHUB_ACTOR") != "uaikauaa" or os.environ.get("GITHUB_REF") != "refs/heads/main":
        fail("dispositions require owner dispatch on trusted main")
    decisions = json.loads(data)
    if not isinstance(decisions, dict) or not isinstance(decisions.get("decisions"), list):
        fail("disposition document malformed")
    for field in ("sourceSha", "approvedWorkflowBlob", "runId", "runAttempt", "artifactId"):
        if decisions.get(field) != context[field]:
            fail(f"disposition {field} mismatch")
    if decisions.get("reviewer") != os.environ["GITHUB_ACTOR"]:
        fail("disposition reviewer mismatch")
    accepted = {}
    for item in decisions["decisions"]:
        if not isinstance(item, dict):
            fail("disposition item invalid")
        advisory = finding_id(item)
        key = (item.get("service"), advisory, item.get("purl"))
        finding = flagged.get(key)
        if not finding or key in accepted:
            fail("unexpected or duplicate disposition")
        if item.get("manifestDigest") != finding["manifestDigest"] or item.get("configDigest") != finding["configDigest"]:
            fail("disposition digest mismatch")
        if item.get("packageName") != finding["packageName"] or item.get("installedVersion") != finding["installedVersion"]:
            fail("disposition package/version mismatch")
        if advisory in sarif.PUBLIC_ADVISORIES:
            public = sarif.PUBLIC_ADVISORIES[advisory]
            if (item.get("supplierAdvisory") != public["supplierAdvisory"]
                    or item.get("evidenceSha256") != finding.get("evidenceSha256")):
                fail("public advisory lacks exact supplier/protected evidence")
            if (item.get("status") == "FIXED"
                    and finding["installedVersion"] != public["verifiedFixedVersion"]):
                fail("public advisory fix not verified for this package version")
        if (item["cve"] == "CVE-2026-119586" and item.get("status") == "NOT_AFFECTED"
                and (not finding.get("sqliteInspectionComplete")
                     or finding["sqliteCliPaths"] or finding["sqliteCliCandidates"]
                     or finding["sqlitePackageInstalled"])):
            fail("SQLite CLI/package present or inspection incomplete; NOT_AFFECTED forbidden")
        if item.get("status") not in ("FIXED", "NOT_AFFECTED") or len(item.get("reason", "")) < 20:
            fail("disposition status/reason invalid")
        url = urlparse(item.get("supplierAdvisory", ""))
        evidence_hash = item.get("evidenceSha256", "")
        if url.scheme != "https" or not url.hostname or not SHA.fullmatch(evidence_hash) or evidence_hash == "0" * 64:
            fail("disposition evidence invalid")
        if item["cve"] in PROTECTED_FINDINGS and evidence_hash != finding.get("evidenceSha256"):
            fail("disposition evidence differs from protected inspection")
        external_hash = item.get("externalEvidenceSha256")
        if external_hash is not None and (not SHA.fullmatch(external_hash) or external_hash == "0" * 64):
            fail("external evidence digest invalid")
        if item["cve"] in KNOWN_ADVISORIES and item["supplierAdvisory"] != KNOWN_ADVISORIES[item["cve"]]:
            fail("known CVE advisory mismatch")
        accepted[key] = item
    if set(accepted) != set(flagged):
        fail("one or more flagged findings lack disposition")
    return list(accepted.values())


if __name__ == "__main__":
    root = Path(sys.argv[1]); context = load(sys.argv[2]); transfer = load(root / "transfer-manifest.json")
    event = load(os.environ["GITHUB_EVENT_PATH"])
    reports, flagged = collect(root, context, transfer, Path(sys.argv[3]).with_name("scout-diagnostic.json"))
    output = {"context": context, "scanner": "Docker Scout 1.29.0", "reports": reports, "dispositions": [], "reviewActor": None}
    write_report(sys.argv[3], output)
    dispositions = review(flagged, context, transfer, event)
    output["dispositions"] = dispositions
    output["reviewActor"] = os.environ.get("GITHUB_ACTOR") if dispositions else None
    write_report(sys.argv[3], output)
