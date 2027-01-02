#!/usr/bin/env python3
"""Fail-closed Scout SARIF subset and bounded, content-free rejection evidence."""
import hashlib
import copy
import json
import os
from pathlib import Path
import re
import tempfile

MAX_BYTES = 16_000_000
MAX_RULES = 10_000
MAX_RESULTS = 100_000
MAX_ID = 128
MAX_DEPTH = 64
MAX_ERRORS = 16
MAX_DIAGNOSTIC = 32_768
MAX_RETAINED = 64
MAX_RETAINED_PURLS = 4
SERVICES = ("backend", "frontend", "migrations")
CVE = re.compile(r"CVE-[0-9]{4}-[0-9]+\Z", re.ASCII)
PUBLIC_ID = re.compile(r"(?:CVE-[0-9]{4}-[0-9]+|GHSA-[23456789cfghjmpqrvwx]{4}-[23456789cfghjmpqrvwx]{4}-[23456789cfghjmpqrvwx]{4}|ALPINE-[0-9]+)\Z", re.ASCII)
SHA = re.compile(r"[a-f0-9]{64}\Z", re.ASCII)
DIGEST = re.compile(r"sha256:[a-f0-9]{64}\Z", re.ASCII)
# Exact public advisory, independently present in Alpine 3.24 SecDB and the
# musl maintainer's disclosure. This is not permission to accept arbitrary OVEs.
PUBLIC_ADVISORIES = {
    "OVE-20261229-0001": {
        "namespace": "OVE", "aliases": [], "package": "musl",
        "verifiedFixedVersion": "1.2.6-r5",
        "supplierAdvisory": "https://www.openwall.com/lists/oss-security/2026/12/30/3",
        "distributionAdvisory": "https://secdb.alpinelinux.org/v3.24/main.json",
    },
}


def supported_id(value):
    return type(value) is str and len(value) <= MAX_ID and (CVE.fullmatch(value) or value in PUBLIC_ADVISORIES)


def public_id(value):
    return type(value) is str and len(value) <= MAX_ID and (PUBLIC_ID.fullmatch(value) or value in PUBLIC_ADVISORIES)


def valid_purl(value):
    # Strictly bounded textual PURL envelope, in addition to exact SBOM membership.
    # This is not a substitute for matching the signed Alpine inventory.
    if type(value) is not str or len(value) > 2048:
        return False
    # PURL versions are optional in the core specification. The APK proof
    # separately requires the exact installed version for Alpine musl.
    return re.fullmatch(
        r"pkg:[a-z][a-z0-9.+-]*/(?:[A-Za-z0-9._~+/=:@?&#-]|%[0-9A-Fa-f]{2})+",
        value, re.ASCII,
    ) is not None and not re.split(r"[?#]", value, maxsplit=1)[0].endswith(("/", "@"))


SEVERITIES = {"CRITICAL", "HIGH", "MEDIUM", "LOW", "UNSPECIFIED"}
CODES = {
    "SARIF_UNREADABLE", "SARIF_TOO_LARGE", "SARIF_TOO_COMPLEX", "SARIF_MALFORMED_JSON", "SARIF_ROOT_INVALID",
    "SARIF_VERSION_UNSUPPORTED", "SARIF_RUNS_INVALID", "SARIF_TOOL_INVALID",
    "SARIF_RULES_INVALID", "SARIF_RESULTS_INVALID", "SARIF_COLLECTION_TOO_LARGE",
    "RULE_NOT_OBJECT", "RESULT_NOT_OBJECT", "RULE_ID_MISSING", "RESULT_ID_MISSING",
    "RULE_ID_NULL", "RESULT_ID_NULL", "RULE_ID_TYPE", "RESULT_ID_TYPE",
    "RULE_ID_EMPTY", "RESULT_ID_EMPTY", "RULE_ID_TOO_LONG", "RESULT_ID_TOO_LONG",
    "RULE_ID_NOT_CVE", "RESULT_ID_NOT_CVE", "RULE_DUPLICATE", "RESULT_RULE_MISSING",
    "RULE_PROPERTIES_INVALID", "RULE_SEVERITY_INVALID", "RULE_PURLS_INVALID",
    "RULE_PURL_NOT_IN_INVENTORY", "RESULT_REFERENCE_UNSUPPORTED", "RESULT_INDEX_INVALID",
    "RULE_ADVISORY_PACKAGE_INVALID", "RULE_ALIAS_UNVERIFIED", "RULE_FIXED_VERSION_INVALID",
    "RULE_ADVISORY_RESULT_MISSING", "RESULT_DUPLICATE",
}
MISSING = object()


