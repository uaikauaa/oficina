#!/usr/bin/env python3
"""Receive one untrusted encrypted OCI artifact from a completed CI run."""

import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import urllib.parse
import urllib.request
import zipfile

API = "https://api.github.com"
MAX_ZIP = 650_000_000
MAX_FILE = 250_000_000
FILES = {"transfer-manifest.json", "backend.oci.tar.age", "frontend.oci.tar.age", "migrations.oci.tar.age"}
AGE_RECIPIENT_SHA256 = {
    "G20261223": "23812e4edff4156acda42b81f47b1d5a0ccf5e9f97da628ac4772c488363d03e",
}


def fail(message):
    raise SystemExit(message)


def require_age_generation(generation):
    if generation not in ("LEGACY", *AGE_RECIPIENT_SHA256):
        fail("unsupported owner-approved age generation")
    return generation


def request_json(url, token):
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "Authorization": f"Bearer {token}", "X-GitHub-Api-Version": "2022-11-28"})
    with urllib.request.urlopen(req, timeout=30) as response:
        return json.load(response)


def preflight(event, token, repo):
    if (os.environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch" or os.environ.get("GITHUB_REPOSITORY") != repo or repo != "uaikauaa/oficina"
            or os.environ.get("GITHUB_REF") != "refs/heads/main" or os.environ.get("GITHUB_ACTOR") != "uaikauaa"
            or os.environ.get("GITHUB_TRIGGERING_ACTOR") != "uaikauaa"):
        fail("trusted scanner must be manually dispatched from main")
    generation = require_age_generation(event.get("inputs", {}).get("approved_age_generation", "LEGACY"))
    attempt_text = os.environ.get("GITHUB_RUN_ATTEMPT", "")
    if not attempt_text.isascii() or not attempt_text.isdecimal() or int(attempt_text) < 1:
        fail("trusted run attempt invalid")
    repository = request_json(f"{API}/repos/{repo}", token)
    owner = repository.get("owner", {})
    owner_id = owner.get("id")
    actor_id = os.environ.get("GITHUB_ACTOR_ID", "")
    if (repository.get("full_name") != repo or owner.get("login") != "uaikauaa" or not isinstance(owner_id, int)
            or owner_id < 1 or not actor_id.isascii() or not actor_id.isdecimal() or int(actor_id) != owner_id):
        fail("trusted actor identity invalid")
    trusted_sha = os.environ.get("GITHUB_SHA", "")
    main = request_json(f"{API}/repos/{repo}/branches/main", token)
    if not isinstance(trusted_sha, str) or main.get("commit", {}).get("sha") != trusted_sha:
        fail("trusted checkout is not the current main SHA")
    run_id = event.get("inputs", {}).get("source_run_id", "")
    if not run_id.isdecimal():
        fail("source_run_id must be numeric")
    run = request_json(f"{API}/repos/{repo}/actions/runs/{run_id}", token)
    if (run.get("repository", {}).get("full_name") != repo or run.get("head_repository", {}).get("full_name") != repo
            or run.get("repository", {}).get("id") != repository.get("id") or run.get("head_repository", {}).get("id") != repository.get("id")):
        fail("source repository or fork mismatch")
    if run.get("name") != "Validacao Complementar - Flyway Real e E2E" or run.get("path") != ".github/workflows/validation.yml":
        fail("source workflow identity mismatch")
    workflow = request_json(f"{API}/repos/{repo}/actions/workflows/validation.yml", token)
    if not isinstance(workflow.get("id"), int) or run.get("workflow_id") != workflow["id"]:
        fail("source workflow ID mismatch")
    for field in ("actor", "triggering_actor"):
        identity = run.get(field, {})
        if identity.get("login") != "uaikauaa" or identity.get("id") != owner_id:
            fail(f"source {field} identity invalid")
    if run.get("status") != "completed" or run.get("conclusion") != "success":
        fail("source workflow is not successful")
    run_id, attempt = run.get("id"), run.get("run_attempt")
    if not isinstance(run_id, int) or not isinstance(attempt, int) or attempt < 1:
        fail("invalid run identity")
    approved_attempt = event.get("inputs", {}).get("approved_source_attempt", "")
    if not isinstance(approved_attempt, str) or not approved_attempt.isascii() or not approved_attempt.isdecimal() or int(approved_attempt) != attempt:
        fail("source attempt differs from owner-approved attempt")
    jobs = request_json(f"{API}/repos/{repo}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100", token)
    required_jobs = {"Imagens backend/frontend, Trivy, SBOM e segredos", "Flyway real em PostgreSQL descartavel", "Playwright - fluxos com API mockada"}
    actual_jobs = jobs.get("jobs")
    if (not isinstance(actual_jobs, list) or jobs.get("total_count") != len(required_jobs) or len(actual_jobs) != len(required_jobs)
            or {job.get("name") for job in actual_jobs} != required_jobs
            or any(job.get("conclusion") != "success" or job.get("run_id") != run_id or job.get("run_attempt") != attempt for job in actual_jobs)):
        fail("source run attempt has missing, skipped or failed jobs")
    if run.get("event") == "pull_request":
        prs = run.get("pull_requests") or []
        if len(prs) != 1 or not isinstance(prs[0].get("number"), int):
            fail("source PR identity unavailable")
        pr = request_json(f"{API}/repos/{repo}/pulls/{prs[0]['number']}", token)
        if pr.get("state") != "open" or pr.get("head", {}).get("repo", {}).get("full_name") != repo:
            fail("source PR is closed or from a fork")
        source_sha = pr.get("head", {}).get("sha")
        if source_sha != prs[0].get("head", {}).get("sha") or source_sha != run.get("head_sha"):
            fail("source run does not match current PR head")
    elif run.get("event") == "push" and run.get("head_branch") == "main":
        source_sha = run.get("head_sha")
        if source_sha != main.get("commit", {}).get("sha"):
            fail("source run is not the current main head")
    else:
        fail("source event/ref not authorized")
    if not isinstance(source_sha, str) or len(source_sha) != 40 or any(c not in "0123456789abcdef" for c in source_sha):
        fail("invalid source SHA")
    if event.get("inputs", {}).get("approved_source_sha") != source_sha:
        fail("source SHA differs from owner-approved commit")
    approved_blob = event.get("inputs", {}).get("approved_validation_blob", "")
    if not isinstance(approved_blob, str) or len(approved_blob) != 40 or any(c not in "0123456789abcdef" for c in approved_blob):
        fail("owner-approved workflow blob missing")
    workflow_file = request_json(f"{API}/repos/{repo}/contents/.github/workflows/validation.yml?ref={source_sha}", token)
    if workflow_file.get("sha") != approved_blob:
        fail("source workflow differs from owner-approved blob")
    name = f"scout-oci-{run_id}-{attempt}-{source_sha}"
    listing = request_json(f"{API}/repos/{repo}/actions/runs/{run_id}/artifacts?per_page=100", token)
    matches = [a for a in listing.get("artifacts", []) if a.get("name") == name and not a.get("expired")]
    if len(matches) != 1 or not isinstance(matches[0].get("id"), int) or matches[0].get("size_in_bytes", MAX_ZIP + 1) > MAX_ZIP:
        fail("exact encrypted artifact unavailable or too large")
    artifact_run = matches[0].get("workflow_run", {})
    if (artifact_run.get("id") != run_id or artifact_run.get("repository_id") != repository["id"]
            or artifact_run.get("head_repository_id") != repository["id"] or artifact_run.get("head_sha") != source_sha):
        fail("artifact source identity mismatch")
    return {"repository": repo, "sourceSha": source_sha, "approvedWorkflowBlob": approved_blob,
            "runId": run_id, "runAttempt": attempt, "artifactId": matches[0]["id"], "artifactName": name,
            "event": run["event"], "ageGeneration": generation,
            "ageRecipientSha256": AGE_RECIPIENT_SHA256.get(generation)}


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlparse(newurl)
        host = parsed.hostname or ""
        if parsed.scheme != "https" or not (host.endswith(".githubusercontent.com") or host.endswith(".blob.core.windows.net")):
            fail("artifact redirect host not allowed")
        clean = urllib.request.Request(newurl, headers={"Accept": "application/octet-stream"})
        return clean


