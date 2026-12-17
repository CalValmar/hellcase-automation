import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class DeploymentTest(unittest.TestCase):
    def test_system_service_uses_dedicated_user_home_and_venv(self):
        service = (ROOT / "systemd" / "system" / "daily-reward.service").read_text()
        self.assertIn("User=hellcase", service)
        self.assertIn("Environment=HOME=/var/lib/hellcase", service)
        self.assertIn(
            "ExecStart=/opt/hellcase-automation/.venv/bin/python "
            "/opt/hellcase-automation/daily_reward.py",
            service,
        )
        self.assertNotIn("Restart=", service)

    def test_setup_accepts_system_mode_without_breaking_user_mode(self):
        setup = (ROOT / "setup.sh").read_text()
        self.assertIn("--system", setup)
        self.assertIn('MODE=system', setup)
        self.assertIn('/etc/systemd/system', setup)
        self.assertIn("git pull --ff-only", setup)
        self.assertIn("systemctl --user daemon-reload", setup)

    def test_venv_is_ignored(self):
        self.assertIn(".venv/", (ROOT / ".gitignore").read_text())

    def test_default_mode_uses_system_interpreter(self):
        setup = (ROOT / "setup.sh").read_text()
        self.assertIn("PYTHON=/usr/bin/python3", setup)

    def test_installer_does_not_clear_timer_state(self):
        setup = (ROOT / "setup.sh").read_text()
        self.assertNotIn("clean --what=state", setup)

    def test_system_mode_checks_other_user_homes(self):
        setup = (ROOT / "setup.sh").read_text()
        self.assertIn("/home/*", setup)

    @unittest.skipIf(os.environ.get("HELLCASE_SKIP_SETUP_INTEGRATION"),
                     "sandbox setup already running")
    def test_system_mode_scans_passwd_homes(self):
        setup = (ROOT / "setup.sh").read_text()
        self.assertIn("getent passwd", setup)

    def test_readme_lxc_commands_run_as_root(self):
        readme = (ROOT / "README.md").read_text()
        self.assertNotIn("sudo ./setup.sh", readme)
        self.assertIn("as root", readme)

    def test_setup_rejects_extra_arguments(self):
        setup = (ROOT / "setup.sh").read_text()
        self.assertIn('"$#" -gt 1', setup)

    def test_config_created_message_says_webhook_optional(self):
        setup = (ROOT / "setup.sh").read_text()
        self.assertIn("webhook is optional", setup)

    def test_services_are_scoped_and_timer_is_shared(self):
        self.assertTrue((ROOT / "systemd" / "user" / "daily-reward.service").is_file())
        self.assertTrue((ROOT / "systemd" / "system" / "daily-reward.service").is_file())
        self.assertTrue((ROOT / "systemd" / "daily-reward.timer").is_file())
        self.assertFalse((ROOT / "systemd" / "system" / "daily-reward.timer").exists())

    def test_setup_copies_shared_timer_for_both_modes(self):
        setup = (ROOT / "setup.sh").read_text()
        self.assertIn('cp "$UNIT_SRC/daily-reward.service" "$UNIT_DIR/"', setup)
        self.assertIn('cp systemd/daily-reward.timer "$UNIT_DIR/"', setup)

    def test_setup_rejects_placeholder_credentials(self):
        setup = (ROOT / "setup.sh").read_text()
        snippet = setup.split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
        with tempfile.TemporaryDirectory() as tmp:
            config = pathlib.Path(tmp) / "config.json"
            config.write_text(json.dumps({"accounts": [{
                "xsrf": "REPLACE_WITH_XSRF_TOKEN",
                "session": "real-session",
            }]}))
            result = subprocess.run([sys.executable, "-c", snippet, str(config)],
                                    capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("REPLACE_", result.stdout + result.stderr)

    def test_setup_rejects_placeholder_webhook(self):
        setup = (ROOT / "setup.sh").read_text()
        snippet = setup.split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
        with tempfile.TemporaryDirectory() as tmp:
            config = pathlib.Path(tmp) / "config.json"
            config.write_text(json.dumps({
                "discord_webhook_url": "REPLACE_WITH_WEBHOOK",
                "accounts": [{"xsrf": "real", "session": "real"}],
            }))
            result = subprocess.run([sys.executable, "-c", snippet, str(config)],
                                    capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("REPLACE_", result.stdout + result.stderr)

    def test_timer_runs_hourly_with_bounded_jitter(self):
        timer = (ROOT / "systemd" / "daily-reward.timer").read_text()
        self.assertIn("OnCalendar=*-*-* *:00:00 UTC", timer)
        self.assertIn("RandomizedDelaySec=30m", timer)
        self.assertIn("Persistent=true", timer)
        self.assertIn("AccuracySec=1s", timer)
        self.assertIn("Unit=daily-reward.service", timer)

    def test_setup_rejects_both_unit_types_in_the_other_mode(self):
        setup = (ROOT / "setup.sh").read_text()
        self.assertIn('"$home/.config/systemd/user/daily-reward.service"', setup)
        self.assertIn('SYSTEM_UNIT_DIR="${HELLCASE_SYSTEM_UNIT_DIR:-/etc/systemd/system}"', setup)
        self.assertIn('"$SYSTEM_UNIT_DIR/daily-reward.service"', setup)

    def sandbox_setup(self, extra_env=None, id_as_root=False, repo_name="repo"):
        tmp = tempfile.mkdtemp(prefix="hellcase-setup-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = pathlib.Path(tmp)
        repo = root / repo_name
        shutil.copytree(ROOT, repo,
                        ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__"))
        home = root / "home"
        config_dir = home / ".config" / "hellcase-automation"
        config_dir.mkdir(parents=True)
        (config_dir / "config.json").write_text(json.dumps({
            "discord_webhook_url": "",
            "accounts": [{"username": "Alice", "xsrf": "real", "session": "real"}],
        }))
        bin_dir = root / "bin"
        bin_dir.mkdir()
        scripts = {
            "git": "#!/bin/sh\nexit 0\n",
            "systemctl": "#!/bin/sh\ncase \" $* \" in\n  *' is-active '*) exit 1 ;;\nesac\nexit 0\n",
            "sudo": "#!/bin/sh\nexec \"$@\"\n",
            "loginctl": "#!/bin/sh\nexit 0\n",
        }
        uid = "0" if id_as_root else "1000"
        name = "root" if id_as_root else "testuser"
        scripts["id"] = (
            "#!/bin/sh\n"
            f"case \"$1\" in\n"
            f"  -un|-nu) echo {name} ;;\n"
            f"  -u) echo {uid} ;;\n"
            f"  *) echo {name} ;;\n"
            "esac\n"
        )
        for name, body in scripts.items():
            script = bin_dir / name
            script.write_text(body)
            script.chmod(0o755)
        system_unit_dir = root / "etc-systemd-system"
        system_unit_dir.mkdir()
        env = os.environ.copy()
        env.update({
            "HOME": str(home),
            "PATH": str(bin_dir) + os.pathsep + env.get("PATH", ""),
            "NO_COLOR": "1",
            "PIP_NO_INDEX": "1",
            "PIP_BREAK_SYSTEM_PACKAGES": "1",
            "HELLCASE_SKIP_SETUP_INTEGRATION": "1",
            "HELLCASE_SYSTEM_UNIT_DIR": str(system_unit_dir),
        })
        if extra_env:
            env.update(extra_env)
        result = subprocess.run(["bash", str(repo / "setup.sh")], cwd=str(repo),
                                env=env, capture_output=True, text=True)
        return result, home, repo

    @unittest.skipIf(os.environ.get("HELLCASE_SKIP_SETUP_INTEGRATION"),
                     "sandbox setup already running")
    def test_user_setup_installs_service_from_current_checkout(self):
        result, home, repo = self.sandbox_setup()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        service = (home / ".config" / "systemd" / "user" /
                   "daily-reward.service").read_text()
        self.assertIn(f'ExecStart=/usr/bin/python3 "{repo}/daily_reward.py"', service)
        self.assertNotIn("%h/Documents/PERSO", service)

    @unittest.skipIf(os.environ.get("HELLCASE_SKIP_SETUP_INTEGRATION"),
                     "sandbox setup already running")
    def test_user_setup_handles_ampersand_in_checkout_path(self):
        result, home, repo = self.sandbox_setup(repo_name="a&b")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        service = (home / ".config" / "systemd" / "user" /
                   "daily-reward.service").read_text()
        self.assertIn(f'ExecStart=/usr/bin/python3 "{repo}/daily_reward.py"', service)

    @unittest.skipIf(os.environ.get("HELLCASE_SKIP_SETUP_INTEGRATION"),
                     "sandbox setup already running")
    def test_user_setup_refuses_to_run_as_root(self):
        result, _, _ = self.sandbox_setup(id_as_root=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("use --system", result.stdout + result.stderr)

    def test_config_validator_rejects_non_object_accounts(self):
        setup = (ROOT / "setup.sh").read_text()
        snippet = setup.split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
        with tempfile.TemporaryDirectory() as tmp:
            config = pathlib.Path(tmp) / "config.json"
            config.write_text(json.dumps({"accounts": ["oops"]}))
            result = subprocess.run([sys.executable, "-c", snippet, str(config)],
                                    capture_output=True, text=True)
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("accounts", output)
        self.assertNotIn("AttributeError", output)

    def test_mode_switch_message_requires_removing_unit_files(self):
        setup = (ROOT / "setup.sh").read_text()
        self.assertIn("remove the user unit files", setup)
        self.assertIn("remove the system unit files", setup)

    @unittest.skipIf(os.environ.get("HELLCASE_SKIP_SETUP_INTEGRATION"),
                     "sandbox setup already running")
    def test_system_setup_chowns_existing_state_leftovers_without_creating_them(self):
        tmp = tempfile.mkdtemp(prefix="hellcase-setup-system-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = pathlib.Path(tmp)
        repo = root / "repo"
        shutil.copytree(ROOT, repo,
                        ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__"))
        home = root / "home"
        config_dir = home / ".config" / "hellcase-automation"
        config_dir.mkdir(parents=True)
        (config_dir / "config.json").write_text(json.dumps({
            "discord_webhook_url": "",
            "accounts": [{"username": "Alice", "xsrf": "real", "session": "real"}],
        }))
        state_dir = home / ".local" / "state" / "hellcase-automation"
        state_dir.mkdir(parents=True)
        existing = ["daily-reward.lock", "history.json.corrupt", "history.json.tmp"]
        for name in existing:
            (state_dir / name).write_text("x")
        bin_dir = root / "bin"
        bin_dir.mkdir()
        chown_log = root / "chown.log"
        python = shlex.quote(sys.executable)
        log = shlex.quote(str(chown_log))
        scripts = {
            "git": "#!/bin/sh\nexit 0\n",
            "systemctl": (
                "#!/bin/sh\n"
                "case \" $* \" in\n"
                "  *' is-active '*) exit 1 ;;\n"
                "esac\n"
                "exit 0\n"
            ),
            "sudo": "#!/bin/sh\nexec \"$@\"\n",
            "loginctl": "#!/bin/sh\nexit 0\n",
            "id": (
                "#!/bin/sh\n"
                "case \"$1\" in\n"
                "  -u) echo 0 ;;\n"
                "  *) echo root ;;\n"
                "esac\n"
            ),
            "python3": (
                "#!/bin/sh\n"
                "case \" $* \" in\n"
                "  *'-m venv'*|*'-m pip'*) exit 0 ;;\n"
                "esac\n"
                f"exec {python} \"$@\"\n"
            ),
            "install": (
                "#!/bin/sh\n"
                "while [ \"$#\" -gt 0 ]; do\n"
                "  case \"$1\" in\n"
                "    -d) shift ;;\n"
                "    -m|-o|-g) shift 2 ;;\n"
                "    *) mkdir -p \"$1\"; shift ;;\n"
                "  esac\n"
                "done\n"
            ),
            "chown": f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> {log}\n",
        }
        for name, body in scripts.items():
            script = bin_dir / name
            script.write_text(body)
            script.chmod(0o755)
        venv_python = repo / ".venv" / "bin" / "python"
        venv_python.parent.mkdir(parents=True)
        venv_python.write_text(scripts["python3"])
        venv_python.chmod(0o755)
        unit_dir = root / "etc-systemd-system"
        unit_dir.mkdir()
        setup = repo / "setup.sh"
        text = setup.read_text()
        text = text.replace("SERVICE_HOME=/var/lib/hellcase", 'SERVICE_HOME="$HOME"')
        text = text.replace("UNIT_DIR=/etc/systemd/system", 'UNIT_DIR="$HOME/etc-systemd-system"')
        text = text.replace('[ "$PWD" = /opt/hellcase-automation ] || {', ': || {')
        text = text.replace(
            "for home in /home/* /root /var/lib/hellcase $(getent passwd | cut -d: -f6); do",
            "for home in /home/*does-not-exist*; do")
        setup.write_text(text)
        env = os.environ.copy()
        env.update({
            "HOME": str(home),
            "PATH": str(bin_dir) + os.pathsep + env.get("PATH", ""),
            "NO_COLOR": "1",
            "HELLCASE_SKIP_SETUP_INTEGRATION": "1",
            "HELLCASE_SYSTEM_UNIT_DIR": str(unit_dir),
        })
        result = subprocess.run(["bash", str(setup), "--system"], cwd=str(repo),
                                env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = chown_log.read_text().splitlines() if chown_log.exists() else []
        for name in existing:
            self.assertTrue(any(line.endswith(f" {state_dir / name}") for line in calls), name)
        self.assertFalse(any(line.endswith(f" {state_dir / 'state.json.tmp'}") for line in calls))
