#!/usr/bin/env python3
"""
Package the Windows builds of Mesa (https://github.com/mmozeiko/build-mesa) as PanamaGL native
bundles, in the resources of panama-gl-bindings-windows-mesa.

A native bundle is a folder of the classpath, natives/<os>-<cpu>/<bundle>/, holding native files
and a bundle.properties manifest giving, for each file, its SHA-256 and size, and the libraries to
load in order. PanamaGL extracts and verifies bundles with panamagl.platform.natives.NativeBundle.

    # Download the archives of a release, verify them, and write the bundles
    mesa_windows.py fetch --version 26.3.1 --out build/mesa

    # Write a bundle from an archive already extracted (used by fetch, and by the tests)
    mesa_windows.py bundle --extracted DIR --driver llvmpipe --cpu x86_64 --version 26.3.1 --out build/mesa

    # Verify the bundles of a folder or of a jar : manifest, hashes, sizes, expected bundles
    mesa_windows.py verify build/mesa
    mesa_windows.py verify target/panama-gl-bindings-windows-mesa-1.4.2.jar

The archives are verified against mesa-windows.sha256 before being extracted. An archive missing
from that file stops the fetch and prints its hash, to review and commit (--update-checksums writes
them).
"""
import argparse
import hashlib
import io
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

RELEASES = "https://github.com/mmozeiko/build-mesa/releases/download"

# The drivers of Mesa embedded, by bundle : OpenGL drivers provide opengl32.dll, Vulkan drivers an
# ICD (a DLL and its json manifest) loaded by the Vulkan loader, not by PanamaGL.
OPENGL_DRIVERS = ["llvmpipe", "d3d12", "zink"]
VULKAN_DRIVERS = ["lavapipe"]
DRIVERS = OPENGL_DRIVERS + VULKAN_DRIVERS

# CPU names of the archives, and of Java (os.arch normalized by PanamaGL)
CPUS = {"x64": "x86_64", "arm64": "aarch64"}

# DLLs of the archives that PanamaGL does not use : OpenGL ES for Windows
EXCLUDED = {"libglesv1_cm.dll", "libglesv2.dll"}

# The EGL library of Mesa : part of the OpenGL bundles, but not loaded with them. PanamaGL opens it
# only for an EGL context (panama-gl-wrappers-egl), after the opengl32.dll of the bundle.
EGL = "libegl.dll"

MANIFEST = "bundle.properties"


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def archive_name(driver, arch, version):
    return f"mesa-{driver}-{arch}-{version}.7z"


def bundle_name(driver):
    return f"mesa-{driver}"


# ------------------------------------------------------------------------------------------------
# Bundle

def select_files(extracted, driver):
    """The files of an extracted archive that go in the bundle of a driver."""
    extracted = Path(extracted)
    if driver in OPENGL_DRIVERS:
        found = sorted(p for p in extracted.rglob("*") if p.name.lower() == "opengl32.dll")
        if not found:
            raise SystemExit(f"opengl32.dll not found in {extracted}")
        if len(found) > 1:
            raise SystemExit(f"several opengl32.dll in {extracted} : {found}")
        folder = found[0].parent
        files = [p for p in sorted(folder.iterdir())
                 if p.is_file() and p.suffix.lower() == ".dll" and p.name.lower() not in EXCLUDED]
    elif driver in VULKAN_DRIVERS:
        files = sorted(p for p in extracted.rglob("*")
                       if p.is_file() and p.suffix.lower() in (".dll", ".json"))
        if not any(p.suffix.lower() == ".json" for p in files):
            raise SystemExit(f"no Vulkan ICD json in {extracted}")
    else:
        raise SystemExit(f"unknown driver {driver}")
    names = [p.name for p in files]
    duplicates = {n for n in names if names.count(n) > 1}
    if duplicates:
        raise SystemExit(f"files with the same name in {extracted} : {sorted(duplicates)}")
    return files


def load_order(names):
    """Libraries loaded by PanamaGL : the dependencies first, opengl32.dll last, not libEGL.dll."""
    dlls = [n for n in names if n.lower().endswith(".dll") and n.lower() != EGL]
    return sorted(dlls, key=lambda n: (n.lower() == "opengl32.dll", n.lower()))


