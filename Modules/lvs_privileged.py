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
        self.thermal_authorization = {"status": "missing", "reason": "No Thermal Assist source approval was recorded"}
        self.thermal_startup_authorization = None
        self._sudo_validation_failure = ""
        self._keepalive_stop = threading.Event()
        self._keepalive_thread: Optional[threading.Thread] = None

    def bind_settings(self, settings: Any) -> None:
        """Settings can reload within the same operator session."""
        settings.privileged_helper_enabled = self.settings.privileged_helper_enabled
        settings.privileged_helper_prompt_for_sudo = self.settings.privileged_helper_prompt_for_sudo
        self.settings = settings

    def _record_thermal_authorization(self, status, reason, *, startup=False):
        self.thermal_authorization = dict(status=status, reason=reason)
        if startup:
            self.thermal_startup_authorization = dict(self.thermal_authorization)

    def decline_thermal_authorization(self, *, startup=False):
        self._reviewed_thermal_inputs = None
        self.thermal_session_inputs = None
        self.thermal_session_unavailable = ""
        self._record_thermal_authorization("declined", "Operator declined Thermal Assist authorization", startup=startup)

    def fail_thermal_authorization(self, reason):
        self._reviewed_thermal_inputs = None
        self.thermal_session_inputs = None
        self._record_thermal_authorization("failed", reason)

    def thermal_review_prompt(self) -> Optional[str]:
        """Ask only when the exact-source grant or its sudo credentials need renewal."""
        approved = self.thermal_session_inputs
        if approved is not None:
            from .lvs_storage_thermal_transient import session_inputs
            try:
                current = session_inputs()
            except (OSError, ValueError, KeyError, RuntimeError):
                current = None  # review_thermal_source records the specific problem
            if current == approved and self.sudo_noninteractive_ready():
                return None
            reason = ("Thermal Assist sudo credentials expired" if current == approved
                      else "The approved Thermal Assist source has changed")
            self._record_thermal_authorization("expired", reason)
        review = self.review_thermal_source()
        if self._reviewed_thermal_inputs is None:
            return None
        return f"{self.thermal_authorization['reason']}.\n\n{SESSION_PRIVILEGE_PROMPT}\n{review}"

    def startup_authorization_message(self) -> str:
        if self.thermal_session_inputs is not None:
            return "Privileged LVS session enabled. Thermal Assist source approved."
        return "Thermal Assist authorization unavailable. " + self.thermal_authorization["reason"]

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
            self._record_thermal_authorization("failed", str(exc))
            return "Thermal Assist unavailable for this session. " + str(exc)
        self._reviewed_thermal_inputs = inputs
        return review

    def authorize_supported_features(self, *, startup=False) -> bool:
        """Consume the displayed snapshot; sudo authorization alone enables telemetry."""
        inputs = self._reviewed_thermal_inputs
        self._reviewed_thermal_inputs = None
        self.thermal_session_inputs = None
        if not self.enable_enhanced_telemetry():
            self._record_thermal_authorization("failed", self._sudo_validation_failure
                                               or "sudo did not grant usable session credentials", startup=startup)
            return False
        if not self.sudo_noninteractive_ready():
            self.stop_keepalive()
            self.settings.privileged_helper_enabled = False
            self.settings.privileged_helper_prompt_for_sudo = True
            self._record_thermal_authorization("failed", "sudo validation could not be reused noninteractively", startup=startup)
            return False
        if inputs is not None:
            try:
                from .lvs_storage_thermal_transient import session_inputs
                if session_inputs() != inputs:
                    raise ValueError("LVS source changed during authorization. Review the current source again.")
                previous = getattr(self, 'thermal_approved_candidate', None)
                if isinstance(previous, dict) and any(previous.get(key) != value for key, value in inputs.items()):
                    self.thermal_approved_candidate = None
                self.thermal_session_inputs = inputs
                self._record_thermal_authorization("granted", "Exact-source approval and sudo credentials established", startup=startup)
            except (OSError, ValueError, KeyError, RuntimeError) as exc:
                self.thermal_session_unavailable = str(exc)
                self._record_thermal_authorization("failed", str(exc), startup=startup)
        elif startup:
            self.thermal_startup_authorization = dict(self.thermal_authorization)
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
        self._sudo_validation_failure = ""
        if os.geteuid() == 0:
            return True
        if shutil.which("sudo") is None:
            self._sudo_validation_failure = "sudo is unavailable"
            return False
        try:
            check = subprocess.run(["sudo", "-v"], check=False, timeout=60)
        except subprocess.TimeoutExpired:
            self._sudo_validation_failure = "sudo validation timed out"
            return False
        except OSError as exc:
            self._sudo_validation_failure = f"sudo validation could not start: {exc}"
            return False
        if check.returncode:
            self._sudo_validation_failure = f"sudo validation failed (exit {check.returncode})"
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
