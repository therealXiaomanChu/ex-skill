"""Exercise the desktop entry points without installing or starting anything."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import launch_web


@unittest.skipIf(sys.version_info < (3, 10), "Web launcher needs Python 3.10+")
class LauncherTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "聊天 应用"
        self.root.mkdir()
        self.venv = self.root / "venv"
        self.python = self.venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        self.errors = StringIO()
        self.out = StringIO()

    def fake_env(self):
        self.python.parent.mkdir(parents=True)
        self.python.touch()
        (self.venv / "pyvenv.cfg").touch()

    def launch(self, *args):
        with redirect_stderr(self.errors), redirect_stdout(self.out):
            return launch_web.main(args, root=self.root)

    @staticmethod
    def probe(*, missing=(), pip=True, keyring=False):
        status = dict(python="3.12.0", missing=missing, pip=pip, keyring=keyring)
        return subprocess.CompletedProcess([], 0, stdout=json.dumps(status))

    def fake_files(self):
        for name in launch_web.WEB_FILES:
            path = self.root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.touch()

    def test_first_install_optional_keyring_failure_and_offline_restart(self):
        commands = []
        ready = False

        def run(command, *, cwd, check=False, **kwargs):
            nonlocal ready
            self.assertEqual(cwd, self.root)
            self.assertIsInstance(command, list)
            commands.append(command)
            status = 0
            if "venv" in command:
                self.assertTrue(check)
                self.assertEqual(command[-1], str(self.venv))
                self.fake_env()
            elif "-c" in command:
                return self.probe(missing=[] if ready else ["fastapi", "pypdf"])
            elif "pip" in command:
                self.assertEqual(command[0], str(self.python))
                self.assertIn("--require-virtualenv", command)
                if "-r" in command:
                    self.assertTrue(check)
                    self.assertEqual(command[-1], str(self.root / "requirements-web.txt"))
                    ready = True
                else:
                    self.assertFalse(check)
                    self.assertTrue(command[-1].startswith("keyring"))
                    status = 1
            else:
                self.assertTrue(ready)
                self.assertIn("ex_skill.web", command)
            return subprocess.CompletedProcess(command, status)

        with patch.object(launch_web.subprocess, "run", side_effect=run):
            self.assertEqual(self.launch(), 0)
            self.assertIn("keyring", self.errors.getvalue())
            self.assertIn(str(self.root / "exes"), commands[-1])
            self.assertNotIn("--no-browser", commands[-1])
            commands.clear()
            base = self.root.parent / "已有 档案" / "exes"
            self.assertEqual(self.launch("--base-dir", str(base), "--port", "8888", "--no-browser"), 0)
            self.assertEqual(len(commands), 2)
            self.assertIn("-c", commands[0])
            self.assertEqual(commands[1], [
                str(self.python), "-E", "-s", "-B", "-X", "utf8", "-m", "ex_skill.web",
                "--base-dir", str(base), "--port", "8888", "--no-browser",
            ])
            self.assertFalse(base.exists())

    def test_check_without_venv_reports_host_without_setup(self):
        self.fake_files()
        with patch.object(launch_web.subprocess, "run", return_value=self.probe()) as run:
            self.assertEqual(self.launch("--check"), 1)
        run.assert_called_once()
        self.assertIn("--host", run.call_args.args[0])
        self.assertIn("尚未创建 venv", self.out.getvalue())
        self.assertFalse(self.venv.exists())
        self.assertFalse((self.root / "exes").exists())

    def test_check_explains_missing_files_pip_and_pdf_without_repair(self):
        self.fake_env()
        status = self.probe(pip=False, missing=["pypdf"])
        with patch.object(launch_web.subprocess, "run", return_value=status) as run:
            self.assertEqual(self.launch("--check", "--base-dir", "不应访问"), 1)
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0][0], str(self.python))
        self.assertNotIn("--host", run.call_args.args[0])
        for fragment in ("requirements-web.txt", "pypdf", "缺少 pip", "keyring 未安装"):
            self.assertIn(fragment, self.out.getvalue())

    def test_check_success_does_not_require_keyring_or_open_archive(self):
        self.fake_env()
        self.fake_files()
        with patch.object(launch_web, "default_base", side_effect=AssertionError), \
                patch.object(launch_web.subprocess, "run", return_value=self.probe()) as run:
            self.assertEqual(self.launch("--check"), 0)
        run.assert_called_once()
        self.assertIn("keyring 未安装", self.out.getvalue())
        self.assertIn("网页依赖齐全", self.out.getvalue())

    def test_repair_missing_pip_before_install(self):
        self.fake_env()
        done = subprocess.CompletedProcess([], 0)
        with patch.object(launch_web.subprocess, "run") as run:
            run.side_effect = [self.probe(pip=False, missing=["pypdf"]), done, done, done, done]
            self.assertEqual(self.launch(), 0)
        commands = [call.args[0] for call in run.call_args_list]
        self.assertTrue(all(cmd[0] == str(self.python) for cmd in commands))
        self.assertEqual(commands[1][-3:], ["-m", "ensurepip", "--upgrade"])
        self.assertIn("-r", commands[2])
        self.assertIn("ex_skill.web", commands[-1])

    def test_unsuccessful_pip_repair_never_attempts_network_or_server(self):
        self.fake_env()
        with patch.object(launch_web.subprocess, "run") as run:
            run.side_effect = [self.probe(pip=False), subprocess.CalledProcessError(1, "ensurepip")]
            self.assertEqual(self.launch(), 1)
        self.assertEqual(run.call_count, 2)
        self.assertIn("无法修复 pip", self.errors.getvalue())

    def test_invalid_port_precedes_setup(self):
        with patch.object(launch_web.subprocess, "run") as run, self.assertRaises(SystemExit):
            self.launch("--port", "65536")
        run.assert_not_called()

    def test_unrelated_venv_directory_is_untouched(self):
        self.venv.mkdir()
        with patch.object(launch_web.subprocess, "run") as run:
            self.assertEqual(self.launch(), 1)
        run.assert_not_called()
        self.assertIn("venv", self.errors.getvalue())
        self.assertFalse(list(self.venv.iterdir()))

    def test_linked_venv_is_never_executed(self):
        self.fake_env()
        elsewhere = self.venv.rename(self.root / "other")
        try:
            self.venv.symlink_to(elsewhere, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("Cannot create directory symlinks on this host")
        with patch.object(launch_web.subprocess, "run") as run:
            self.assertEqual(self.launch(), 1)
        run.assert_not_called()

    def test_incompatible_environment_never_runs_pip(self):
        self.fake_env()
        with patch.object(launch_web.subprocess, "run") as run:
            run.return_value.returncode = 2
            self.assertEqual(self.launch(), 1)
        run.assert_called_once()
        self.assertIn("-c", run.call_args.args[0])

    def test_failed_install_does_not_launch(self):
        self.fake_env()
        with patch.object(launch_web.subprocess, "run") as run:
            run.side_effect = [self.probe(missing=["fastapi"]), subprocess.CalledProcessError(1, "pip")]
            self.assertEqual(self.launch(), 1)
        self.assertEqual(run.call_count, 2)
        self.assertIn("-r", run.call_args.args[0])

    def test_archive_location_uses_project_instead_of_skill_folder(self):
        self.assertEqual(launch_web.default_base(self.root / ".claude/skills/create-ex"),
                         self.root / "exes")
        workspace = self.root / ".openclaw/workspace"
        self.assertEqual(launch_web.default_base(workspace / "skills/create-ex"), workspace / "exes")

    def test_native_wrapper_passes_arguments_from_another_directory(self):
        # Run only a synthetic script. No application, environment or network.
        script = "Start-Web.cmd" if os.name == "nt" else "Start-Web.command"
        entry = self.root / script
        shutil.copyfile(launch_web.ROOT / script, entry)
        (self.root / "launch_web.py").write_text(
            "import json, sys\nprint(json.dumps([sys.flags.isolated, sys.flags.utf8_mode, sys.argv[1:]]))\n",
            encoding="utf-8",
        )
        args = ["--base-dir", "旧 档案", "--no-browser"]
        command = ["sh", str(entry), *args]
        if os.name == "nt":
            # /s discards the outer quotes, keeping both paths quoted.
            command = 'cmd.exe /d /s /c "' + subprocess.list2cmdline([str(entry), *args]) + '"'
        result = subprocess.run(command, cwd=self.root.parent,
                                capture_output=True, check=True, timeout=20, stdin=subprocess.DEVNULL)
        self.assertEqual(json.loads(result.stdout), [1, 1, args])


if __name__ == "__main__":
    unittest.main()
