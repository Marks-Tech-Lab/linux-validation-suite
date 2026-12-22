from __future__ import annotations

from typing import List

from .lvs_cli_compat import BackRequested
from .lvs_profile_models import ValidationProfile
from .lvs_storage_thermal_configuration import (
    RUN_SYSTEM_DRIVE_LABEL, drive_choices, run_system_drive_choices, run_system_drive_summary,
    set_run_system_drive, shared_run_stages,
)


class RunSetupPromptMixin:
    """CLI prompt helpers used by run setup review callbacks."""

    def _run_overrides_menu(self, profile: ValidationProfile) -> None:
        while True:
            print("\nRun overrides")
            print("1. Edit stage durations")
            print("2. Edit trim for all stages")
            print("3. Toggle stage enabled/disabled")
            print("4. Continue")
            print("5. Configure stage workloads (this run only)")
            shared = shared_run_stages(profile)
            if shared:
                print(f"6. {RUN_SYSTEM_DRIVE_LABEL}")
            try:
                choice = self._input("Select [4/B back]: ").strip().lower()
            except BackRequested:
                return
            if choice == "1":
                while (index := self._choose_override_stage(profile, "Stage duration to edit")) is not None:
                    stage = profile.stages[index]
                    if stage.modules.storage_benchmark.enabled:
                        print(f"Stage {index + 1} [{stage.name}] is completion-based; duration does not apply.")
                        continue
                    try:
                        raw = self._input(f"Duration in seconds [{stage.duration_seconds}]: ").strip()
                    except BackRequested:
                        continue
                    if raw:
                        try:
                            duration = int(raw)
                            if duration <= 0:
                                raise ValueError
                            stage.duration_seconds = duration
                        except ValueError:
                            print("Enter a positive number of seconds. Duration unchanged.")
            elif choice == "2":
                try:
                    start_trim = int(
                        self._input(
                            f"Trim start seconds [{profile.defaults.trim_start_seconds}]: "
                        ).strip()
                        or str(profile.defaults.trim_start_seconds)
                    )
                    end_trim = int(
                        self._input(
                            f"Trim end seconds [{profile.defaults.trim_end_seconds}]: "
                        ).strip()
                        or str(profile.defaults.trim_end_seconds)
                    )
                    profile.defaults.trim_start_seconds = start_trim
                    profile.defaults.trim_end_seconds = end_trim
                    for stage in profile.stages:
                        stage.normalization.trim_start_seconds = start_trim
                        stage.normalization.trim_end_seconds = end_trim
                except BackRequested:
                    continue
                except ValueError:
                    print("Invalid trim values.")
            elif choice == "3":
                while (index := self._choose_override_stage(profile, "Stage to toggle")) is not None:
                    stage = profile.stages[index]
                    stage.enabled = not stage.enabled
            elif choice in {"4", "b", ""}:
                return
            elif choice == "5":
                while (index := self._choose_override_stage(profile, "Stage to configure")) is not None:
                    labels = [stage.display_label or stage.name for stage in profile.stages]
                    self.profile_cli.configure_stage_workloads(profile, index, labels, run_only=True)
            elif choice == "6" and shared:
                self._configure_run_system_drive(profile)

    def _configure_run_system_drive(self, profile: ValidationProfile) -> None:
        try:
            rows = drive_choices()
            choices = run_system_drive_choices(rows)
            print(f"Thermal Assist system drive: {run_system_drive_summary(profile)}")
            for index, label in enumerate(choices, 1):
                print(f"{index}. {label}")
            raw = self._input("System drive choice [Enter/B back]: ").strip().lower()
            if raw in {"", "b"}:
                return
            if not raw.isascii() or not raw.isdecimal() or not 1 <= int(raw) <= len(choices):
                raise ValueError("Invalid system drive choice")
            device_id = list(choices.values())[int(raw) - 1]
            count = set_run_system_drive(profile, device_id, rows)
            print(f"Updated {count} enabled shared stages. Review and run verifies the effective scope.")
        except BackRequested:
            return
        except (ValueError, RuntimeError) as exc:
            print(f"System drive setting unchanged: {exc}")

    def _choose_override_stage(self, profile: ValidationProfile, prompt: str) -> int | None:
        while True:
            for number, stage in enumerate(profile.stages, 1):
                print(f"{number}. {stage.display_label or stage.name} ({'enabled' if stage.enabled else 'disabled'})")
            try:
                raw = self._input(f"{prompt} by number [Enter/B back]: ").strip().lower()
            except BackRequested:
                return None
            if raw in {"", "b"}:
                return None
            if raw.isascii() and raw.isdecimal() and 1 <= int(raw) <= len(profile.stages):
                return int(raw) - 1
            print("Invalid stage number.")

    def _maybe_edit_labels(self, labels: List[str]) -> List[str]:
        edit = self._input("Edit segment labels before run? [y/N]: ").strip().lower()
        if edit != "y":
            return labels
        updated: List[str] = []
        for idx, label in enumerate(labels, start=1):
            raw = self._input(f"Label {idx} [{label}]: ").strip()
            updated.append(raw or label)
        return updated

    def _heatsoak_display_text(self) -> str:
        minutes = float(self._pending_heatsoak_minutes or 0.0)
        if minutes <= 0:
            return "Disabled"
        return f"{minutes:g} min Power Test (Power Auto CPU + 3D Auto, all CPUs/GPUs)"

    def _enter_heatsoak_minutes(self, current: float = 0.0) -> float:
        raw = self._input(f"Heatsoak duration minutes [0 disables, current {float(current or 0.0):g}]: ").strip()
        if not raw:
            return float(current or 0.0)
        if raw.lower() in {"0", "skip", "none", "off", "disable", "disabled"}:
            return 0.0
        try:
            minutes = float(raw)
        except Exception:
            print("Invalid heatsoak duration. Keeping current value.")
            return float(current or 0.0)
        if minutes <= 0:
            return 0.0
        return min(24.0 * 60.0, minutes)
