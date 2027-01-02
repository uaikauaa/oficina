#!/usr/bin/env python3
"""Exercise the production APK verifier with real Docker and official APKs."""

import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile


spec = importlib.util.spec_from_file_location(
    "scout_apk", Path(__file__).with_name("scout-apk.py")
)
apk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(apk)


def rejected(label, operation, expected=None):
    try:
        operation()
    except ValueError as error:
        if expected and expected not in str(error):
            raise AssertionError(f"{label}: wrong rejection category") from error
        print(f"PASS {label}: {error}", flush=True)
        return
    raise AssertionError(f"{label}: verifier accepted invalid input")


def main():
    if os.name != "posix" or not Path("/proc/self/status").exists():
        raise RuntimeError("real APK integration requires Linux")
    if os.geteuid() == 0:
        raise RuntimeError("real APK integration requires a non-root runner")
    subprocess.run(
        ["docker", "pull", "--platform", "linux/amd64", apk.HELPER],
        check=True, capture_output=True, text=True, timeout=120,
    )
    with tempfile.TemporaryDirectory(prefix="scout-apk-runtime-") as temp:
        proof = Path(temp) / "proof"
        proof.mkdir(mode=0o700)
        previous_umask = os.umask(0o077)
        try:
            for package, (version, _) in apk.PACKAGES.items():
                apk.download(package, version, proof)
                (proof / "extracted" / package).mkdir(parents=True)
        finally:
            os.umask(previous_umask)
        package_path = proof / f"musl-{apk.PACKAGES['musl'][0]}.apk"
        print(
            "proof owner uid/gid/mode:",
            proof.stat().st_uid, proof.stat().st_gid,
            oct(stat.S_IMODE(proof.stat().st_mode)),
            "apk owner uid/gid/mode:",
            package_path.stat().st_uid, package_path.stat().st_gid,
            oct(stat.S_IMODE(package_path.stat().st_mode)),
            "runner uid/gid:", os.geteuid(), os.getegid(),
            "helper uid/gid:", apk.helper(proof, "id", "-u").strip(),
            apk.helper(proof, "id", "-g").strip(),
            flush=True,
        )
        apk.verify_keys(proof)
        apk.verify(proof)
        hashes = {}
        for package, (_, relative) in apk.PACKAGES.items():
            extracted = proof / "extracted" / package / relative
            assert extracted.is_file() and not extracted.is_symlink()
            hashes[package] = apk.sha256(extracted)
            print("PASS", package, "signed APK verified and extracted; binary sha256:", hashes[package])

        original = package_path.read_bytes()
        altered = bytearray(original)
        altered[len(altered) // 2] ^= 1
        package_path.write_bytes(altered)
        rejected("altered APK signature/integrity", lambda: apk.verify(proof))
        package_path.write_bytes(original)

        wrong_keys = proof / "wrong-keys"
        wrong_keys.mkdir(mode=0o700)
        (wrong_keys / next(iter(apk.KEYS))).write_text("invalid public key\n")
        rejected("invalid Alpine trust key", lambda: apk.helper(
            proof, "apk", "--keys-dir", "/proof/wrong-keys", "verify",
            f"/proof/{package_path.name}"
        ))

        package_path.chmod(0)
        rejected("unreadable APK", lambda: apk.verify(proof))
        package_path.chmod(0o600)

        extracted = proof / "extracted" / "musl" / apk.PACKAGES["musl"][1]
        extracted.unlink()
        extracted.parent.chmod(0o500)
        rejected("unwritable extraction destination", lambda: apk.verify(proof))
        extracted.parent.chmod(0o700)

        identity_path = Path(temp) / "identity.json"
        identity = {
            "service": "backend", "filesystemInspected": True,
            "alpineRelease": "3.24.3", "architecture": "x86_64",
            "apkPackages": {
                package: {"P": package, "V": version, "A": "x86_64", "o": package}
                for package, (version, _) in apk.PACKAGES.items()
            },
            "binaryEvidence": {
                package: {"sha256": digest} for package, digest in hashes.items()
            },
        }
        identity_path.write_text(json.dumps(identity))
        apk.attest(Path(temp) / "attested", [identity_path])
        attested = json.loads(identity_path.read_text())
        for package, digest in hashes.items():
            proof_data = attested["packageProof"]["packages"][package]
            assert proof_data["signatureVerified"] is True
            assert proof_data["binarySha256"] == digest
        print("PASS production attest: signatures and installed-binary hashes match")

        identity["binaryEvidence"]["musl"]["sha256"] = "0" * 64
        identity_path.write_text(json.dumps(identity))
        rejected("installed-binary hash mismatch", lambda: apk.attest(
            Path(temp) / "mismatch", [identity_path]
        ), "final OCI binary differs")


if __name__ == "__main__":
    main()
