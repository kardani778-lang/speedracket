import os
import sys
import json
import hashlib
import zipfile


CHUNK = 1024 * 1024  # 1MB


def sha256_bytes(data: bytes) -> str:
    h = hashlib.sha256()
    h.update(data)
    return h.hexdigest()


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_zip_member(z: zipfile.ZipFile, name: str) -> str:
    h = hashlib.sha256()
    with z.open(name, "r") as f:
        for chunk in iter(lambda: f.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json_from_zip(z: zipfile.ZipFile, name: str):
    raw = z.read(name)
    try:
        return json.loads(raw.decode("utf-8"))
    except UnicodeDecodeError:
        # fallback: try utf-8-sig
        return json.loads(raw.decode("utf-8-sig"))


def print_line(ok: bool, msg: str):
    tag = "PASS" if ok else "FAIL"
    print(f"[{tag}] {msg}")


def validate_manifest(z: zipfile.ZipFile) -> bool:
    if "manifest.json" not in z.namelist():
        print_line(False, "manifest.json not found in ZIP")
        return False

    try:
        manifest = read_json_from_zip(z, "manifest.json")
    except Exception as e:
        print_line(False, f"manifest.json cannot be parsed: {e}")
        return False

    if not isinstance(manifest, dict):
        print_line(False, "manifest.json is not an object")
        return False

    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        print_line(False, "manifest.json has no files[]")
        return False

    ok_all = True
    for entry in files:
        if not isinstance(entry, dict):
            ok_all = False
            print_line(False, "manifest entry is not an object")
            continue

        name = entry.get("name")
        expected_sha = entry.get("sha256")
        expected_size = entry.get("size_bytes")

        if not name or not isinstance(name, str):
            ok_all = False
            print_line(False, f"manifest entry missing name: {entry}")
            continue

        if name not in z.namelist():
            ok_all = False
            print_line(False, f"{name} missing from ZIP")
            continue

        # size check
        try:
            info = z.getinfo(name)
            actual_size = int(info.file_size)
            if isinstance(expected_size, int):
                size_ok = (actual_size == expected_size)
                print_line(size_ok, f"{name} size_bytes (expected {expected_size}, actual {actual_size})")
                ok_all = ok_all and size_ok
            else:
                print_line(True, f"{name} size_bytes (actual {actual_size})")
        except Exception as e:
            ok_all = False
            print_line(False, f"{name} size check error: {e}")

        # sha256 check
        if not expected_sha or not isinstance(expected_sha, str) or len(expected_sha) != 64:
            ok_all = False
            print_line(False, f"{name} manifest sha256 missing/invalid")
            continue

        try:
            actual_sha = sha256_zip_member(z, name)
            sha_ok = (actual_sha.lower() == expected_sha.lower())
            print_line(sha_ok, f"{name} sha256")
            if not sha_ok:
                print(f"  expected: {expected_sha}")
                print(f"  actual:   {actual_sha}")
            ok_all = ok_all and sha_ok
        except Exception as e:
            ok_all = False
            print_line(False, f"{name} sha256 compute error: {e}")

    return ok_all


def validate_zip_sha_against_match(zip_path: str, z: zipfile.ZipFile) -> bool:
    # match.json must exist
    if "match.json" not in z.namelist():
        print_line(False, "match.json not found in ZIP")
        return False

    try:
        match = read_json_from_zip(z, "match.json")
    except Exception as e:
        print_line(False, f"match.json cannot be parsed: {e}")
        return False

    expected_zip_sha = None
    try:
        expected_zip_sha = (match.get("zip") or {}).get("checksum_sha256")
    except Exception:
        expected_zip_sha = None

    if not expected_zip_sha or not isinstance(expected_zip_sha, str) or len(expected_zip_sha) != 64:
        print_line(True, "match.json has no zip.checksum_sha256 (skipping ZIP sha256 check)")
        return True  # not a failure; just not available

    try:
        actual_zip_sha = sha256_file(zip_path)
        ok = (actual_zip_sha.lower() == expected_zip_sha.lower())
        print_line(ok, "ZIP sha256 matches match.json zip.checksum_sha256")
        if not ok:
            print(f"  expected: {expected_zip_sha}")
            print(f"  actual:   {actual_zip_sha}")
        return ok
    except Exception as e:
        print_line(False, f"ZIP sha256 compute error: {e}")
        return False


def main():
    if len(sys.argv) < 2:
        print("Usage:")
        print('  python tools/validate_export.py "path/to/SpeedRacket_match_....zip"')
        sys.exit(2)

    zip_path = sys.argv[1].strip('"').strip("'")
    zip_path = os.path.abspath(zip_path)

    if not os.path.exists(zip_path):
        print_line(False, f"ZIP not found: {zip_path}")
        sys.exit(2)

    ok_all = True
    print(f"Validating: {zip_path}")

    try:
        with zipfile.ZipFile(zip_path, "r") as z:
            names = set(z.namelist())

            # Basic required file
            ok_match = ("match.json" in names)
            print_line(ok_match, "match.json exists")
            ok_all = ok_all and ok_match

            # Manifest checks (if present)
            if "manifest.json" in names:
                print_line(True, "manifest.json exists")
                ok_manifest = validate_manifest(z)
                ok_all = ok_all and ok_manifest
            else:
                print_line(True, "manifest.json not present (skipping per-file checks)")

            # ZIP sha256 vs match.json (if available)
            ok_zip_sha = validate_zip_sha_against_match(zip_path, z)
            ok_all = ok_all and ok_zip_sha

    except zipfile.BadZipFile:
        print_line(False, "Bad ZIP file (cannot open)")
        ok_all = False
    except Exception as e:
        print_line(False, f"Unexpected error: {e}")
        ok_all = False

    print()
    if ok_all:
        print("✅ OVERALL: PASS")
        sys.exit(0)
    else:
        print("❌ OVERALL: FAIL")
        sys.exit(1)


if __name__ == "__main__":
    main()
