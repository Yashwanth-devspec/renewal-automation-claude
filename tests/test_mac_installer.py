"""Exercise the Mac installer's Python selection and venv migration with fake interpreters.
No machine Python environments or actual customer files are changed.
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

HELPER = Path(__file__).resolve().parents[1] / "mac" / "python_env.sh"


@unittest.skipUnless(shutil.which("bash") and os.name != "nt", "requires a POSIX bash")
class MacInstallerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "Application Support"
        self.root.mkdir()
        self.good = self.root / "python-new"
        self.bad = self.root / "python-old"
        self.good.write_text("""#!/bin/bash
if [ "$1" = "-c" ]; then exit 0; fi
if [ "$1" = "-m" ] && [ "$2" = "venv" ]; then
    mkdir -p "$3/bin"
    cp "$0" "$3/bin/python"
    exit 0
fi
exit 1
""")
        self.bad.write_text("#!/bin/bash\nexit 1\n")
        for p in (self.good, self.bad):
            p.chmod(0o755)
        self.venv = self.root / "venv"
        self.data = self.root / "data"
        self.data.mkdir()
        (self.data / "customer-test.txt").write_text("unchanged")

    def shell(self, code, *args):
        return subprocess.run(
            ["bash", "-c", 'source "$1"; shift; ' + code, "test", str(HELPER), *map(str, args)],
            text=True, capture_output=True, check=True,
        ).stdout.strip()

    def existing(self, python):
        (self.venv / "bin").mkdir(parents=True)
        shutil.copy2(python, self.venv / "bin" / "python")
        (self.venv / "keep.txt").write_text("old environment")

    def test_skips_incompatible_python(self):
        result = self.shell('find_python "$@"', self.bad, self.good)
        self.assertEqual(result, str(self.good))

    def test_reuses_compatible_venv(self):
        self.existing(self.good)
        self.shell('prepare_venv "$1" "$2"', self.good, self.venv)
        self.assertTrue((self.venv / "keep.txt").is_file())
        self.assertEqual(list(self.root.glob("venv-backup.*")), [])

    def test_rebuilds_old_venv_and_preserves_data(self):
        self.existing(self.bad)
        self.shell('prepare_venv "$1" "$2" && python_supported "$2/bin/python"', self.good, self.venv)
        backups = list(self.root.glob("venv-backup.*/venv/keep.txt"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(), "old environment")
        self.assertEqual((self.data / "customer-test.txt").read_text(), "unchanged")

    def test_creates_missing_venv(self):
        self.shell('prepare_venv "$1" "$2" && python_supported "$2/bin/python"', self.good, self.venv)
        self.assertTrue((self.venv / "bin" / "python").is_file())
        self.assertEqual(list(self.root.glob("venv-backup.*")), [])

    def test_installer_syntax(self):
        subprocess.run(["bash", "-n", str(HELPER)], check=True)
        subprocess.run(["bash", "-n", str(HELPER.parent / "install.sh")], check=True)
