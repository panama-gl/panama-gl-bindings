"""Tests of mesa_windows.py : python3 -m unittest discover -s panama-gl-bindings-windows-mesa"""
import io
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mesa_windows as mw  # noqa: E402


def write(path, content=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def quiet(fn, *args, **kwargs):
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
        result = fn(*args, **kwargs)
    return result, err.getvalue()


class TestBundle(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.out = self.root / "out"

    def tearDown(self):
        self.tmp.cleanup()

    def opengl_archive(self, name="gl"):
        d = self.root / name
        write(d / "x64" / "opengl32.dll", b"opengl")
        write(d / "x64" / "dxil.dll", b"dxil")
        write(d / "x64" / "libEGL.dll", b"egl")
        write(d / "x64" / "libGLESv2.dll", b"gles")
        write(d / "x64" / "opengl32.pdb", b"symbols")
        write(d / "README.txt", b"readme")
        return d

    def manifest(self, folder):
        return mw.parse_manifest((folder / mw.MANIFEST).read_text())

    def test_opengl_bundle_keeps_the_dlls_next_to_opengl32_but_gles(self):
        folder = mw.write_bundle(self.opengl_archive(), "llvmpipe", "x86_64", "26.3.1", self.out)

        self.assertEqual(self.out / "natives" / "windows-x86_64" / "mesa-llvmpipe", folder)
        self.assertEqual({"opengl32.dll", "dxil.dll", "libEGL.dll", mw.MANIFEST},
                         {p.name for p in folder.iterdir()})
        props = self.manifest(folder)
        # libEGL.dll is in the bundle, but only opened for an EGL context
        self.assertEqual("libEGL.dll", props["egl.library"])
        self.assertIn("file.libEGL.dll", props)
        self.assertEqual("mesa-llvmpipe", props["bundle"])
        self.assertEqual("26.3.1", props["version"])
        self.assertEqual("windows-x86_64", props["platform"])
        # dependencies first, opengl32.dll last
        self.assertEqual("dxil.dll,opengl32.dll", props["load"])
        self.assertEqual(mw.sha256_bytes(b"opengl"), props["file.opengl32.dll"])
        self.assertEqual("6", props["size.opengl32.dll"])

    def test_vulkan_bundle_loads_nothing_and_declares_its_icd(self):
        d = self.root / "lvp"
        write(d / "bin" / "vulkan_lvp.dll", b"lvp")
        write(d / "bin" / "lvp_icd.x86_64.json", b'{"ICD": {"library_path": ".\\\\vulkan_lvp.dll"}}')
        folder = mw.write_bundle(d, "lavapipe", "x86_64", "26.3.1", self.out)

        props = self.manifest(folder)
        self.assertEqual("", props["load"])
        self.assertEqual("lvp_icd.x86_64.json", props["vulkan.icd"])
        self.assertIn("file.vulkan_lvp.dll", props)

    def test_rewriting_a_bundle_removes_the_files_of_the_previous_one(self):
        folder = mw.write_bundle(self.opengl_archive(), "zink", "aarch64", "1", self.out)
        write(folder / "stale.dll")
        d = self.root / "gl2"
        write(d / "opengl32.dll", b"other")
        folder = mw.write_bundle(d, "zink", "aarch64", "2", self.out)
        self.assertEqual({"opengl32.dll", mw.MANIFEST}, {p.name for p in folder.iterdir()})

    def test_archive_without_opengl32_is_rejected(self):
        d = self.root / "empty"
        write(d / "something.dll")
        with self.assertRaises(SystemExit):
            mw.write_bundle(d, "d3d12", "x86_64", "1", self.out)

    def test_archive_with_several_opengl32_is_rejected(self):
        d = self.root / "two"
        write(d / "a" / "opengl32.dll")
        write(d / "b" / "OPENGL32.DLL")
        with self.assertRaises(SystemExit):
            mw.write_bundle(d, "d3d12", "x86_64", "1", self.out)

    def test_vulkan_archive_without_icd_is_rejected(self):
        d = self.root / "noicd"
        write(d / "vulkan_lvp.dll")
        with self.assertRaises(SystemExit):
            mw.write_bundle(d, "lavapipe", "x86_64", "1", self.out)

    def test_vulkan_archive_with_two_files_of_the_same_name_is_rejected(self):
        d = self.root / "dup"
        write(d / "a" / "vulkan_lvp.dll")
        write(d / "b" / "vulkan_lvp.dll")
        write(d / "a" / "lvp_icd.json")
        with self.assertRaises(SystemExit):
            mw.write_bundle(d, "lavapipe", "x86_64", "1", self.out)


class TestVerify(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.out = self.root / "out"
        d = self.root / "gl"
        write(d / "opengl32.dll", b"opengl")
        write(d / "dep.dll", b"dep")
        self.folder = mw.write_bundle(d, "llvmpipe", "x86_64", "26.3.1", self.out)

    def tearDown(self):
        self.tmp.cleanup()

    def verify(self, location=None, **kwargs):
        return quiet(mw.verify, location or self.out, **kwargs)

    def test_valid_bundle(self):
        ok, err = self.verify(version="26.3.1", expected=False)
        self.assertTrue(ok, err)

    def test_missing_bundles_of_other_drivers_and_cpus(self):
        ok, err = self.verify(expected=True)
        self.assertFalse(ok)
        self.assertIn("missing bundle windows-aarch64/mesa-zink", err)

    def test_tampered_file(self):
        write(self.folder / "dep.dll", b"DEP")
        ok, err = self.verify(expected=False)
        self.assertFalse(ok)
        self.assertIn("dep.dll : SHA-256 differs", err)

    def test_truncated_file(self):
        write(self.folder / "opengl32.dll", b"open")
        ok, err = self.verify(expected=False)
        self.assertFalse(ok)
        self.assertIn("size 4 differs", err)

    def test_missing_file(self):
        (self.folder / "dep.dll").unlink()
        ok, err = self.verify(expected=False)
        self.assertFalse(ok)
        self.assertIn("dep.dll : missing", err)

    def test_wrong_version(self):
        ok, err = self.verify(version="27.0.0", expected=False)
        self.assertFalse(ok)
        self.assertIn("expected 27.0.0", err)

    def test_egl_library_refers_to_a_file_of_the_bundle(self):
        (self.folder / "libEGL.dll").write_bytes(b"egl")
        m = self.folder / mw.MANIFEST
        m.write_text(m.read_text() + "egl.library=libEGL.dll\n")
        ok, err = self.verify(expected=False)
        self.assertFalse(ok)
        self.assertIn("egl.library refers to libEGL.dll", err)

    def test_load_list_refers_to_a_file_of_the_bundle(self):
        m = self.folder / mw.MANIFEST
        m.write_text(m.read_text().replace("load=dep.dll,opengl32.dll", "load=dep.dll,missing.dll"))
        ok, err = self.verify(expected=False)
        self.assertFalse(ok)
        self.assertIn("load refers to missing.dll", err)

    def test_bundle_moved_to_another_cpu_folder(self):
        target = self.out / "natives" / "windows-aarch64" / "mesa-llvmpipe"
        target.parent.mkdir(parents=True)
        self.folder.rename(target)
        ok, err = self.verify(expected=False)
        self.assertFalse(ok)
        self.assertIn("platform=windows-x86_64 differs from its folder", err)

    def test_jar(self):
        jar = self.root / "bundles.jar"
        with zipfile.ZipFile(jar, "w") as z:
            for p in self.out.rglob("*"):
                if p.is_file():
                    z.write(p, p.relative_to(self.out).as_posix())
        ok, err = self.verify(jar, expected=False)
        self.assertTrue(ok, err)

        with zipfile.ZipFile(jar, "a") as z:
            z.writestr("natives/windows-x86_64/mesa-d3d12/bundle.properties",
                       "bundle=mesa-d3d12\nplatform=windows-x86_64\nload=opengl32.dll\n")
        ok, err = self.verify(jar, expected=False)
        self.assertFalse(ok)
        self.assertIn("mesa-d3d12/bundle.properties : no file", err)


class TestChecksums(unittest.TestCase):
    def test_read_checksums_ignores_comments(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "sums"
            p.write_text("# comment\nabc  mesa-zink-x64-1.7z\n\n")
            self.assertEqual({"mesa-zink-x64-1.7z": "abc"}, mw.read_checksums(p))
            self.assertEqual({}, mw.read_checksums(Path(tmp) / "missing"))


if __name__ == "__main__":
    unittest.main()