def write_bundle(extracted, driver, cpu, version, out, source=""):
    """Copy the files of a driver in out/natives/windows-<cpu>/<bundle>/ with its manifest."""
    files = select_files(extracted, driver)
    folder = Path(out) / "natives" / f"windows-{cpu}" / bundle_name(driver)
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)

    lines = ["# PanamaGL native bundle, written by mesa_windows.py",
             f"bundle={bundle_name(driver)}",
             f"version={version}",
             f"platform=windows-{cpu}"]
    if source:
        lines.append(f"source={source}")
    names = []
    for f in files:
        shutil.copy2(f, folder / f.name)
        names.append(f.name)
    if driver in OPENGL_DRIVERS:
        lines.append("load=" + ",".join(load_order(names)))
        egl = [n for n in names if n.lower() == EGL]
        if egl:
            lines.append("egl.library=" + egl[0])
    else:
        lines.append("load=")
        icd = [n for n in names if n.lower().endswith(".json")]
        lines.append("vulkan.icd=" + icd[0])
    for n in names:
        lines.append(f"file.{n}={sha256_file(folder / n)}")
        lines.append(f"size.{n}={(folder / n).stat().st_size}")
    (folder / MANIFEST).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return folder


# ------------------------------------------------------------------------------------------------
# Verify

def parse_manifest(text):
    props = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, _, value = line.partition("=")
        props[key.strip()] = value.strip()
    return props


class Folder:
    def __init__(self, root):
        self.root = Path(root)

    def manifests(self):
        return sorted(str(p.relative_to(self.root).as_posix()) for p in self.root.rglob(MANIFEST))

    def read(self, path):
        p = self.root / path
        return p.read_bytes() if p.is_file() else None


class Jar:
    def __init__(self, path):
        self.zip = zipfile.ZipFile(path)
        self.names = set(self.zip.namelist())

    def manifests(self):
        return sorted(n for n in self.names if n.endswith("/" + MANIFEST))

    def read(self, path):
        return self.zip.read(path) if path in self.names else None


def verify(location, version=None, expected=True):
    """Check every bundle : manifest keys, files present with the declared hash and size, load
    list referring to files of the bundle, and, if expected, one bundle per driver and CPU."""
    source = Jar(location) if str(location).endswith(".jar") else Folder(location)
    errors, found, total = [], set(), 0
    for manifest in source.manifests():
        folder = str(PurePosixPath(manifest).parent)
        props = parse_manifest(source.read(manifest).decode("utf-8"))
        name = props.get("bundle")
        platform = props.get("platform")
        if PurePosixPath(folder).name != name:
            errors.append(f"{manifest} : bundle={name} differs from its folder")
        if PurePosixPath(folder).parent.name != platform:
            errors.append(f"{manifest} : platform={platform} differs from its folder")
        if version and props.get("version") != version:
            errors.append(f"{manifest} : version={props.get('version')}, expected {version}")
        files = {k[len("file."):]: v for k, v in props.items() if k.startswith("file.")}
        if not files:
            errors.append(f"{manifest} : no file")
        for f, digest in files.items():
            data = source.read(f"{folder}/{f}")
            if data is None:
                errors.append(f"{folder}/{f} : missing")
                continue
            total += len(data)
            if sha256_bytes(data) != digest:
                errors.append(f"{folder}/{f} : SHA-256 differs from the manifest")
            if str(len(data)) != props.get(f"size.{f}"):
                errors.append(f"{folder}/{f} : size {len(data)} differs from the manifest")
        for lib in filter(None, props.get("load", "").split(",")):
            if lib not in files:
                errors.append(f"{manifest} : load refers to {lib}, not in the bundle")
        for key in ("vulkan.icd", "egl.library"):
            ref = props.get(key)
            if ref and ref not in files:
                errors.append(f"{manifest} : {key} refers to {ref}, not in the bundle")
        if name and name.replace("mesa-", "") in OPENGL_DRIVERS and expected and not props.get("egl.library"):
            errors.append(f"{manifest} : no egl.library")
        found.add(f"{platform}/{name}")
        print(f"{folder} : {len(files)} files, load={props.get('load')}")
    if expected:
        for cpu in CPUS.values():
            for driver in DRIVERS:
                if f"windows-{cpu}/{bundle_name(driver)}" not in found:
                    errors.append(f"missing bundle windows-{cpu}/{bundle_name(driver)}")
    print(f"{len(found)} bundles, {total / 1e6:.1f} MB")
    for e in errors:
        print("ERROR " + e, file=sys.stderr)
    return not errors