class Rejected(SystemExit):
    def __init__(self, services):
        self.services = services
        super().__init__("SARIF collection rejected; incomplete sanitized diagnostic required")


def identifier(value):
    kind = ("missing" if value is MISSING else "null" if value is None else
            "boolean" if type(value) is bool else "integer" if type(value) is int else
            "number" if type(value) is float else "string" if type(value) is str else
            "array" if type(value) is list else "object")
    result = {"type": kind, "length": None, "sha256": None, "publicId": None}
    if type(value) is str:
        result["length"] = len(value)
        result["sha256"] = hashlib.sha256(value.encode("utf-8", errors="surrogatepass")).hexdigest()
        if public_id(value):
            result["publicId"] = value
    return result


class Evidence:
    def __init__(self, service, identity):
        if service not in SERVICES:
            raise ValueError("invalid diagnostic service")
        self.data = {"service": service,
                     **{key: identity.get(key) if type(identity.get(key)) is str and DIGEST.fullmatch(identity[key]) else None
                        for key in ("manifestDigest", "configDigest")},
                     "ruleCount": None, "resultCount": None, "errors": [], "truncated": False,
                     "retainedResults": [], "retainedResultsTruncated": False}

    def add(self, code, value=MISSING, *, rule=None, result=None, matching=None):
        if len(self.data["errors"]) == MAX_ERRORS:
            self.data["truncated"] = True
            return
        self.data["errors"].append({"code": code, "ruleIndex": rule, "resultIndex": result,
                                    "identifier": identifier(value), "matchingRulePresent": matching})

    def stop(self, code):
        self.add(code)
        raise Rejected([self.data])

    def check_id(self, value, prefix, **position):
        suffix = ("MISSING" if value is MISSING else "NULL" if value is None else
                  "TYPE" if type(value) is not str else "EMPTY" if not value else
                  "TOO_LONG" if len(value) > MAX_ID else "NOT_CVE" if not supported_id(value) else None)
        if suffix:
            self.add(prefix + "_ID_" + suffix, value, **position)
            return False
        return True


def load(path, service, identity):
    evidence = Evidence(service, identity)
    try:
        with Path(path).open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
    except OSError:
        evidence.stop("SARIF_UNREADABLE")
    if len(raw) > MAX_BYTES:
        evidence.stop("SARIF_TOO_LARGE")
    # Bound nesting before invoking the JSON decoder, independently of the
    # interpreter's recursion limit. Brackets inside escaped strings do not count.
    depth, quoted, escaped = 0, False, False
    for byte in raw:
        if quoted:
            if escaped:
                escaped = False
            elif byte == 92:
                escaped = True
            elif byte == 34:
                quoted = False
        elif byte == 34:
            quoted = True
        elif byte in (91, 123):
            depth += 1
            if depth > MAX_DEPTH:
                evidence.stop("SARIF_TOO_COMPLEX")
        elif byte in (93, 125):
            depth -= 1

    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate JSON member")
            result[key] = value
        return result

    def constant(_):
        raise ValueError("non-JSON numeric constant")

    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=constant)
    except (ValueError, UnicodeError, RecursionError):
        evidence.stop("SARIF_MALFORMED_JSON")


