from __future__ import annotations

import os
import stat
import subprocess
import textwrap
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class InstallScriptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmp_path = Path(self.tmp.name)
        self.home = self.tmp_path / "home"
        self.data = self.tmp_path / "data"
        self.config = self.tmp_path / "config"
        self.bin = self.tmp_path / "bin"
        self.cache = self.tmp_path / "cache"
        self.runtime = self.tmp_path / "runtime"
        self.fakebin = self.tmp_path / "fakebin"
        for path in (self.home, self.config, self.bin, self.cache, self.runtime, self.fakebin):
            path.mkdir(parents=True)
        self.log = self.tmp_path / "systemctl.log"
        self.marker = self.tmp_path / "service.active"
        self.state = self.runtime / "host.json"

        self._write_fake(
            "systemctl",
            """
            #!/usr/bin/env bash
            printf '%s\\n' "$*" >> "$FAKE_SYSTEMCTL_LOG"
            case " $* " in
              *" is-active --quiet "*) [ -f "$FAKE_SYSTEMCTL_MARKER" ] && exit 0 || exit 3 ;;
              *" start dsh-desktop-host.service"*|*" restart dsh-desktop-host.service"*)
                  touch "$FAKE_SYSTEMCTL_MARKER"
                  mkdir -p "$(dirname "$FAKE_HOST_STATE")"
                  printf '{"version":2,"url":"http://127.0.0.1:3088/?token=fake-background-token","port":3088,"profile":"web","dsh_home":"%s","service_pid":12345,"started_at":1.0}\\n' "$HOME/.dsh" > "$FAKE_HOST_STATE"
                  chmod 600 "$FAKE_HOST_STATE"
                  exit 0 ;;
              *" disable --now "*"dsh-desktop-host.service"*) rm -f "$FAKE_SYSTEMCTL_MARKER"; exit 0 ;;
              *" enable "*"dsh-desktop-host.service"*) exit 0 ;;
              *" daemon-reload"*) exit 0 ;;
            esac
            exit 0
            """,
        )
        for helper in ("update-desktop-database", "gtk-update-icon-cache", "kbuildsycoca6"):
            self._write_fake(helper, "#!/usr/bin/env bash\nexit 0\n")

    def _write_fake(self, name: str, source: str) -> None:
        path = self.fakebin / name
        path.write_text(textwrap.dedent(source).lstrip(), encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def _env(self) -> dict[str, str]:
        env = os.environ.copy()
        env.update(
            {
                "HOME": str(self.home),
                "XDG_DATA_HOME": str(self.data),
                "XDG_CONFIG_HOME": str(self.config),
                "XDG_BIN_HOME": str(self.bin),
                "XDG_CACHE_HOME": str(self.cache),
                "XDG_RUNTIME_DIR": str(self.runtime),
                "DSH_DESKTOP_RUNTIME_DIR": str(self.runtime),
                "FAKE_SYSTEMCTL_LOG": str(self.log),
                "FAKE_SYSTEMCTL_MARKER": str(self.marker),
                "FAKE_HOST_STATE": str(self.state),
                "PATH": f"{self.fakebin}:{env.get('PATH', '')}",
            }
        )
        return env

    def test_install_with_service_and_uninstall(self):
        env = self._env()
        install = subprocess.run(
            [str(ROOT / "install.sh"), "--with-service"],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(install.returncode, 0, install.stderr)
        install_dir = self.data / "deepseek-harness-desktop"
        self.assertTrue((install_dir / "bin" / "dsh-desktop").is_file())
        self.assertTrue((install_dir / "bin" / "dsh-desktop-host").is_file())
        self.assertTrue(os.access(install_dir / "bin" / "dsh-desktop-host", os.X_OK))
        self.assertTrue((self.bin / "dsh-desktop").is_symlink())
        for asset in ("tray-icon-256.png", "tray-icon-256-attention.png"):
            self.assertTrue((install_dir / "assets" / asset).is_file(), asset)

        unit = self.config / "systemd" / "user" / "dsh-desktop-host.service"
        self.assertTrue(unit.is_file())
        unit_text = unit.read_text(encoding="utf-8")
        self.assertIn(f'ExecStart="{install_dir}/bin/dsh-desktop-host"', unit_text)
        self.assertIn("--port 3088 --profile web --cwd %h", unit_text)
        self.assertIn("Restart=on-failure", unit_text)
        self.assertTrue(self.state.exists())
        autostart = self.config / "autostart" / "dev.harness.DshDesktop.desktop"
        autostart.parent.mkdir(parents=True)
        autostart.write_text("[Desktop Entry]\nType=Application\n", encoding="utf-8")
        calls = self.log.read_text(encoding="utf-8")
        self.assertIn("enable dsh-desktop-host.service", calls)
        self.assertIn("start dsh-desktop-host.service", calls)

        version = subprocess.run(
            [str(install_dir / "bin" / "dsh-desktop"), "--version"],
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(version.returncode, 0, version.stderr)
        self.assertIn("dsh-desktop 0.4.3", version.stdout)

        uninstall = subprocess.run(
            [str(ROOT / "uninstall.sh")],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(uninstall.returncode, 0, uninstall.stderr)
        self.assertFalse(install_dir.exists())
        self.assertFalse((self.bin / "dsh-desktop").exists())
        self.assertFalse(unit.exists())
        self.assertFalse(self.state.exists())
        self.assertFalse(autostart.exists())
        calls = self.log.read_text(encoding="utf-8")
        self.assertIn("disable --now dsh-desktop-host.service", calls)

    def test_install_without_service_does_not_install_unit(self):
        env = self._env()
        install = subprocess.run(
            [str(ROOT / "install.sh")],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(install.returncode, 0, install.stderr)
        self.assertFalse(
            (self.config / "systemd" / "user" / "dsh-desktop-host.service").exists()
        )
        self.assertFalse(self.log.exists())
        self.assertFalse(self.state.exists())


if __name__ == "__main__":
    unittest.main()
