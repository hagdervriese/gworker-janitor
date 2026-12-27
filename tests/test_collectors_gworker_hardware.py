"""Mocked unit tests for gWorker Stack and Hardware/Cooling Layer 1 collectors."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from gworker_janitor.collectors.gworker import (
    collect_appima_status,
    collect_chrome_version,
    collect_docker_portainer,
    collect_gworker_category,
    collect_gworker_update_timer,
    collect_krdp_and_ufw,
    collect_local_llm,
    collect_xchange_share,
)
from gworker_janitor.collectors.hardware import collect_nvme_health, collect_sensors
from gworker_janitor.collectors.storage import collect_docker_storage
from gworker_janitor.core.command import CommandResult
from gworker_janitor.core.models import Severity
from gworker_janitor.core.runtime_env import load_runtime_env, parse_runtime_env


def _mock_runner(mapping: dict[tuple[str, ...], CommandResult]):
    def _run(args, *, timeout=8.0, env_extra=None):
        key = tuple(args)
        if key in mapping:
            return mapping[key]
        return CommandResult(list(args), 1, "", f"unmocked: {args}")

    return _run


SENSORS_SAMPLE = {
    "k10temp-pci-00c3": {
        "Adapter": "PCI adapter",
        "Tctl": {"temp1_input": 35.5},
    },
    "nvme-pci-0100": {
        "Adapter": "PCI adapter",
        "Composite": {
            "temp1_input": 32.0,
            "temp1_max": 81.85,
            "temp1_crit": 84.85,
        },
        "Sensor 1": {
            "temp2_input": 33.0,
            "temp2_max": 65261.85,  # bogus firmware value must be ignored
            "temp2_min": -273.15,
        },
    },
    "amdgpu-pci-2b00": {
        "Adapter": "PCI adapter",
        "edge": {"temp1_input": 42.0, "temp1_crit": 94.0},
        "fan1": {"fan1_input": 1624.0},
    },
}


class TestGWorkerAndHardwareCollectors(unittest.TestCase):
    def test_krdp_and_ufw_healthy_and_firewall_down(self) -> None:
        healthy = _mock_runner(
            {
                ("systemctl", "is-active", "ufw.service"): CommandResult([], 0, "active\n", ""),
                ("systemctl", "is-enabled", "ufw.service"): CommandResult([], 0, "enabled\n", ""),
                ("systemctl", "--user", "is-active", "app-org.kde.krdpserver.service"): CommandResult([], 0, "active\n", ""),
                ("systemctl", "--user", "is-enabled", "app-org.kde.krdpserver.service"): CommandResult([], 0, "enabled\n", ""),
            }
        )
        self.assertEqual(collect_krdp_and_ufw(healthy).severity, Severity.GREEN)

        ufw_down = _mock_runner(
            {
                ("systemctl", "is-active", "ufw.service"): CommandResult([], 3, "inactive\n", ""),
                ("systemctl", "is-enabled", "ufw.service"): CommandResult([], 1, "disabled\n", ""),
                ("systemctl", "--user", "is-active", "app-org.kde.krdpserver.service"): CommandResult([], 0, "active\n", ""),
                ("systemctl", "--user", "is-enabled", "app-org.kde.krdpserver.service"): CommandResult([], 0, "enabled\n", ""),
            }
        )
        res = collect_krdp_and_ufw(ufw_down)
        self.assertEqual(res.severity, Severity.RED)
        self.assertTrue(res.remediations[0].requires_snapper_checkpoint)

    def test_docker_portainer_running(self) -> None:
        ps_cmd = (
            "docker",
            "ps",
            "-a",
            "--filter",
            "name=^/portainer$",
            "--format",
            "{{.Names}}\t{{.Image}}\t{{.State}}\t{{.Status}}",
        )
        runner = _mock_runner(
            {
                ("systemctl", "is-active", "docker.service"): CommandResult([], 0, "active\n", ""),
                ps_cmd: CommandResult(
                    [], 0, "portainer\tportainer/portainer-ce:lts\trunning\tUp 2 hours\n", ""
                ),
            }
        )
        res = collect_docker_portainer(runner)
        self.assertEqual(res.severity, Severity.GREEN)
        self.assertIn("Portainer running", res.summary)

    def test_gworker_update_timer_active(self) -> None:
        show_cmd = (
            "systemctl",
            "show",
            "gworker-update.service",
            "-p",
            "Result",
            "-p",
            "ExecMainStatus",
            "-p",
            "ExecMainExitTimestamp",
        )
        runner = _mock_runner(
            {
                ("systemctl", "is-active", "gworker-update.timer"): CommandResult([], 0, "active\n", ""),
                ("systemctl", "is-enabled", "gworker-update.timer"): CommandResult([], 0, "enabled\n", ""),
                show_cmd: CommandResult([], 0, "Result=success\nExecMainStatus=0\nExecMainExitTimestamp=Sun 2026-12-06\n", ""),
            }
        )
        res = collect_gworker_update_timer(runner, log_path="/nonexistent/log")
        self.assertEqual(res.severity, Severity.GREEN)

    def test_chrome_version_outdated(self) -> None:
        runner = _mock_runner(
            {("pacman", "-Q", "google-chrome"): CommandResult([], 0, "google-chrome 158.0.8127.107-1\n", "")}
        )
        api_json = json.dumps({"versions": [{"version": "159.0.8200.12"}]})
        res = collect_chrome_version(runner, fetch_fn=lambda _url: api_json)
        self.assertEqual(res.severity, Severity.YELLOW)
        self.assertEqual(res.remediations[0].commands, ["gworker-update-chrome --if-needed"])

    def test_appima_status_with_update(self) -> None:
        runner = _mock_runner(
            {
                ("/home/hag/Apps/appima.AppImage", "list"): CommandResult(
                    [], 0, "appima v0.2.5 [github]\nantigravity v2.38.0 [local]\n", ""
                ),
                ("/home/hag/Apps/appima.AppImage", "check"): CommandResult(
                    [], 0, "appima: v0.2.5 -> v0.2.6 (update available)\n", ""
                ),
            }
        )
        res = collect_appima_status(runner, appima_bin="/home/hag/Apps/appima.AppImage")
        self.assertEqual(res.severity, Severity.YELLOW)
        self.assertEqual(res.details["managed_count"], 2)
        self.assertEqual(len(res.remediations), 1)

    def test_sensors_normal_and_overheating(self) -> None:
        runner = _mock_runner(
            {("sensors", "-j"): CommandResult(["sensors", "-j"], 0, json.dumps(SENSORS_SAMPLE), "")}
        )
        res = collect_sensors(runner)
        self.assertEqual(res.severity, Severity.GREEN)
        self.assertIn("CPU 35.5°C", res.summary)
        self.assertIn("GPU 42.0°C", res.summary)
        self.assertIn("1624 RPM", res.summary)

        hot = json.loads(json.dumps(SENSORS_SAMPLE))
        hot["k10temp-pci-00c3"]["Tctl"]["temp1_input"] = 95.0
        runner_hot = _mock_runner(
            {("sensors", "-j"): CommandResult(["sensors", "-j"], 0, json.dumps(hot), "")}
        )
        self.assertEqual(collect_sensors(runner_hot).severity, Severity.RED)

    def test_nvme_health_sysfs_and_smart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            nvme0 = Path(tmp) / "nvme0"
            nvme0.mkdir()
            (nvme0 / "model").write_text("Samsung SSD 990 PRO", encoding="utf-8")
            (nvme0 / "firmware_rev").write_text("4B2QJXD7", encoding="utf-8")
            (nvme0 / "state").write_text("live", encoding="utf-8")

            smart_json = json.dumps({"critical_warning": 0, "percentage_used": 5, "media_errors": 0})
            runner = _mock_runner(
                {("nvme", "smart-log", "/dev/nvme0", "-o", "json"): CommandResult([], 0, smart_json, "")}
            )
            res = collect_nvme_health(runner, sys_nvme_dir=tmp)
            self.assertEqual(res.severity, Severity.GREEN)
            self.assertEqual(res.details["devices"][0]["smart"]["percentage_used"], 5)

    def test_runtime_env_parsing_and_optional_flags_false_skip_checks(self) -> None:
        raw = """
        # gWorker runtime profile
        GWORKER_INSTALL_DOCKER="false"
        GWORKER_INSTALL_PORTAINER="false"
        GWORKER_ENABLE_HEADLESS_RDP="false"
        GWORKER_ENABLE_XCHANGE_SHARE="false"
        GWORKER_INSTALL_LOCAL_LLM="false"
        GWORKER_INSTALL_APPIMA="false"
        """
        env = parse_runtime_env(raw)
        self.assertEqual(env["GWORKER_INSTALL_DOCKER"], "false")

        called: list[tuple[str, ...]] = []

        def tracking_runner(args, *, timeout=8.0, env_extra=None):
            key = tuple(args)
            called.append(key)
            if key == ("systemctl", "is-active", "ufw.service"):
                return CommandResult(list(args), 0, "active\n", "")
            if key == ("systemctl", "is-enabled", "ufw.service"):
                return CommandResult(list(args), 0, "enabled\n", "")
            return CommandResult(list(args), 1, "", "unexpected")

        # Docker, Portainer, Xchange, Local LLM, appima all skipped cleanly without calling systemctl/docker
        self.assertIsNone(collect_docker_portainer(tracking_runner, runtime_env=env))
        self.assertIsNone(collect_docker_storage(tracking_runner, runtime_env=env))
        self.assertIsNone(collect_xchange_share(tracking_runner, runtime_env=env))
        self.assertIsNone(collect_local_llm(tracking_runner, runtime_env=env))
        self.assertIsNone(collect_appima_status(tracking_runner, runtime_env=env))
        self.assertEqual(called, [])

        # KRDP skipped, UFW still checked
        krdp_ufw = collect_krdp_and_ufw(tracking_runner, runtime_env=env)
        assert krdp_ufw is not None
        self.assertEqual(krdp_ufw.severity, Severity.GREEN)
        self.assertTrue(krdp_ufw.details["krdp_skipped"])
        self.assertEqual(krdp_ufw.title, "Firewall (UFW)")
        self.assertFalse(any("krdpserver" in " ".join(c) for c in called))

    def test_docker_enabled_without_portainer(self) -> None:
        env = {"GWORKER_INSTALL_DOCKER": "true", "GWORKER_INSTALL_PORTAINER": "false"}
        runner = _mock_runner(
            {
                ("systemctl", "show", "-p", "LoadState", "--value", "docker.service"): CommandResult(
                    [], 0, "loaded\n", ""
                ),
                ("systemctl", "is-active", "docker.service"): CommandResult([], 0, "active\n", ""),
            }
        )
        res = collect_docker_portainer(runner, runtime_env=env)
        assert res is not None
        self.assertEqual(res.severity, Severity.GREEN)
        self.assertTrue(res.details["portainer_skipped"])
        self.assertEqual(res.title, "Docker")

    def test_load_state_not_found_fallback_skips_missing_units(self) -> None:
        # Empty runtime_env (missing file / missing keys) -> falls back to LoadState == not-found
        runner = _mock_runner(
            {
                ("systemctl", "show", "-p", "LoadState", "--value", "docker.service"): CommandResult(
                    [], 0, "not-found\n", ""
                ),
                ("systemctl", "show", "-p", "LoadState", "--value", "gworker-update.timer"): CommandResult(
                    [], 0, "not-found\n", ""
                ),
                ("systemctl", "show", "-p", "LoadState", "--value", "smb.service"): CommandResult(
                    [], 0, "not-found\n", ""
                ),
                ("systemctl", "show", "-p", "LoadState", "--value", "ollama.service"): CommandResult(
                    [], 0, "not-found\n", ""
                ),
                (
                    "systemctl",
                    "--user",
                    "show",
                    "-p",
                    "LoadState",
                    "--value",
                    "app-org.kde.krdpserver.service",
                ): CommandResult([], 0, "not-found\n", ""),
                ("systemctl", "show", "-p", "LoadState", "--value", "ufw.service"): CommandResult(
                    [], 0, "loaded\n", ""
                ),
                ("systemctl", "is-active", "ufw.service"): CommandResult([], 0, "active\n", ""),
                ("systemctl", "is-enabled", "ufw.service"): CommandResult([], 0, "enabled\n", ""),
            }
        )
        self.assertIsNone(collect_docker_portainer(runner, runtime_env={}))
        self.assertIsNone(collect_docker_storage(runner, runtime_env={}))
        self.assertIsNone(collect_gworker_update_timer(runner))
        self.assertIsNone(collect_xchange_share(runner, runtime_env={}))
        self.assertIsNone(collect_local_llm(runner, runtime_env={}))

        krdp_ufw = collect_krdp_and_ufw(runner, runtime_env={})
        assert krdp_ufw is not None
        self.assertEqual(krdp_ufw.severity, Severity.GREEN)
        self.assertTrue(krdp_ufw.details["krdp_skipped"])

    def test_optional_xchange_and_local_llm_monitored_when_enabled(self) -> None:
        env = {"GWORKER_ENABLE_XCHANGE_SHARE": "true", "GWORKER_INSTALL_LOCAL_LLM": "true"}
        runner = _mock_runner(
            {
                ("systemctl", "show", "-p", "LoadState", "--value", "smb.service"): CommandResult(
                    [], 0, "loaded\n", ""
                ),
                ("systemctl", "is-active", "smb.service"): CommandResult([], 0, "active\n", ""),
                ("systemctl", "is-enabled", "smb.service"): CommandResult([], 0, "enabled\n", ""),
                ("systemctl", "show", "-p", "LoadState", "--value", "ollama.service"): CommandResult(
                    [], 0, "loaded\n", ""
                ),
                ("systemctl", "is-active", "ollama.service"): CommandResult([], 3, "inactive\n", ""),
                ("systemctl", "is-enabled", "ollama.service"): CommandResult([], 0, "enabled\n", ""),
            }
        )
        smb = collect_xchange_share(runner, runtime_env=env)
        assert smb is not None
        self.assertEqual(smb.severity, Severity.GREEN)

        llm = collect_local_llm(runner, runtime_env=env)
        assert llm is not None
        self.assertEqual(llm.severity, Severity.YELLOW)
        self.assertEqual(llm.remediations[0].commands, ["systemctl enable --now ollama.service"])

    def test_load_runtime_env_missing_file_returns_empty(self) -> None:
        self.assertEqual(load_runtime_env("/nonexistent/gworker/runtime.env"), {})

    def test_gworker_category_omits_disabled_services(self) -> None:
        env = {
            "GWORKER_INSTALL_DOCKER": "false",
            "GWORKER_INSTALL_PORTAINER": "false",
            "GWORKER_ENABLE_HEADLESS_RDP": "false",
            "GWORKER_ENABLE_XCHANGE_SHARE": "false",
            "GWORKER_INSTALL_LOCAL_LLM": "false",
            "GWORKER_INSTALL_APPIMA": "false",
            "GWORKER_INSTALL_GOOGLE_CHROME": "false",
        }
        runner = _mock_runner(
            {
                ("systemctl", "show", "-p", "LoadState", "--value", "ufw.service"): CommandResult(
                    [], 0, "loaded\n", ""
                ),
                ("systemctl", "is-active", "ufw.service"): CommandResult([], 0, "active\n", ""),
                ("systemctl", "is-enabled", "ufw.service"): CommandResult([], 0, "enabled\n", ""),
                ("systemctl", "show", "-p", "LoadState", "--value", "gworker-update.timer"): CommandResult(
                    [], 0, "not-found\n", ""
                ),
            }
        )
        cat = collect_gworker_category(runner=runner, offline=True, runtime_env=env)
        self.assertEqual([c.id for c in cat.checks], ["gworker.krdp_ufw"])
        self.assertEqual(cat.severity, Severity.GREEN)


if __name__ == "__main__":
    unittest.main()