def parse(document, service, identity, inventory, diagnostics=None):
    evidence = Evidence(service, identity)
    if diagnostics is not None:
        diagnostics.append(evidence.data)
    if type(document) is not dict:
        evidence.stop("SARIF_ROOT_INVALID")
    if document.get("version") != "2.1.0":
        evidence.stop("SARIF_VERSION_UNSUPPORTED")
    runs = document.get("runs")
    if type(runs) is not list or len(runs) != 1 or type(runs[0]) is not dict:
        evidence.stop("SARIF_RUNS_INVALID")
    tool = runs[0].get("tool")
    if type(tool) is not dict or type(tool.get("driver")) is not dict:
        evidence.stop("SARIF_TOOL_INVALID")
    rules, results = tool["driver"].get("rules"), runs[0].get("results")
    if type(rules) is not list:
        evidence.stop("SARIF_RULES_INVALID")
    evidence.data["ruleCount"] = len(rules)
    if type(results) is not list:
        evidence.stop("SARIF_RESULTS_INVALID")
    evidence.data["resultCount"] = len(results)
    if len(rules) > MAX_RULES or len(results) > MAX_RESULTS:
        evidence.stop("SARIF_COLLECTION_TOO_LARGE")
    by_id, rule_indexes, seen_ids = {}, {}, set()
    for index, rule in enumerate(rules):
        if type(rule) is not dict:
            evidence.add("RULE_NOT_OBJECT", rule=index)
            continue
        value = rule.get("id", MISSING)
        if type(value) is str and len(value) <= MAX_ID:
            if value in seen_ids:
                evidence.add("RULE_DUPLICATE", value, rule=index)
            seen_ids.add(value)
        if not evidence.check_id(value, "RULE", rule=index):
            continue
        by_id[value], rule_indexes[value] = rule, index
        properties = rule.get("properties")
        if type(properties) is not dict:
            evidence.add("RULE_PROPERTIES_INVALID", value, rule=index)
            continue
        severity = properties.get("cvssV3_severity")
        if type(severity) is not str or severity not in SEVERITIES:
            evidence.add("RULE_SEVERITY_INVALID", value, rule=index)
        purls = properties.get("purls")
        if type(purls) is not list or not purls or len(purls) > 1_000 or any(not valid_purl(p) for p in purls):
            evidence.add("RULE_PURLS_INVALID", value, rule=index)
        elif any(p not in inventory for p in purls):
            evidence.add("RULE_PURL_NOT_IN_INVENTORY", value, rule=index)
        if value in PUBLIC_ADVISORIES:
            # Never infer aliases from SARIF. A future public alias requires an
            # independently reviewed catalog change, not scanner-supplied text.
            if properties.get("aliases", []) != []:
                evidence.add("RULE_ALIAS_UNVERIFIED", value, rule=index)
            fixed = properties.get("fixed_version")
            if fixed is not None and (type(fixed) is not str or not re.fullmatch(r"[0-9][0-9A-Za-z.+:~_-]{0,63}", fixed, re.ASCII)):
                evidence.add("RULE_FIXED_VERSION_INVALID", value, rule=index)
            if (service == "migrations" or type(purls) is not list or not purls
                    or any(type(p) is not str or p not in inventory or
                           inventory[p].get("type") != "apk" or inventory[p].get("name") != "musl"
                           for p in purls)):
                evidence.add("RULE_ADVISORY_PACKAGE_INVALID", value, rule=index)
    # Presence does not confer acceptance on unrecognized identifiers.
    descriptor_ids = {rule["id"] for rule in rules if type(rule) is dict and
                      type(rule.get("id")) is str and len(rule["id"]) <= MAX_ID}
    seen_results = set()
    duplicate_results = set()
    for index, result in enumerate(results):
        if type(result) is not dict:
            evidence.add("RESULT_NOT_OBJECT", result=index)
            continue
        value = result.get("ruleId", MISSING)
        matching = value in descriptor_ids if type(value) is str else None
        if type(value) is str and len(value) <= MAX_ID:
            if value in seen_results:
                duplicate_results.add(value)
                evidence.add("RESULT_DUPLICATE", value, result=index, matching=matching)
            seen_results.add(value)
        if not evidence.check_id(value, "RESULT", result=index, matching=matching):
            continue
        if value not in by_id:
            evidence.add("RESULT_RULE_MISSING", value, result=index, matching=False)
        if "rule" in result:
            evidence.add("RESULT_REFERENCE_UNSUPPORTED", value, result=index, matching=matching)
        if "ruleIndex" in result and (type(result["ruleIndex"]) is not int or
                                     result["ruleIndex"] != rule_indexes.get(value)):
            evidence.add("RESULT_INDEX_INVALID", value, result=index, matching=matching)
    for advisory in PUBLIC_ADVISORIES:
        if advisory in by_id and advisory not in seen_results:
            evidence.add("RULE_ADVISORY_RESULT_MISSING", advisory, rule=rule_indexes[advisory])
    # Diagnostic-only retention: public IDs, enum severity and PURL hashes. No
    # package text, arbitrary properties, aliases, paths or unrecognized IDs.
    # Exclude every ambiguous/invalid rule or result, including duplicates whose
    # second occurrence was beyond the bounded error list.
    counts = {}
    for rule in rules:
        value = rule.get("id") if type(rule) is dict else None
        if type(value) is str and len(value) <= MAX_ID:
            counts[value] = counts.get(value, 0) + 1
    for index, result in enumerate(results):
        if type(result) is not dict:
            continue
        value = result.get("ruleId")
        if not supported_id(value) or counts.get(value) != 1 or value in duplicate_results:
            continue
        rule = by_id[value]
        props = rule.get("properties")
        if (type(props) is not dict or type(props.get("cvssV3_severity")) is not str
                or props["cvssV3_severity"] not in SEVERITIES or "rule" in result
                or ("ruleIndex" in result and (type(result["ruleIndex"]) is not int
                                               or result["ruleIndex"] != rule_indexes[value]))):
            continue
        purls = props.get("purls")
        if (type(purls) is not list or not purls or len(purls) > 1000
                or any(not valid_purl(p) or p not in inventory for p in purls)):
            continue
        if value in PUBLIC_ADVISORIES and (props.get("aliases", []) != [] or service == "migrations"
                or any(inventory[p].get("type") != "apk" or inventory[p].get("name") != "musl" for p in purls)
                or (props.get("fixed_version") is not None and
                    (type(props["fixed_version"]) is not str or not re.fullmatch(r"[0-9][0-9A-Za-z.+:~_-]{0,63}", props["fixed_version"], re.ASCII)))):
            continue
        if len(purls) > MAX_RETAINED_PURLS or len(evidence.data["retainedResults"]) == MAX_RETAINED:
            evidence.data["retainedResultsTruncated"] = True
            continue
        evidence.data["retainedResults"].append({"ruleIndex": rule_indexes[value], "resultIndex": index,
            "identifier": value, "namespace": "CVE" if CVE.fullmatch(value) else PUBLIC_ADVISORIES[value]["namespace"],
            "severity": props["cvssV3_severity"],
            "purlSha256": [hashlib.sha256(p.encode()).hexdigest() for p in purls]})
    if evidence.data["errors"]:
        raise Rejected([evidence.data])
    return by_id, results


