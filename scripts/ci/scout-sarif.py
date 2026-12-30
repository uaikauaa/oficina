#!/usr/bin/env python3
"""Fail-closed Scout SARIF subset and bounded, content-free rejection evidence."""
import hashlib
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
SERVICES = ("backend", "frontend", "migrations")
CVE = re.compile(r"CVE-[0-9]{4}-[0-9]+\Z", re.ASCII)
PUBLIC_ID = re.compile(r"(?:CVE-[0-9]{4}-[0-9]+|GHSA-[23456789cfghjmpqrvwx]{4}-[23456789cfghjmpqrvwx]{4}-[23456789cfghjmpqrvwx]{4}|ALPINE-[0-9]+)\Z", re.ASCII)
SHA = re.compile(r"[a-f0-9]{64}\Z", re.ASCII)
DIGEST = re.compile(r"sha256:[a-f0-9]{64}\Z", re.ASCII)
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
        if len(value) <= MAX_ID and PUBLIC_ID.fullmatch(value):
            result["publicId"] = value
    return result


class Evidence:
    def __init__(self, service, identity):
        if service not in SERVICES:
            raise ValueError("invalid diagnostic service")
        self.data = {"service": service,
                     **{key: identity.get(key) if type(identity.get(key)) is str and DIGEST.fullmatch(identity[key]) else None
                        for key in ("manifestDigest", "configDigest")},
                     "ruleCount": None, "resultCount": None, "errors": [], "truncated": False}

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
                  "TOO_LONG" if len(value) > MAX_ID else "NOT_CVE" if not CVE.fullmatch(value) else None)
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


def parse(document, service, identity, inventory):
    evidence = Evidence(service, identity)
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
        if type(purls) is not list or not purls or len(purls) > 1_000 or any(type(p) is not str for p in purls):
            evidence.add("RULE_PURLS_INVALID", value, rule=index)
        elif any(p not in inventory for p in purls):
            evidence.add("RULE_PURL_NOT_IN_INVENTORY", value, rule=index)
    # Diagnostic presence only; never use non-CVE identifiers to create findings.
    descriptor_ids = {rule["id"] for rule in rules if type(rule) is dict and
                      type(rule.get("id")) is str and len(rule["id"]) <= MAX_ID}
    for index, result in enumerate(results):
        if type(result) is not dict:
            evidence.add("RESULT_NOT_OBJECT", result=index)
            continue
        value = result.get("ruleId", MISSING)
        matching = value in descriptor_ids if type(value) is str else None
        if not evidence.check_id(value, "RESULT", result=index, matching=matching):
            continue
        if value not in by_id:
            evidence.add("RESULT_RULE_MISSING", value, result=index, matching=False)
        if "rule" in result:
            evidence.add("RESULT_REFERENCE_UNSUPPORTED", value, result=index, matching=matching)
        if "ruleIndex" in result and (type(result["ruleIndex"]) is not int or
                                     result["ruleIndex"] != rule_indexes.get(value)):
            evidence.add("RESULT_INDEX_INVALID", value, result=index, matching=matching)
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
    require(type(diagnostic["schemaVersion"]) is int and diagnostic["schemaVersion"] == 1)
    require(diagnostic["kind"] == "incomplete_sarif_diagnostic" and diagnostic["auditComplete"] is False and diagnostic["dispositionsEvaluated"] is False)
    services = diagnostic["services"]
    require(type(services) is list and 1 <= len(services) <= 3)
    seen = set()
    for service in services:
        require(type(service) is dict and set(service) == {"service", "manifestDigest", "configDigest", "ruleCount", "resultCount", "errors", "truncated"})
        require(type(service["service"]) is str and service["service"] in SERVICES and service["service"] not in seen)
        seen.add(service["service"])
        for key in ("manifestDigest", "configDigest"):
            require(service[key] is None or (type(service[key]) is str and DIGEST.fullmatch(service[key])))
        require(integer(service["ruleCount"]) and integer(service["resultCount"]) and type(service["truncated"]) is bool)
        require(type(service["errors"]) is list and 1 <= len(service["errors"]) <= MAX_ERRORS)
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
                require(type(ident["publicId"]) is str and len(ident["publicId"]) <= MAX_ID and PUBLIC_ID.fullmatch(ident["publicId"]))
                require(ident["length"] == len(ident["publicId"]) and ident["sha256"] == hashlib.sha256(ident["publicId"].encode()).hexdigest())
    require(len(json.dumps(diagnostic, ensure_ascii=True).encode()) <= MAX_DIAGNOSTIC)


def write_diagnostic(path, services):
    diagnostic = {"schemaVersion": 1, "kind": "incomplete_sarif_diagnostic", "auditComplete": False,
                  "dispositionsEvaluated": False, "services": services}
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
