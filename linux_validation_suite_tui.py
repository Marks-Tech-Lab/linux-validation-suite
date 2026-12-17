#!/usr/bin/env python3
"""Optional Textual TUI launcher for Linux Validation Suite.

The CLI remains the stable entrypoint. The Textual app implementation lives in
``Modules/lvs_tui_app.py`` so this file stays a small optional-dependency
launcher.
"""

from __future__ import annotations

import sys

from Modules.linux_validation_suite_service import SuiteAppService
from Modules.lvs_cli_compat import BackRequested
from Modules.lvs_cli_input import TerminalInputAdapter
from Modules.lvs_privileged import SESSION_PRIVILEGE_CHOICES, SESSION_PRIVILEGE_PROMPT


def _print_missing_textual_message() -> None:
    print("Textual is not installed.")
    print("Run the repository setup, then run this file again:")
    print("  ./scripts/setup_venv.sh")
    print("Launch with:")
    print("  .venv/bin/python linux_validation_suite_tui.py")


def prompt_enhanced_telemetry(service: SuiteAppService) -> None:
    if not sys.stdin.isatty():
        return
    print("\n" + SESSION_PRIVILEGE_PROMPT)
    print(service.privileged_telemetry.review_thermal_source())
    try:
        raw = TerminalInputAdapter().choose("Authorize [y/N]: ", SESSION_PRIVILEGE_CHOICES)
    except (BackRequested, EOFError, KeyboardInterrupt):
        service.privileged_telemetry.decline_thermal_authorization(startup=True)
        print("\nEnhanced telemetry skipped.")
        return
    if raw.strip().lower() not in {"y", "yes"}:
        service.privileged_telemetry.decline_thermal_authorization(startup=True)
        print("Enhanced telemetry skipped. CPU package power and DIMM identity may be limited.")
        return
    service.privileged_telemetry.authorize_supported_features(startup=True)
    print(service.privileged_telemetry.startup_authorization_message())


def main() -> int:
    try:
        from Modules.lvs_tui_app import LinuxValidationSuiteTui
    except ModuleNotFoundError:
        _print_missing_textual_message()
        return 2

    service = SuiteAppService()
    prompt_enhanced_telemetry(service)
    try:
        LinuxValidationSuiteTui(service).run()
    finally:
        service.stop_enhanced_telemetry_keepalive()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
