#!/usr/bin/env python3
"""Session-scoped privileged telemetry helper management."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
from typing import Any, Optional


SESSION_PRIVILEGE_PROMPT = (
    "Authorize supported privileged LVS features for this session? This covers enhanced "
    "hardware telemetry and preparation of trusted read-only Thermal Assist for configured "
    "data drives. Approve only if you trust this LVS checkout and its tools. "
    "Sudo may ask for your password."
)
SESSION_PRIVILEGE_CHOICES = {"n": "No, continue with normal-user features", "y": "Yes, authorize this session"}


class PrivilegedTelemetryManager:
    """Manages sudo timestamp readiness for enhanced telemetry probes.

    The suite does not store passwords. It asks sudo to validate the current
    terminal session, then periodically refreshes the sudo timestamp.
    """

    def __init__(self, settings: Any) -> None:
        self.settings = settings
        self.thermal_session_inputs = None
        self._reviewed_thermal_inputs = None
        self.thermal_session_unavailable = ""
        self._keepalive_stop = threading.Event()
        self._keepalive_thread: Optional[threading.Thread] = None

    def enhanced_telemetry_label(self) -> str:
        return "enabled for this session" if self.settings.privileged_helper_enabled else "normal-user only"

    def enable_enhanced_telemetry(self) -> bool:
        if os.geteuid() == 0:
            self.settings.privileged_helper_enabled = True
            self.settings.privileged_helper_prompt_for_sudo = False
            return True
        if shutil.which("sudo") is None:
            return False
        if not self._sudo_noninteractive_ready() and not self._prepare_session():
            self.settings.privileged_helper_enabled = False
            self.settings.privileged_helper_prompt_for_sudo = True
            return False
        self.settings.privileged_helper_enabled = True
        self.settings.privileged_helper_prompt_for_sudo = False
        self._start_keepalive()
        return True

    def review_thermal_source(self) -> str:
        """Present the exact snapshot before asking for foreground consent."""
        self._reviewed_thermal_inputs = None
        self.thermal_session_unavailable = ""
        try:
            from .lvs_storage_thermal_transient import session_inputs, source_review_text
            inputs = session_inputs()
            review = source_review_text(inputs)
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            self.thermal_session_unavailable = str(exc)
            return "Thermal Assist unavailable for this session. " + str(exc)
        self._reviewed_thermal_inputs = inputs
        return review

    def authorize_supported_features(self) -> bool:
        """Consume the displayed snapshot; sudo authorization alone enables telemetry."""
        inputs = self._reviewed_thermal_inputs
        self._reviewed_thermal_inputs = None
        self.thermal_session_inputs = None
        if not self.enable_enhanced_telemetry():
            return False
        if inputs is not None:
            try:
                from .lvs_storage_thermal_transient import session_inputs
                if session_inputs() != inputs:
                    raise ValueError("LVS source changed during authorization. Restart LVS to review it again.")
                self.thermal_session_inputs = inputs
            except (OSError, ValueError, KeyError, RuntimeError) as exc:
                self.thermal_session_unavailable = str(exc)
        return True

    def ensure_ready(self, *, allow_prompt: bool = True) -> bool:
        if not self.settings.privileged_helper_enabled:
            return False
        if os.geteuid() == 0:
            return True
        if shutil.which("sudo") is None:
            self.settings.privileged_helper_enabled = False
            return False
        if self._sudo_noninteractive_ready():
            return True
        if not allow_prompt:
            return False
        if self._prepare_session():
            self._start_keepalive()
            return True
        self.settings.privileged_helper_enabled = False
        self.settings.privileged_helper_prompt_for_sudo = True
        return False

    def stop_keepalive(self) -> None:
        self._keepalive_stop.set()
        thread = self._keepalive_thread
        if thread and thread.is_alive():
            thread.join(timeout=1)

    def prepare_session(self) -> bool:
        return self._prepare_session()

    def sudo_noninteractive_ready(self) -> bool:
        return self._sudo_noninteractive_ready()

    def start_keepalive(self) -> None:
        self._start_keepalive()

    def _prepare_session(self) -> bool:
        if os.geteuid() == 0:
            return True
        if shutil.which("sudo") is None:
            return False
        try:
            check = subprocess.run(["sudo", "-v"], check=False, timeout=60)
        except Exception:
            return False
        return check.returncode == 0

    def _sudo_noninteractive_ready(self) -> bool:
        if os.geteuid() == 0:
            return True
        if shutil.which("sudo") is None:
            return False
        try:
            check = subprocess.run(
                ["sudo", "-n", "true"],
                check=False,
                capture_output=True,
                text=True,
                timeout=3,
            )
        except Exception:
            return False
        return check.returncode == 0

    def _start_keepalive(self) -> None:
        if os.geteuid() == 0 or shutil.which("sudo") is None:
            return
        if self._keepalive_thread and self._keepalive_thread.is_alive():
            return
        self._keepalive_stop.clear()

        def keepalive() -> None:
            while not self._keepalive_stop.wait(60):
                try:
                    subprocess.run(
                        ["sudo", "-n", "-v"],
                        check=False,
                        capture_output=True,
                        text=True,
                        timeout=5,
                    )
                except Exception:
                    return

        self._keepalive_thread = threading.Thread(
            target=keepalive,
            name="tui-privileged-helper-keepalive",
            daemon=True,
        )
        self._keepalive_thread.start()