# ------------------------------------------------------------------------------------------------
# Fetch

def read_checksums(path):
    sums = {}
    if Path(path).exists():
        for line in Path(path).read_text().splitlines():
            parts = line.split()
            if len(parts) == 2 and not line.startswith("#"):
                sums[parts[1]] = parts[0]
    return sums


def extract_7z(archive, folder):
    for tool in ("7z", "7za", "7zr"):
        if shutil.which(tool):
            subprocess.run([tool, "x", str(archive), f"-o{folder}", "-y"], check=True,
                           stdout=subprocess.DEVNULL)
            return
    if shutil.which("bsdtar"):
        subprocess.run(["bsdtar", "-xf", str(archive), "-C", str(folder)], check=True)
        return
    raise SystemExit("7z or bsdtar is required to extract the Mesa archives")


def fetch(version, out, checksums, downloads, update):
    sums = read_checksums(checksums)
    downloads = Path(downloads)
    downloads.mkdir(parents=True, exist_ok=True)
    unknown = {}
    for arch, cpu in CPUS.items():
        for driver in DRIVERS:
            name = archive_name(driver, arch, version)
            archive = downloads / name
            url = f"{RELEASES}/{version}/{name}"
            if not archive.exists():
                print(f"Downloading {url}")
                with urllib.request.urlopen(url) as r, open(archive, "wb") as f:
                    shutil.copyfileobj(r, f)
            digest = sha256_file(archive)
            if sums.get(name) != digest:
                if name in sums and not update:
                    raise SystemExit(f"{name} : SHA-256 {digest} differs from {checksums}")
                unknown[name] = digest
                if not update:
                    continue
            with tempfile.TemporaryDirectory() as tmp:
                extract_7z(archive, tmp)
                folder = write_bundle(tmp, driver, cpu, version, out, url)
                print(f"{folder} : {sorted(p.name for p in folder.iterdir())}")
    if unknown:
        listing = "".join(f"{d}  {n}\n" for n, d in sorted(unknown.items()))
        if update:
            merged = {**sums, **unknown}
            Path(checksums).write_text(
                f"# SHA-256 of the archives of mmozeiko/build-mesa {version}\n"
                + "".join(f"{d}  {n}\n" for n, d in sorted(merged.items())))
            print(f"Updated {checksums}")
        else:
            print(listing)
            raise SystemExit(f"Archives not in {checksums} : review and add the lines above, "
                             "or run with --update-checksums")


def main(argv=None):
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    f = sub.add_parser("fetch")
    f.add_argument("--version", required=True)
    f.add_argument("--out", default=str(here / "build" / "mesa"))
    f.add_argument("--checksums", default=str(here / "mesa-windows.sha256"))
    f.add_argument("--downloads", default=str(here / "build" / "downloads"))
    f.add_argument("--update-checksums", action="store_true")

    b = sub.add_parser("bundle")
    b.add_argument("--extracted", required=True)
    b.add_argument("--driver", required=True, choices=DRIVERS)
    b.add_argument("--cpu", required=True, choices=sorted(CPUS.values()))
    b.add_argument("--version", required=True)
    b.add_argument("--out", required=True)

    v = sub.add_parser("verify")
    v.add_argument("location")
    v.add_argument("--version")
    v.add_argument("--partial", action="store_true", help="do not require every driver and CPU")

    args = parser.parse_args(argv)
    if args.command == "fetch":
        fetch(args.version, args.out, args.checksums, args.downloads, args.update_checksums)
        return 0 if verify(args.out, args.version) else 1
    if args.command == "bundle":
        print(write_bundle(args.extracted, args.driver, args.cpu, args.version, args.out))
        return 0
    return 0 if verify(args.location, args.version, not args.partial) else 1


if __name__ == "__main__":
    sys.exit(main())
