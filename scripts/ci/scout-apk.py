#!/usr/bin/env python3
"""Compare final OCI binaries with signed Alpine 3.24 APKs using a pinned helper."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.parse
import urllib.request

HELPER = "alpine:3.24@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf"
CDN = "https://dl-cdn.alpinelinux.org/alpine/v3.24/main/x86_64"
MAX_APK = 5_000_000
PACKAGES = {
    "musl": ("1.2.6-r5", "lib/ld-musl-x86_64.so.1"),
    "busybox": ("1.37.0-r35", "bin/busybox"),
}
MUSL_REVISIONS = {"1.2.6-r3", "1.2.6-r5"}
KEYS = {
    "alpine-devel@lists.alpinelinux.org-4a6a0840.rsa.pub": "9c102bcc376af1498d549b77bdbfa815ae86faa1d2d82f040e616b18ef2df2d4",
    "alpine-devel@lists.alpinelinux.org-5261cecb.rsa.pub": "12f899e55a7691225603d6fb3324940fc51cd7f133e7ead788663c2b7eecb00c",
    "alpine-devel@lists.alpinelinux.org-6165ee59.rsa.pub": "207e4696d3c05f7cb05966aee557307151f1f00217af4143c1bcaf33b8df733f",
}


def fail(message):
    raise ValueError(message)


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class RestrictedRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlparse(newurl)
        if parsed.scheme != "https" or parsed.hostname != "dl-cdn.alpinelinux.org":
            fail("official APK redirect host not allowed")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(package, version, directory):
    filename = f"{package}-{version}.apk"
    url = f"{CDN}/{filename}"
    request = urllib.request.Request(url, headers={"User-Agent": "oficina-scout-apk-verifier/1"})
    target = directory / filename
    opener = urllib.request.build_opener(RestrictedRedirect())
    total = 0
    with opener.open(request, timeout=30) as response, target.open("xb") as output:
        if response.url != url:
            fail("official APK URL changed")
        while block := response.read(1024 * 1024):
            total += len(block)
            if total > MAX_APK:
                fail("official APK exceeds limit")
            output.write(block)
    if total == 0:
        fail("official APK is empty")
    return target


def helper(directory, *args):
    if os.name != "posix":
        fail("Alpine helper requires Linux")
    command = [
        "docker", "run", "--rm", "--pull=never", "--platform", "linux/amd64",
        "--user", f"{os.geteuid()}:{os.getegid()}",
        "--network", "none", "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges", "--read-only",
        "--tmpfs", "/tmp:rw,nosuid,nodev,size=16m",
        "--mount", f"type=bind,src={directory},dst=/proof",
        HELPER, *args,
    ]
    operation = "apk verify" if args[:2] == ("apk", "verify") else (
        "apk extract" if args[:2] == ("apk", "extract") else "helper")
    try:
        return subprocess.run(command, check=True, text=True, capture_output=True, timeout=60).stdout
    except subprocess.TimeoutExpired:
        fail(f"Alpine {operation}: timeout")
    except OSError:
        fail(f"Alpine {operation}: execution failed")
    except subprocess.CalledProcessError as error:
        diagnostic = ((error.stderr or "") + "\n" + (error.stdout or "")).lower()
        if "permission denied" in diagnostic or "operation not permitted" in diagnostic:
            category = "permission denied"
        elif "signature" in diagnostic or "untrusted" in diagnostic or "bad" in diagnostic:
            category = "signature or integrity invalid"
        elif "corrupt" in diagnostic or "truncated" in diagnostic:
            category = "APK corrupted"
        elif "no such file" in diagnostic or "not found" in diagnostic:
            category = "file unavailable"
        else:
            category = "unclassified failure"
        fail(f"Alpine {operation}: {category} (exit {error.returncode})")


def verify_keys(directory):
    output = helper(directory, "sha256sum", *("/etc/apk/keys/" + name for name in KEYS))
    observed = {}
    for line in output.splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  /etc/apk/keys/([^/]+)", line)
        if not match:
            fail("unrecognized Alpine key hash output")
        observed[match[2]] = match[1]
    if observed != KEYS:
        fail("Alpine verification keys differ from reviewed helper")


def verify(directory, packages=PACKAGES):
    for package, (version, _) in packages.items():
        result = helper(directory, "apk", "verify", f"/proof/{package}-{version}.apk")
        if result.strip() != f"/proof/{package}-{version}.apk: OK":
            fail("APK signature or integrity result invalid")
        result = helper(directory, "apk", "extract", "--destination",
                        f"/proof/extracted/{package}", f"/proof/{package}-{version}.apk")
        if "Extracting " not in result:
            fail("verified APK extraction failed")


def attest(root, identities):
    documents = [(path, json.loads(path.read_text())) for path in identities]
    revisions = set()
    for _, identity in documents:
        if (identity.get("service") not in ("backend", "frontend")
                or identity.get("filesystemInspected") is not True
                or not re.fullmatch(r"3\.24\.[0-9]+", identity.get("alpineRelease", ""))
                or identity.get("architecture") != "x86_64"):
            fail("Alpine identity or filesystem inspection absent")
        installed = identity.get("apkPackages", {}).get("musl") or {}
        version = installed.get("V")
        if type(version) is not str or version not in MUSL_REVISIONS:
            fail("musl revision not on the reviewed Alpine list")
        revisions.add(version)
    if len(revisions) != 1:
        fail("mixed or missing musl revision in Alpine proof")
    version = next(iter(revisions))
    selected = {**PACKAGES, "musl": (version, PACKAGES["musl"][1])}
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    apks = {}
    for package, (version, _) in selected.items():
        apks[package] = download(package, version, root)
        (root / "extracted" / package).mkdir(parents=True)
    verify_keys(root)
    verify(root, selected)
    result = {}
    for package, (version, relative) in selected.items():
        extracted = root / "extracted" / package / relative
        if (not extracted.is_file() or extracted.is_symlink()
                or not extracted.resolve().is_relative_to((root / "extracted" / package).resolve())):
            fail("signed APK expected binary absent")
        result[package] = {
            "version": version, "apkSha256": sha256(apks[package]),
            "binarySha256": sha256(extracted), "signatureVerified": True,
            "source": f"{CDN}/{apks[package].name}",
        }
    for _, identity in documents:
        proof = {}
        for package, data in result.items():
            installed = identity["apkPackages"][package]
            if (installed is None or installed["P"] != package or installed["V"] != data["version"]
                    or installed["A"] != "x86_64" or installed["o"] != package
                    or identity["binaryEvidence"][package]["sha256"] != data["binarySha256"]):
                fail("final OCI binary differs from signed official APK")
            proof[package] = data
        identity["packageProof"] = {"helper": HELPER, "keySha256": KEYS, "packages": proof}
    for identity_path, identity in documents:
        identity_path.write_text(json.dumps(identity, sort_keys=True) + "\n")


if __name__ == "__main__":
    attest(Path(sys.argv[1]), [Path(name) for name in sys.argv[2:]])