def download_and_extract(context, token, destination):
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    if preflight(event, token, context["repository"]) != context:
        fail("source run changed before download")
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    req = urllib.request.Request(f"{API}/repos/{context['repository']}/actions/artifacts/{context['artifactId']}/zip", headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
    zip_path = destination / "artifact.zip"
    opener = urllib.request.build_opener(SafeRedirect())
    total = 0
    with opener.open(req, timeout=60) as response, zip_path.open("xb") as output:
        while chunk := response.read(1024 * 1024):
            total += len(chunk)
            if total > MAX_ZIP:
                fail("artifact download exceeds limit")
            output.write(chunk)
    extract_zip(zip_path, destination, context)
    if preflight(event, token, context["repository"]) != context:
        fail("source run changed during download")
    zip_path.unlink()


def extract_zip(zip_path, destination, context):
    with zipfile.ZipFile(zip_path) as archive:
        infos = archive.infolist()
        if len(infos) != len(FILES) or {x.filename for x in infos} != FILES:
            fail("artifact contains missing, duplicate or unexpected paths")
        if sum(x.file_size for x in infos) > MAX_ZIP:
            fail("artifact expanded size exceeds limit")
        for info in infos:
            mode = info.external_attr >> 16
            if (mode and not stat.S_ISREG(mode)) or info.file_size > MAX_FILE or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                fail("artifact entry type, size or compression invalid")
            target = destination / info.filename
            actual = 0
            with archive.open(info) as source, target.open("xb") as output:
                while chunk := source.read(1024 * 1024):
                    actual += len(chunk)
                    if actual > info.file_size or actual > MAX_FILE:
                        fail("artifact entry exceeded declared size")
                    output.write(chunk)
            if actual != info.file_size:
                fail("artifact entry truncated")
    manifest = json.loads((destination / "transfer-manifest.json").read_text())
    for key in ("repository", "sourceSha", "runId", "runAttempt"):
        if manifest.get(key) != context[key]:
            fail(f"transfer manifest {key} mismatch")
    if manifest.get("platform") != "linux/amd64" or set(manifest.get("images", {})) != {"backend", "frontend", "migrations"}:
        fail("transfer manifest platform/services invalid")
    for service in ("backend", "frontend", "migrations"):
        item = manifest["images"][service]
        digest = item.get("manifestDigest", "")
        expected = item.get("cipherSha256", "")
        if not digest.startswith("sha256:") or len(digest) != 71 or len(expected) != 64:
            fail("transfer digest invalid")
        with (destination / f"{service}.oci.tar.age").open("rb") as source:
            actual = hashlib.file_digest(source, "sha256").hexdigest()
        if actual != expected:
            fail("encrypted OCI checksum mismatch")
    generation = require_age_generation(context.get("ageGeneration", "LEGACY"))
    if generation == "LEGACY":
        if "ageGeneration" in manifest or "ageRecipientSha256" in manifest:
            fail("legacy transfer manifest must omit age generation metadata")
    elif manifest.get("ageGeneration") != generation:
        fail("transfer manifest age generation mismatch")
    elif manifest.get("ageRecipientSha256") != AGE_RECIPIENT_SHA256[generation]:
        fail("transfer manifest age recipient checksum mismatch")


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "preflight":
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
        context = preflight(event, os.environ["GH_TOKEN"], os.environ["GITHUB_REPOSITORY"])
        Path(sys.argv[2]).write_text(json.dumps(context, sort_keys=True) + "\n")
    elif mode == "download":
        context = json.loads(Path(sys.argv[2]).read_text())
        download_and_extract(context, os.environ["GH_TOKEN"], Path(sys.argv[3]))
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
            print(f"age_generation={context['ageGeneration']}", file=output)
            if context["ageRecipientSha256"] is not None:
                print(f"age_recipient_sha256={context['ageRecipientSha256']}", file=output)
    elif mode == "test-extract":
        context = json.loads(Path(sys.argv[2]).read_text())
        target = Path(sys.argv[4]); target.mkdir(mode=0o700, parents=True, exist_ok=False)
        extract_zip(Path(sys.argv[3]), target, context)
    else:
        fail("unknown mode")
