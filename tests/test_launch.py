"""The launcher pin: launch.py must hand over to the package's main."""

import os
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from itgmania_library import library_librarian

ROOT = Path(__file__).resolve().parent.parent

# A module blocked by a PYTHONPATH entry that raises ModuleNotFoundError
# with that module's name, the way the import system reports a module
# that is not installed.
BLOCKER = (
    'raise ModuleNotFoundError("No module named \'{name}\'", name="{name}")\n'
)


def _run_with_blocked_module(name):
    with tempfile.TemporaryDirectory() as tmp:
        blocker = Path(tmp) / f"{name}.py"
        blocker.write_text(BLOCKER.format(name=name), encoding="utf-8")
        env = dict(os.environ)
        env["PYTHONPATH"] = tmp + os.pathsep + env.get("PYTHONPATH", "")
        return subprocess.run(
            [sys.executable, "launch.py"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )


class LaunchTests(unittest.TestCase):
    def test_launch_runs_the_package_main(self):
        # The import lives inside the __main__ guard, so run the file
        # as __main__ with the package main stubbed: the stub is what
        # the guarded import binds, and the guard calls it.
        recorder = Mock()
        with patch.object(library_librarian, "main", recorder):
            runpy.run_path(ROOT / "launch.py", run_name="__main__")
        recorder.assert_called_once_with()

    def test_launch_as_mp_main_imports_no_ui(self):
        # A spawn child re-imports launch.py as __mp_main__; it must
        # not pull in the UI module or Tkinter (ChatGPT-6 follow-up 1,
        # Revision 1). Run in a subprocess so the check sees a fresh
        # interpreter, the way a worker does.
        code = (
            "import runpy, sys;"
            " runpy.run_path('launch.py', run_name='__mp_main__');"
            " print('tkinter' in sys.modules);"
            " print('itgmania_library.library_librarian' in sys.modules)"
        )
        out = subprocess.run(
            [sys.executable, "-c", code], cwd=ROOT, capture_output=True,
            text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip().splitlines(),
                         ["False", "False"])


class LaunchPillowTests(unittest.TestCase):
    """Pillow is required since 1.5.0, so an environment set up for
    1.4.0 fails at the launcher's import. The launcher says plainly
    what to do instead of showing the traceback; any other missing
    module keeps its traceback."""

    def test_missing_pillow_prints_what_to_do_instead_of_a_traceback(self):
        result = _run_with_blocked_module("PIL")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Pillow is required since 1.5.0", result.stderr)
        self.assertIn("pip install -r requirements.txt", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_another_missing_module_keeps_its_traceback(self):
        result = _run_with_blocked_module("json")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Traceback", result.stderr)
        self.assertNotIn("Pillow is required", result.stderr)