def validate(diagnostic):
    def require(condition):
        if not condition:
            raise ValueError("invalid sanitized SARIF diagnostic")

    def integer(value, nullable=True):
        return (nullable and value is None) or (type(value) is int and 0 <= value <= MAX_BYTES)

    require(type(diagnostic) is dict and set(diagnostic) == {"schemaVersion", "kind", "auditComplete", "dispositionsEvaluated", "services"})
    require(type(diagnostic["schemaVersion"]) is int and diagnostic["schemaVersion"] in (1, 2))
    require(diagnostic["kind"] == "incomplete_sarif_diagnostic" and diagnostic["auditComplete"] is False and diagnostic["dispositionsEvaluated"] is False)
    services = diagnostic["services"]
    require(type(services) is list and 1 <= len(services) <= 3)
    seen = set()
    for service in services:
        fields = {"service", "manifestDigest", "configDigest", "ruleCount", "resultCount", "errors", "truncated"}
        if diagnostic["schemaVersion"] == 2:
            fields |= {"retainedResults", "retainedResultsTruncated"}
        require(type(service) is dict and set(service) == fields)
        require(type(service["service"]) is str and service["service"] in SERVICES and service["service"] not in seen)
        seen.add(service["service"])
        for key in ("manifestDigest", "configDigest"):
            require(service[key] is None or (type(service[key]) is str and DIGEST.fullmatch(service[key])))
        require(integer(service["ruleCount"]) and integer(service["resultCount"]) and type(service["truncated"]) is bool)
        require(type(service["errors"]) is list and
                (1 if diagnostic["schemaVersion"] == 1 else 0) <= len(service["errors"]) <= MAX_ERRORS)
        if diagnostic["schemaVersion"] == 2:
            require(type(service["retainedResultsTruncated"]) is bool)
            require(type(service["retainedResults"]) is list and len(service["retainedResults"]) <= MAX_RETAINED)
            retained_ids = set()
            for result in service["retainedResults"]:
                require(type(result) is dict and set(result) == {"ruleIndex", "resultIndex", "identifier", "namespace", "severity", "purlSha256"})
                value = result["identifier"]
                require(supported_id(value) and value not in retained_ids)
                retained_ids.add(value)
                require(result["namespace"] == ("CVE" if CVE.fullmatch(value) else PUBLIC_ADVISORIES[value]["namespace"]))
                require(integer(result["ruleIndex"], False) and integer(result["resultIndex"], False))
                require(type(result["severity"]) is str and result["severity"] in SEVERITIES)
                hashes = result["purlSha256"]
                require(type(hashes) is list and 1 <= len(hashes) <= MAX_RETAINED_PURLS)
                require(all(type(h) is str and SHA.fullmatch(h) for h in hashes))
        for error in service["errors"]:
            require(type(error) is dict and set(error) == {"code", "ruleIndex", "resultIndex", "identifier", "matchingRulePresent"})
            require(type(error["code"]) is str and error["code"] in CODES)
            require(integer(error["ruleIndex"]) and integer(error["resultIndex"]))
            require(error["matchingRulePresent"] is None or type(error["matchingRulePresent"]) is bool)
            ident = error["identifier"]
            require(type(ident) is dict and set(ident) == {"type", "length", "sha256", "publicId"})
            require(type(ident["type"]) is str and ident["type"] in {"missing", "null", "boolean", "integer", "number", "string", "array", "object"})
            if ident["type"] == "string":
                require(integer(ident["length"], nullable=False) and type(ident["sha256"]) is str and SHA.fullmatch(ident["sha256"]))
            else:
                require(ident["length"] is None and ident["sha256"] is None and ident["publicId"] is None)
            if ident["publicId"] is not None:
                require(public_id(ident["publicId"]))
                require(ident["length"] == len(ident["publicId"]) and ident["sha256"] == hashlib.sha256(ident["publicId"].encode()).hexdigest())
    require(any(s["errors"] for s in services))
    require(len(json.dumps(diagnostic, ensure_ascii=True).encode()) <= MAX_DIAGNOSTIC)


def write_diagnostic(path, services):
    diagnostic = {"schemaVersion": 2, "kind": "incomplete_sarif_diagnostic", "auditComplete": False,
                  "dispositionsEvaluated": False, "services": copy.deepcopy(services)}
    # Keep all bounded errors; consume the remaining byte budget with public
    # records. Never silently truncate, change acceptance or mutate live evidence.
    while len(json.dumps(diagnostic, ensure_ascii=True).encode()) + 1 > MAX_DIAGNOSTIC:
        candidates = [s for s in diagnostic["services"] if s["retainedResults"]]
        if not candidates:
            break  # validate still rejects an invalid/oversized diagnostic.
        service = max(candidates, key=lambda s: len(s["retainedResults"]))
        service["retainedResults"].pop()
        service["retainedResultsTruncated"] = True
    validate(diagnostic)
    target = Path(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(diagnostic, stream, ensure_ascii=True, sort_keys=True)
            stream.write("\n")
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
