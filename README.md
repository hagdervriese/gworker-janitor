# gworker-janitor

Minimalist **Arch Linux System Janitor & Health Command Center** tailored for **gWorker** workstations (pure Arch Linux `linux-lts`, KDE Plasma 6 Wayland, Btrfs + Snapper + `grub-btrfs`, Docker + Portainer CE, KRDP, `ufw`, Google Chrome via `gworker-update-chrome`, and `~/Apps` managed by `appima`).

Combines **fast, deterministic, read-only local health checks** (pure Python 3 stdlib, zero AI tokens) with **[Antigravity CLI (`agy`)](https://antigravity.google/docs/cli/reference)** as an on-demand Arch sysadmin co-pilot.

---

## Architecture: Two Layers, Zero Waste

### Layer 1 — Deterministic Read-Only Health Collector (Zero AI Tokens)
Runs concurrently in ~1–2 seconds with `LC_ALL=C` (locale-independent) and **zero third-party dependencies**:

- **Arch Maintenance:** pending updates (`checkupdates`), **Arch News RSS** manual-intervention advisories, orphan packages (`pacman -Qdtq`), `.pacnew` / `.pacsave` files under `/etc`, pacman cache size, and running vs. installed `linux-lts` kernel mismatch (reboot needed).
- **System & Logs:** failed `systemd` system and user units (`systemctl --failed`), deduplicated boot error entries (`journalctl -b -p err`).
- **Storage, Btrfs & Snapper:** `/boot`, `/`, `/home` disk usage, Btrfs allocation/metadata usage (`btrfs filesystem usage /`), Snapper snapshot count (`snapper -c root list`), `journalctl --disk-usage`, and Docker reclaimable space (`docker system df`).
- **gWorker Stack:** `app-org.kde.krdpserver.service` + `ufw.service`, Docker + Portainer CE container state, `gworker-update.timer` + last run result, Google Chrome installed vs. Google's official Linux stable release API, and `appima` (`~/Apps/appima*.AppImage`) managed apps & updates.
- **Hardware & Cooling:** CPU / GPU / NVMe temperatures and fans (`sensors -j`) and NVMe controller health (`/sys/class/nvme` + optional `nvme smart-log`).

### Layer 2 — Antigravity CLI (`agy`) Co-Pilot (On-Demand)
- Feeds **only the compact JSON health report** (plus optional on-demand `.pacnew` unified diffs) into `agy` using official headless structured output flags:
  ```bash
  agy -p "<compact-prompt>" --output-format json --json-schema "<schema>" --disable-slash-commands --print-timeout 120s
  ```
- Returns plain-English triage, prioritized explanations, and reviewable safe fix proposals while tracking token usage and `conversation_id`.
- Includes one-click **"Open in `agy` (Konsole)"** handoff (`agy --conversation <id>` or `agy -i`) for deeper interactive troubleshooting.

---

## Safety Guardrails (Non-Negotiable)

1. **Layer 1 & Background Watcher are 100% read-only** and run without root privileges.
2. **Never auto-runs destructive or root-level fixes silently** — every remediation action renders its exact shell commands verbatim and requires explicit confirmation before executing via `pkexec` or an interactive Konsole window.
3. **Automatic Snapper Checkpoints** — before executing system-level fixes (package cleanup, `.pacnew` merges, service changes), offers/creates a named Snapper snapshot (`snapper -c root create -d "pre-janitor: ..."`) so every change is reversible from GRUB.

---

## Two User-Facing Surfaces

### 1. Native Qt 6 (`PySide6`) Command Center GUI
Inherits your native KDE Plasma 6 Breeze Light / Dark palette with a **1/3 Results Overview · 2/3 Co-Pilot** layout:
- Green / Yellow / Red health cards with expandable details
- One-click **Scan Now** (online or `--offline`)
- **Build Janitor Report** (`agy`) triage panel + **"Open in `agy` (Konsole)"** handoff
- Reviewable **Review Fixes** dialog with exact command preview and Snapper checkpoint toggle
- **Installed Apps** review dialog (graphical apps only, silently sorted least-used first via KDE Plasma activity data, single-app Uninstall with Snapper checkpoint and automatic health re-scan)
- Built-in **Language** switcher (`Auto` / `English` / `Deutsch`) covering GUI, CLI, KDE notifications, and `agy` replies
- Built-in **Watcher** cadence selector (`Off` / `Daily` / `Weekly`)

### 2. Quiet Background Watcher (`systemd --user`)
Optional `systemd --user` oneshot timer (`off` / `daily` / `weekly`, **zero idle RAM**, **zero AI tokens**) that runs Layer 1 only and sends a native KDE desktop notification (`notify-send`) **only when Yellow or Red issues are detected** (completely silent when Green).

---

## Installation & Usage

### AppImage (Recommended — Managed via `appima`)
Download `gworker-janitor-<version>-x86_64.AppImage` from GitHub Releases or install directly with `appima`:

```bash
~/Apps/appima.AppImage install https://github.com/hagdervriese/gworker-janitor
```

### From Source (CLI requires Python 3.11+ stdlib only; GUI uses PySide6)
```bash
# CLI (zero dependencies)
python3 -m gworker_janitor scan
python3 -m gworker_janitor scan --json
python3 -m gworker_janitor scan --offline

# Layer 2 AI triage with Antigravity CLI (`agy`)
python3 -m gworker_janitor triage
python3 -m gworker_janitor triage --pacnew /etc/mkinitcpio.conf.pacnew --ask "Is this merge safe?"

# Interactive Konsole handoff
python3 -m gworker_janitor open-agy

# Quiet background watcher (zero idle RAM, zero tokens)
python3 -m gworker_janitor service enable daily   # or: weekly
python3 -m gworker_janitor service status
python3 -m gworker_janitor service disable

# Manage user-defined boot journal ignore patterns (substring or re:<regex>)
python3 -m gworker_janitor ignore list
python3 -m gworker_janitor ignore add "Unsupported screen format RA24"
python3 -m gworker_janitor ignore remove 1

# Launch Qt 6 Command Center GUI (requires PySide6 / Arch `pyside6`)
python3 -m gworker_janitor gui
```

### Installing `agy` (Antigravity CLI)
If `agy` is not yet installed on your workstation:
```bash
curl -fsSL https://antigravity.google/cli/install.sh | bash
agy   # authenticate once
```

---

## Development & Testing

All parsers, collectors, `agy` envelope handlers, Snapper execution plans, and watcher units are unit-tested with mocked command outputs (never touching your live system):

```bash
python3 -m unittest discover -s tests -v
```

To build a standalone AppImage locally (requires `uv` and `appimagetool`):
```bash
./packaging/appimage/build_appimage.sh
```

---

## License

Licensed under the [GNU General Public License v3.0](LICENSE).
