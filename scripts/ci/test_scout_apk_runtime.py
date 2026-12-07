#!/usr/bin/env python3
"""Exercise the production APK verifier with real Docker and official APKs."""

import importlib.util
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile


spec = importlib.util.spec_from_file_location(
    "scout_apk", Path(__file__).with_name("scout-apk.py")
)
apk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(apk)


def safe_error(error):
    message = (error.stderr or "").strip().splitlines()
    first = message[0] if message else "no helper stderr"
    first = re.sub(r"/[^\s:]+", "<path>", first)
    first = re.sub(r"[^\w\s:.,<>-]", "?", first)
    return first[:180]


def main():
    if os.name != "posix" or not Path("/proc/self/status").exists():
        raise RuntimeError("real APK integration requires Linux")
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
        package_path = proof / "musl-1.2.6-r3.apk"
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
        try:
            apk.verify(proof)
        except subprocess.CalledProcessError as error:
            print("APK_HELPER_ORIGINAL_ERROR:", safe_error(error), flush=True)
            raise
        for package, (_, relative) in apk.PACKAGES.items():
            extracted = proof / "extracted" / package / relative
            assert extracted.is_file() and not extracted.is_symlink()
            print(package, "verified and extracted; binary sha256:", apk.sha256(extracted))


if __name__ == "__main__":
    main()
