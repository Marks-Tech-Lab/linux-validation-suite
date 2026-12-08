#!/usr/bin/env python3
"""CLI profile edit adapter.

This module owns terminal prompts and print flow for profile editing while
delegating actual profile mutations to the shared profile controllers.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, List, Tuple

from .lvs_profile_creation import ProfileCreationRequest, ProfileStageDraft
from .lvs_profile_edit_view import (
    profile_detail_lines,
    profile_copy_selection_rows,
    profile_dry_run_preview_text,
    profile_stage_summary_lines,
)
from .lvs_profile_editor import format_profile_duration, parse_profile_duration
from .lvs_profile_models import ModuleStorageBenchmark, StageConfig, StageModules, ValidationProfile
from .lvs_service_models import ProfileEditState
from .lvs_stage_configuration import stage_settings, apply_stage_setting, effective_stage_text, configuration_gpu_cards, setting_value_text
from .lvs_cli_compat import BackRequested


TEST_TYPE_CATALOG = {
    "CPU": {"description": "CPU-only stress."},
    "CPU+RAM": {"description": "CPU plus system memory stress."},
    "Linpack": {"description": "Reserved for later backend implementation."},
    "Memory": {"description": "System memory stress only."},
    "3D Adaptive": {"description": "GPU 3D stress."},
    "VRAM": {"description": "GPU VRAM stress."},
    "Combined": {"description": "Stack multiple test types in one segment."},
    "Storage Benchmark": {"description": "Completion-based KDiskMark/CDM-style fio benchmark stage."},
}


class ProfileCliEditor:
    """Terminal adapter for profile editing.

    The host is the CLI launcher. Keeping it as an object reference preserves
    current prompts and helper behavior while moving the edit loop out of the
    large CLI entrypoint file.
    """

    def __init__(self, host: Any) -> None:
        self.host = host

    def profiles_menu(self) -> None:
        host = self.host
        while True:
            print("\nProfiles / Test Definitions")
            print("1. Create Profile")
            print("2. Edit Profile")
            print("3. Copy Profile")
            print("4. Ensure Example Profile")
            print("5. Back")
            choice = host._input("Select: ").strip()
            if choice == "1":
                self.create_profile()
            elif choice == "2":
                self.edit_profile()
            elif choice == "3":
                self.copy_profile()
            elif choice == "4":
                path = host.profile_loader.ensure_example_profile()
                print(f"Example profile ensured at: {path}")
            elif choice == "5":
                return

    def profile_choice_text(self, path: Path) -> str:
        metadata = self.host.profile_loader.profile_menu_metadata(path)
        group = str(metadata.get("menu_group") or "custom")
        group_label = self.host._profile_menu_group_label(group)
        return f"{path.name} ({group_label})" if group_label else path.name

    def destination_path(self, profile_name: str) -> Path:
        stem = re.sub(r"[^A-Za-z0-9_. -]+", "_", str(profile_name or "")).strip(" ._")
        if not stem:
            raise ValueError("Profile name must contain a usable filename.")
        return self.host.profile_loader.profiles_dir / f"{stem}.json"

    def create_profile(self) -> None:
        host = self.host
        print("\nCreate new profile")
        profile_name = host._input("Profile name: ").strip()
        if not profile_name:
            print("Profile name required.")
            return
        menu_group = host._choose_profile_menu_group(default="custom")
        result = host.profile_creation.build_profile(ProfileCreationRequest(
            profile_name=profile_name,
            menu_group=menu_group,
            telemetry_interval_seconds=host.settings_manager.settings.sample_interval_seconds,
            trim_start_seconds=host.settings_manager.settings.trim_start_seconds,
            trim_end_seconds=host.settings_manager.settings.trim_end_seconds,
            stages=[],
        ))
        try:
            profile_path = self.destination_path(profile_name)
        except ValueError as exc:
            print(exc)
            return
        if profile_path.exists():
            print(f"A profile already exists at {profile_path}; Create was not performed.")
            return
        print("Blank profile opened. Add one or more stages, then Save when ready.")
        self.edit_profile_state(profile_path, result.profile, result.labels)

    def copy_profile(self) -> None:
        try:
            self._copy_profile()
        except BackRequested:
            print("Copy cancelled; the source is unchanged.")

    def _copy_profile(self) -> None:
        source = self.choose_profile_path("Choose profile to copy")
        if source is None:
            return
        profile = self.host.profile_loader.load_profile(source)
        labels = self.host.profile_loader.load_segment_labels(source, profile)
        selected = self.select_stage_indices(profile, labels, require_one=True)
        if selected is None:
            return
        name = self.host._input("New profile name [Enter cancels]: ").strip()
        if not name:
            print("Copy cancelled.")
            return
        self.save_named_copy(profile, name, selected)

    def save_named_copy(self, profile: ValidationProfile, name: str, selected: List[int]) -> bool:
        try:
            saved = self.host.profile_save.copy_and_save(profile, name, selected)
        except (OSError, ValueError) as exc:
            print(f"Profile copy/save failed: {exc}")
            return False
        print(f"Profile saved: {saved.profile.profile_name}\nDestination: {saved.profile_path}\n"
              "Available in the normal profile list; the source is unchanged.")
        return True

    def choose_profile_path(self, prompt: str) -> Path | None:
        profiles = self.host.profile_loader.list_profiles()
        if not profiles:
            print("No profiles found.")
            return None
        for idx, path in enumerate(profiles, start=1):
            print(f"{idx}. {self.profile_choice_text(path)}")
        raw = self.host._input(f"{prompt} [Enter cancels]: ").strip()
        if not raw:
            return None
        try:
            return profiles[int(raw) - 1]
        except Exception:
            print("Invalid selection.")
            return None

    def select_stage_indices(self, profile: ValidationProfile, labels: List[str], *, require_one: bool) -> List[int] | None:
        selected = set(range(len(profile.stages)))
        while True:
            print("\nSelect stages (source order is preserved):")
            for row in profile_copy_selection_rows(profile, labels, sorted(selected)):
                print(row)
            print("Enter a number to toggle, A all, N none, C continue, Q cancel")
            choice = self.host._input("Select: ").strip().lower()
            if choice == "q":
                return None
            if choice == "a":
                selected = set(range(len(profile.stages)))
            elif choice == "n":
                selected.clear()
            elif choice == "c":
                if require_one and not selected:
                    print("Select at least one stage to continue.")
                else:
                    return sorted(selected)
            else:
                try:
                    index = int(choice) - 1
                    if index < 0 or index >= len(profile.stages):
                        raise ValueError
                    selected.symmetric_difference_update({index})
                except ValueError:
                    print("Invalid selection.")

    def choose_test_type(self) -> str:
        keys = list(TEST_TYPE_CATALOG.keys())
        print("Available test types:")
        for idx, name in enumerate(keys, start=1):
            print(f"{idx}. {name} - {TEST_TYPE_CATALOG[name]['description']}")
        raw = self.host._input("Choose test type: ").strip()
        try:
            return keys[int(raw) - 1]
        except Exception:
            return "Combined"

    def build_stage_modules(self, test_type: str) -> StageModules:
        host = self.host
        if test_type == "CPU":
            return host.profile_editor.build_stage_modules(test_type)
        if test_type == "CPU+RAM":
            return host.profile_editor.build_stage_modules(test_type)
        if test_type == "Memory":
            return host.profile_editor.build_stage_modules(test_type)
        if test_type == "3D Adaptive":
            gpu_target_mode = host._choose_gpu_target_mode()
            gpu_backend_preference = host._choose_gpu_3d_backend_preference("auto")
            gpu_mode = host._choose_gpu_3d_mode("steady")
            gpu_intensity = host._choose_gpu_3d_intensity("extreme")
            return host.profile_editor.build_stage_modules(
                test_type,
                gpu_target_mode=gpu_target_mode,
                gpu_backend_preference=gpu_backend_preference,
                gpu_mode=gpu_mode,
                gpu_intensity=gpu_intensity,
            )
        if test_type == "VRAM":
            gpu_target_mode = host._choose_gpu_target_mode()
            vram_backend_preference = host._choose_vram_backend_preference("auto")
            return host.profile_editor.build_stage_modules(
                test_type,
                gpu_target_mode=gpu_target_mode,
                vram_backend_preference=vram_backend_preference,
                vram_allocation_percent=80,
            )
        if test_type == "Linpack":
            return host.profile_editor.build_stage_modules(test_type)
        if test_type == "Storage Benchmark":
            mode_raw = host._input(
                "Target mode [1 selected target / 2 all internal / "
                "3 all internal non-root low occupancy, default 2]: "
            ).strip()
            target_mode = {
                "1": "selected_target",
                "3": "all_internal_non_root_low_occupancy",
            }.get(mode_raw, "all_internal")
            target_path = host._input("Writable target directory: ").strip() if target_mode == "selected_target" else ""
            try:
                test_size_gib = max(1, min(8, int(host._input("Test size GiB [1]: ").strip() or "1")))
            except Exception:
                test_size_gib = 1
            try:
                runs = max(1, min(9, int(host._input("Runs [5]: ").strip() or "5")))
            except Exception:
                runs = 5
            max_used_percent = 3.0
            if target_mode == "all_internal_non_root_low_occupancy":
                try:
                    max_used_percent = max(0.0, min(100.0, float(
                        host._input("Maximum selected-filesystem usage percent [3.0]: ").strip() or "3.0"
                    )))
                except Exception:
                    max_used_percent = 3.0
                print(
                    "Occupancy is measured from the selected writable filesystem/workspace, not raw disk contents. "
                    "Root/system drives are always excluded, and unmounted filesystems are not measured."
                )
            allow_system = False
            if target_mode != "all_internal_non_root_low_occupancy":
                allow_system = host._input("Allow root/system drive? [y/N]: ").strip().lower() == "y"
            return StageModules(storage_benchmark=ModuleStorageBenchmark(
                enabled=True,
                target_mode=target_mode,
                target_path=target_path,
                test_size_gib=test_size_gib,
                runs=runs,
                allow_system_drive=allow_system,
                max_used_percent=max_used_percent,
            ))
        print("Combined builder")
        cpu_enabled = host._input("Include CPU? [y/N]: ").strip().lower() == "y"
        memory_enabled = host._input("Include Memory/RAM? [y/N]: ").strip().lower() == "y"
        gpu_enabled = host._input("Include 3D Adaptive? [y/N]: ").strip().lower() == "y"
        vram_enabled = host._input("Include VRAM? [y/N]: ").strip().lower() == "y"
        gpu_target_mode = host._choose_gpu_target_mode() if gpu_enabled or vram_enabled else "all"
        cpu_instruction_set = "auto"
        cpu_mode = "normal"
        cpu_load = "steady"
        cpu_priority = "normal"
        cpu_threads = "all"
        memory_allocation_percent = 90 if memory_enabled else 80
        memory_instruction_set = "auto"
        gpu_backend_preference = "auto"
        gpu_mode = "steady"
        gpu_intensity = "extreme"
        vram_allocation_percent = 90 if vram_enabled else 80
        vram_backend_preference = "auto"
        if cpu_enabled:
            cpu_instruction_set = host._choose_cpu_instruction_set(cpu_instruction_set)
            cpu_mode = host._input("CPU mode [normal/extreme]: ").strip().lower() or "normal"
            cpu_load = host._input("CPU load [steady/variable]: ").strip().lower() or "steady"
            cpu_priority = host._input("CPU priority [normal/high]: ").strip().lower() or "normal"
            cpu_threads = host._choose_cpu_threads(cpu_threads)
        if memory_enabled:
            try:
                memory_allocation_percent = int(host._input("RAM allocation percent [90]: ").strip() or "90")
            except Exception:
                memory_allocation_percent = 90
            memory_instruction_set = host._choose_memory_instruction_set(memory_instruction_set)
        if gpu_enabled:
            gpu_backend_preference = host._choose_gpu_3d_backend_preference(gpu_backend_preference)
            gpu_mode = host._choose_gpu_3d_mode(gpu_mode)
            gpu_intensity = host._choose_gpu_3d_intensity(gpu_intensity)
        if vram_enabled:
            try:
                vram_allocation_percent = int(host._input("VRAM allocation percent [90]: ").strip() or "90")
            except Exception:
                vram_allocation_percent = 90
            vram_backend_preference = host._choose_vram_backend_preference(vram_backend_preference)
        return host.profile_editor.build_stage_modules(
            "Combined",
            include_cpu=cpu_enabled,
            include_memory=memory_enabled,
            include_gpu_3d=gpu_enabled,
            include_vram=vram_enabled,
            gpu_target_mode=gpu_target_mode,
            cpu_instruction_set=cpu_instruction_set,
            cpu_mode=cpu_mode,
            cpu_load=cpu_load,
            cpu_priority=cpu_priority,
            cpu_threads=cpu_threads,
            memory_allocation_percent=memory_allocation_percent,
            memory_instruction_set=memory_instruction_set,
            gpu_backend_preference=gpu_backend_preference,
            gpu_mode=gpu_mode,
            gpu_intensity=gpu_intensity,
            vram_backend_preference=vram_backend_preference,
            vram_allocation_percent=vram_allocation_percent,
            clamp_allocations=False,
        )

    def edit_profile(self) -> None:
        host = self.host
        profile_path = self.choose_profile_path("Choose profile to edit")
        if profile_path is None:
            return

        profile = host.profile_loader.load_profile(profile_path)
        labels = host.profile_loader.load_segment_labels(profile_path, profile)
        self.edit_profile_state(profile_path, profile, labels)

    def edit_profile_state(self, profile_path: Path, profile: ValidationProfile, labels: List[str]) -> None:
        host = self.host
        new_draft = not profile_path.exists()

        while True:
            labels = self.normalize_profile_labels(profile, labels)
            print(f"\nEditing profile: {profile.profile_name}")
            print("Unsaved new draft" if new_draft else "Editing existing profile; changes require Save")
            print(f"Menu label: {profile_path.name} ({host._profile_menu_group_label(profile.menu_group)})")
            print(f"Menu group: {host._profile_menu_group_label(profile.menu_group)}")
            print(
                "Profile strict threshold warnings: "
                + host._strict_threshold_override_text(profile.defaults.strict_threshold_recommendation_warnings)
            )
            for idx, stage in enumerate(profile.stages, start=1):
                label = labels[idx - 1] if idx - 1 < len(labels) else stage.name
                print("\n".join(profile_stage_summary_lines(stage, label, idx)))
            if not profile.stages:
                print("(No stages yet.)")
            print("T. Cycle profile strict threshold warnings override")
            print("M. Edit profile menu metadata")
            print("A. Add stage")
            print("Y. Duplicate stage")
            print("U. Move stage up")
            print("J. Move stage down")
            print("X. Remove stage")
            print("R. Review profile details")
            print("V. Validate current edits")
            print("D. Dry-run current edits")
            print("S. Save and exit")
            print("F. Save As")
            print("Q. Cancel")
            choice = host._input("Select stage to edit: ").strip().lower()
            if choice == "t":
                result = host.profile_edit_controller.cycle_profile_strict(profile, labels)
                labels = result.labels
                continue
            if choice == "m":
                self.edit_profile_menu_metadata(profile)
                continue
            if choice == "a":
                labels = self.add_profile_stage(profile, labels)
                continue
            if choice in {"y", "u", "j"}:
                raw = host._input("Stage number: ").strip()
                try:
                    index = int(raw) - 1
                    if choice == "y":
                        _, labels = host.profile_editor.duplicate_stage(profile, labels, index)
                    else:
                        _, labels = host.profile_editor.move_stage(profile, labels, index, -1 if choice == "u" else 1)
                except (TypeError, ValueError, IndexError) as exc:
                    print(str(exc) or "Invalid stage number.")
                continue
            if choice == "x":
                labels = self.remove_profile_stage(profile, labels)
                continue
            if choice == "r":
                self.print_profile_detail(profile, labels)
                continue
            if choice == "v":
                self.print_profile_edit_validation(profile, labels)
                continue
            if choice == "d":
                self.print_profile_edit_dry_run(profile_path, profile, labels)
                continue
            if choice == "s":
                preparation = host.profile_save.prepare(profile, labels)
                allow_errors = False
                if preparation.errors:
                    print("\nProfile still has blocking validation errors:")
                    for message in preparation.errors:
                        print(f"  [error] {message}")
                    if not profile.stages:
                        print("Add at least one runnable stage before saving, or cancel this draft.")
                        continue
                    raw = host._input("Save anyway? [y/N]: ").strip().lower()
                    if raw not in {"y", "yes"}:
                        print("Save cancelled.")
                        continue
                    allow_errors = True
                elif preparation.warnings:
                    print("\nProfile validation warnings:")
                    for message in preparation.warnings:
                        print(f"  [warn] {message}")
                try:
                    if new_draft:
                        host.profile_save.save(profile_path, preparation, allow_errors=allow_errors, exclusive=True)
                    else:
                        host.profile_save.save(profile_path, preparation, allow_errors=allow_errors)
                except (OSError, ValueError) as exc:
                    print(f"Profile save failed: {exc}")
                    continue
                print(f"Saved profile: {profile_path}")
                return
            if choice == "f":
                print("Save As copies the current in-memory edits into an independent profile; the original is not overwritten.")
                try:
                    selected = self.select_stage_indices(profile, labels, require_one=True)
                    if selected is None:
                        continue
                    name = host._input("New profile name [Enter cancels]: ").strip()
                except BackRequested:
                    print("Save As cancelled; source edits remain in memory.")
                    continue
                if not name:
                    print("Save As cancelled.")
                    continue
                if self.save_named_copy(profile, name, selected):
                    return
                continue
            if choice == "q":
                print("Edit cancelled.")
                return
            try:
                stage_index = int(choice) - 1
                stage = profile.stages[stage_index]
            except Exception:
                print("Invalid selection.")
                continue
            labels = self.edit_stage(profile, stage_index, stage, labels)

    def normalize_profile_labels(self, profile: ValidationProfile, labels: List[str]) -> List[str]:
        return self.host.profile_editor.normalize_labels(profile, labels)

    def add_profile_stage(self, profile: ValidationProfile, labels: List[str]) -> List[str]:
        host = self.host
        labels = self.normalize_profile_labels(profile, labels)
        default_position = len(profile.stages) + 1
        raw_position = host._input(f"Insert new stage at position [1-{default_position}, default end]: ").strip()
        if not raw_position:
            insert_index = len(profile.stages)
        else:
            try:
                insert_index = max(0, min(len(profile.stages), int(raw_position) - 1))
            except Exception:
                print("Invalid position. Adding at the end.")
                insert_index = len(profile.stages)
        display_index = insert_index + 1
        print(f"\n--- Add Stage {display_index} ---")
        templates = host.profile_editor.stage_templates()
        for index, template in enumerate(templates, start=1):
            print(f"{index}. {template['label']}")
        raw = host._input("Choose workload purpose [Enter cancels]: ").strip()
        if not raw:
            return labels
        try:
            template = templates[int(raw) - 1]
        except (ValueError, IndexError):
            print("Invalid selection.")
            return labels
        key = str(template["key"])
        if key == "custom_advanced":
            print("Advanced construction keeps every existing module and exact-ISA option available.")
            test_type = self.choose_test_type()
            modules = self.build_stage_modules(test_type)
            label = host._input("Display name: ").strip() or str(template["default_label"])
        else:
            stage, label = host.profile_editor.template_stage(profile, key)
            test_type = stage.name
            modules = stage.modules
        completion_based = bool(modules.storage_benchmark.enabled)
        duration_seconds = None
        if not completion_based:
            raw_duration = host._input("Duration [5m]: ").strip() or "5m"
            try:
                duration_seconds = parse_profile_duration(raw_duration)
            except ValueError as exc:
                print(exc)
                return labels
        preview = StageConfig(
            id="preview",
            name=test_type,
            duration_seconds=duration_seconds,
            display_label=label,
            modules=modules,
        )
        for allocation_field in host.profile_editor.guided_allocation_fields(preview):
            current = host.profile_editor.guided_allocation_percent(preview, allocation_field)
            prompt_name = "RAM" if allocation_field == "memory" else "VRAM"
            raw_allocation = host._input(f"{prompt_name} allocation percent [{current}]: ").strip()
            if raw_allocation:
                try:
                    int(raw_allocation)
                except ValueError:
                    print("Invalid allocation percent, keeping current.")
            host.profile_editor.apply_guided_allocation_percent(
                preview,
                allocation_field,
                raw_allocation,
            )
        edited_label = host._input(f"Display name [{label}]: ").strip()
        if edited_label:
            label = edited_label
        preview.display_label = label
        modules = preview.modules
        print("\nStage Review")
        print("\n".join(profile_stage_summary_lines(preview, label, display_index)))
        if host._input("Add Stage? [Y/n]: ").strip().lower() in {"n", "no"}:
            print("Add Stage cancelled.")
            return labels
        result = host.profile_creation.insert_stage(
            profile,
            labels,
            ProfileStageDraft(label=label, test_type=test_type, duration_seconds=duration_seconds, modules=modules),
            position=insert_index,
        )
        print(f"Added stage {display_index}: {label}")
        return result.labels

    def remove_profile_stage(self, profile: ValidationProfile, labels: List[str]) -> List[str]:
        host = self.host
        labels = self.normalize_profile_labels(profile, labels)
        if not profile.stages:
            print("This profile has no stages to remove.")
            return labels
        print("\nRemove Stage")
        for index, stage in enumerate(profile.stages, start=1):
            label = labels[index - 1] if index - 1 < len(labels) else stage.name
            execution = "completion-based" if stage.modules.storage_benchmark.enabled else f"{stage.duration_seconds}s"
            print(f"{index}. {label} [{stage.name}] ({execution})")
        raw = host._input("Choose stage number to remove [Enter cancels]: ").strip()
        if not raw:
            print("Remove cancelled.")
            return labels
        try:
            remove_index = int(raw) - 1
        except Exception:
            print("Invalid stage number.")
            return labels
        if remove_index < 0 or remove_index >= len(profile.stages):
            print("Invalid stage number.")
            return labels
        stage = profile.stages[remove_index]
        label = labels[remove_index] if remove_index < len(labels) else stage.name
        confirm = host._input(f"Remove '{label}' [{stage.name}] from this profile? [y/N]: ").strip().lower()
        if confirm not in {"y", "yes"}:
            print("Remove cancelled.")
            return labels
        labels = host.profile_edit_controller.remove_stage(profile, labels, remove_index).labels
        print(f"Removed stage: {label}")
        return labels

    def edit_profile_menu_metadata(self, profile: ValidationProfile) -> None:
        host = self.host
        print("\nProfile Menu Group")
        print(f"Current group: {host._profile_menu_group_label(profile.menu_group)}")
        menu_group = host._choose_profile_menu_group(default=profile.menu_group)
        host.profile_edit_controller.set_profile_menu_group(profile, [], menu_group)
        print(f"Updated menu label: {profile.profile_name} ({host._profile_menu_group_label(profile.menu_group)})")

    def print_profile_edit_validation(self, profile: ValidationProfile, labels: List[str]) -> None:
        preparation = self.host.profile_save.prepare(profile, labels)
        errors = preparation.errors
        warnings = preparation.warnings
        print("\nProfile Validation")
        print(f"Errors: {len(errors)}")
        for message in errors:
            print(f"  [error] {message}")
        print(f"Warnings: {len(warnings)}")
        for message in warnings:
            print(f"  [warn] {message}")
        if not errors and not warnings:
            print("No profile validation issues found.")

    def print_profile_detail(self, profile: ValidationProfile, labels: List[str]) -> None:
        print("\n".join(self.profile_detail_lines(profile, labels)))

    def profile_detail_lines(self, profile: ValidationProfile, labels: List[str]) -> List[str]:
        host = self.host
        return profile_detail_lines(
            profile,
            labels,
            menu_group_label=host._profile_menu_group_label,
            stage_detail_lines=host._stage_detail_lines,
        )

    def profile_audit(self) -> None:
        host = self.host
        payload = self.profile_audit_body()
        text = host.profile_reports.profile_audit_summary_text(payload)
        print(text, end="")
        save = host._input("Save profile audit report? [Y/n]: ").strip().lower()
        if save not in {"n", "no"}:
            report_dir = self.write_profile_audit_report(text, payload)
            print(f"Profile audit report: {report_dir}")

    def profile_audit_body(self) -> dict[str, Any]:
        return self.host.profile_reports.profile_audit_payload(self.host.orchestrator.dry_run)

    def write_profile_audit_report(self, text: str, payload: dict[str, Any]) -> Path:
        return self.host.profile_reports.save_profile_audit_report(text, payload)

    def print_profile_edit_dry_run(
        self,
        profile_path: Path,
        profile: ValidationProfile,
        labels: List[str],
    ) -> None:
        host = self.host
        report = host.orchestrator.dry_run(profile_path, profile, labels)
        print(
            profile_dry_run_preview_text(report, host._profile_execution_summary_lines(report)),
            end="",
        )

    def configure_stage_workloads(self, profile: ValidationProfile, stage_index: int,
                                  labels: List[str], *, run_only: bool = False) -> None:
        """CLI presentation of the same transactional settings used by the TUI."""
        host = self.host
        while True:
            stage = profile.stages[stage_index]
            fields = stage_settings(stage, host.profile_editor, configuration_gpu_cards(host)
                                    if stage.modules.gpu_3d.enabled or stage.modules.vram.enabled else ())
            from .lvs_stage_configuration import StageSetting
            fields = [f for f in fields if not f.key.startswith('thermal_')]
            fields.append(StageSetting('thermal_ui_open', 'Storage Thermal Assist…', 'storage_thermal', 'enabled',
                                       'On' if stage.modules.storage_thermal.enabled else 'Off'))
            print(f"\nStage {stage_index + 1} workload settings — "
                  + ("this run only; profile file unchanged" if run_only else "unsaved profile edits"))
            from .lvs_profile_report_text import storage_thermal_access_help
            if stage.modules.storage_thermal.enabled:
                print(storage_thermal_access_help())
            for index, field in enumerate(fields, 1):
                print(f"{index}. {field.label}: {setting_value_text(field.value) or '(none)'}")
            print("\n".join(effective_stage_text(stage)))
            try:
                raw = host._input("Setting number [Enter/B back]: ").strip()
            except BackRequested:
                return
            if not raw or raw.lower() in {"b", "q"}:
                return
            try:
                index = int(raw) - 1
                if not 0 <= index < len(fields):
                    raise ValueError("Invalid setting number.")
                field = fields[index]
                if field.key == 'thermal_ui_open':
                    self.configure_thermal(profile, stage_index, labels, run_only=run_only)
                    continue
                if field.options:
                    for option_index, value in enumerate(field.options, 1):
                        print(f"{option_index}. {(field.option_labels or field.options)[option_index - 1] or '(none)'}")
                raw = host._input(f"{field.label} [Enter keeps; B cancels]: ").strip()
                if not raw or raw.lower() == "b":
                    continue
                if field.options:
                    if raw.lower() == "none" and "" in field.options:
                        raw = ""
                    elif raw not in field.options:
                        option = int(raw) - 1
                        if not 0 <= option < len(field.options):
                            raise ValueError("Invalid option number.")
                        raw = field.options[option]
                edit = ProfileEditState(Path("<in-memory>"), profile, list(labels))
                changed = apply_stage_setting(edit, stage_index, field.key, raw,
                                              host.profile_edit_controller, host.profile_save.validator,
                                              configuration_gpu_cards(host) if field.key in {"gpu_3d_target", "vram_target"} else ())
                # CLI callers retain this profile object through review/launch.
                # Only validated workload settings are copied back, never saved.
                stage.modules = edit.profile.stages[stage_index].modules
                print(f"Updated {field.label}: {changed!r}")
            except (ValueError, IndexError) as exc:
                print(f"Setting unchanged: {exc}")
            except BackRequested:
                print("Setting cancelled; value unchanged.")

    def configure_thermal(self, profile, stage_index, labels, *, run_only=False):
        """The same bounded fields and transactions as the normal TUI screen."""
        from .lvs_storage_thermal_configuration import fields, help_text, apply, drive_choices
        section = 'thermal';rows = []
        while True:
            stage = profile.stages[stage_index]
            settings = fields(stage, section, rows, run_only=run_only)
            print('\nStorage Thermal Assist — ' + section.replace('thermal', 'Configuration').replace('_', ' '))
            from .lvs_profile_report_text import storage_thermal_request_text
            print(storage_thermal_request_text(stage.modules.storage_thermal))
            print(help_text(section))
            for number, item in enumerate(settings, 1):
                value = str(item.value).lower() if isinstance(item.value, bool) else str(item.value)
                if item.key == 'thermal_ui_enabled':value = 'On' if item.value else 'Off'
                elif item.option_labels and value in item.options:value = item.option_labels[item.options.index(value)]
                print(f'{number}. {item.label}: {value}')
            try:
                raw = self.host._input('Setting number [Enter/B back]: ').strip()
            except BackRequested:
                raw = 'b'
            if not raw or raw.lower() in ('b','q'):
                if section == 'thermal':return
                section = 'thermal_advanced' if section == 'thermal_per_drive' else 'thermal'
                continue
            try:
                index = int(raw)-1
                if not 0 <= index < len(settings):raise ValueError('Invalid setting number')
                item = settings[index]
                if item.key in ('thermal_ui_advanced','thermal_ui_perdrive'):
                    if item.key == 'thermal_ui_perdrive':
                        rows = drive_choices()
                        section = 'thermal_per_drive'
                    else:
                        section = 'thermal_advanced'
                    continue
                for n, label in enumerate(item.option_labels or item.options, 1):print(f'{n}. {label}')
                value = self.host._input(f'{item.label} [Enter keeps; B cancels]: ').strip()
                if not value or value.lower() == 'b':continue
                if item.options and value not in item.options:
                    n = int(value)-1
                    if not 0 <= n < len(item.options):raise ValueError('Invalid option number')
                    value = item.options[n]
                if item.key == 'thermal_ui_targets' and value == 'individual':
                    rows = drive_choices();section = 'thermal_drives'
                    continue
                key = item.key
                if key == 'thermal_ui_budget_mode' and value == 'manual' and stage.modules.storage_thermal.budget_mode == 'automatic':
                    value = self.host._input('Manual total IOPS / MiB/s [Enter cancels]: ').strip()
                    if not value or value.lower() == 'b':
                        continue
                    key = 'thermal_ui_manual_caps'
                edit = ProfileEditState(Path('<in-memory>'), profile, list(labels))
                apply(edit, stage_index, key, value, self.host.profile_save.validator, rows, run_only=run_only)
                stage.modules = edit.profile.stages[stage_index].modules
                print('Updated configuration; activity has not started.')
            except BackRequested:
                print('Setting cancelled; value unchanged.')
            except (ValueError, OSError, IndexError, RuntimeError) as exc:
                print(f'Setting unchanged: {exc}')

    def edit_stage(
        self,
        profile: ValidationProfile,
        stage_index: int,
        stage: StageConfig,
        labels: List[str],
    ) -> List[str]:
        host = self.host
        labels = host.profile_edit_controller.normalize_labels(profile, labels)
        while True:
            current_label = labels[stage_index]
            print(f"\nStage {stage_index + 1}: {current_label}")
            available_actions = host.profile_edit_controller.stage_actions(stage)
            for index, action in enumerate(available_actions, start=1):
                suffix = ""
                if action.key == "strict":
                    suffix = f" ({host._strict_threshold_override_text(stage.strict_threshold_recommendation_warnings)})"
                print(f"{index}. {action.label}{suffix}")
            print("W. Configure applicable workload settings")
            raw_action = host._input("Select: ").strip()
            if raw_action.lower() == "w":
                self.configure_stage_workloads(profile, stage_index, labels)
                continue
            action_spec = host.profile_edit_controller.stage_action(
                raw_action,
                available_actions,
            )
            if action_spec is None:
                continue
            action = action_spec.key
            if action == "detail":
                host._print_stage_detail(stage, current_label)
                continue
            if action == "back":
                return labels
            error = host.profile_edit_controller.stage_action_error(stage, action)
            if error:
                print(error)
                continue
            should_apply, value = self.prompt_stage_edit_value(action, stage, current_label)
            if not should_apply:
                continue
            try:
                result = host.profile_edit_controller.apply_stage_action(
                    profile,
                    labels,
                    stage_index,
                    action,
                    value,
                )
                labels = result.labels
                if action == "toggle":
                    print(f"Stage enabled: {result.value}")
                elif action == "strict":
                    print(
                        "Stage strict threshold warnings override: "
                        + host._strict_threshold_override_text(result.value)
                    )
                if action in {"duplicate", "move_up", "move_down"}:
                    return labels
            except (TypeError, ValueError):
                if action == "duration":
                    print("Invalid duration.")
                else:
                    raise

    def prompt_stage_edit_value(self, action: str, stage: StageConfig, current_label: str) -> Tuple[bool, Any]:
        host = self.host
        if action == "label":
            value = host._input(f"Label [{current_label}]: ").strip()
            return bool(value), value
        if action == "duration":
            value = host._input(
                f"Duration [{format_profile_duration(stage.duration_seconds)}; examples: 90s, 5m, 1h 30m]: "
            ).strip()
            return bool(value), value
        if action == "cpu_backend":
            options = host.profile_editor.CPU_BACKEND_OPTIONS
            return True, self.choose_catalog_value("CPU backend", options, stage.modules.cpu.backend_preference)
        if action == "cpu_mode":
            print("CPU mode is a workload envelope. Extreme increases work in the Python fallback; native/stress-ng semantics remain backend-defined.")
            return True, self.choose_catalog_value("CPU mode", host.profile_editor.CPU_MODE_OPTIONS, stage.modules.cpu.mode)
        if action == "cpu_load":
            return True, self.choose_catalog_value("CPU load pattern", host.profile_editor.CPU_LOAD_OPTIONS, stage.modules.cpu.load)
        if action == "cpu_instruction":
            return True, host._choose_cpu_instruction_set(stage.modules.cpu.instruction_set)
        if action == "cpu_instruction_intent":
            return True, self.choose_catalog_value(
                "CPU instruction intent",
                host.profile_editor.CPU_INSTRUCTION_INTENT_OPTIONS,
                stage.modules.cpu.instruction_intent,
            )
        if action == "cpu_threads":
            return True, host._choose_cpu_threads(stage.modules.cpu.threads)
        if action == "memory_allocation":
            return True, host._choose_allocation_percent("Memory/RAM", stage.modules.memory.allocation_percent)
        if action == "memory_instruction":
            return True, host._choose_memory_instruction_set(stage.modules.memory.instruction_set)
        if action == "gpu_target":
            current = stage.modules.vram.gpus if stage.modules.vram.enabled else stage.modules.gpu_3d.gpus
            return True, host._choose_gpu_target_mode(current)
        if action == "gpu_backend":
            return True, host._choose_gpu_3d_backend_preference(stage.modules.gpu_3d.backend_preference)
        if action == "gpu_mode":
            return True, host._choose_gpu_3d_mode(stage.modules.gpu_3d.mode)
        if action == "gpu_intensity":
            return True, host._choose_gpu_3d_intensity(stage.modules.gpu_3d.intensity)
        if action == "gpu_compute_variant":
            setting = next((item for item in stage_settings(stage, host.profile_editor)
                            if item.key == "gpu_compute_variant"), None)
            if setting is None:
                print("Compute variant is not applicable to the selected backend.")
                return False, None
            return True, self.choose_catalog_value(setting.label, list(setting.options), str(setting.value))
        if action == "gpu_allocation":
            return True, host._choose_allocation_percent(
                "3D backend VRAM hint",
                stage.modules.gpu_3d.allocation_percent,
                minimum=0,
            )
        if action == "vram_backend":
            return True, host._choose_vram_backend_preference(stage.modules.vram.backend_preference)
        if action == "vram_allocation":
            return True, host._choose_allocation_percent("VRAM", stage.modules.vram.allocation_percent)
        if action == "storage_target_mode":
            return True, None
        if action == "storage_target_path":
            value = host._input(
                f"Storage target directory [{stage.modules.storage_benchmark.target_path}]: "
            ).strip()
            return bool(value), value
        if action == "storage_test_size":
            value = host._input(
                f"Storage test size GiB 1-8 [{stage.modules.storage_benchmark.test_size_gib}]: "
            ).strip()
            return bool(value), value
        if action == "storage_runs":
            value = host._input(
                f"Storage benchmark runs 1-9 [{stage.modules.storage_benchmark.runs}]: "
            ).strip()
            return bool(value), value
        if action == "storage_max_used_percent":
            value = host._input(
                "Storage maximum selected-filesystem usage percent 0-100 "
                f"[{stage.modules.storage_benchmark.max_used_percent}]: "
            ).strip()
            return bool(value), value
        if action == "storage_allow_system":
            return True, None
        return True, None

    def choose_catalog_value(self, label: str, values: List[str], current: str) -> str:
        print(label + ":")
        for index, value in enumerate(values, start=1):
            print(f"{index}. {value.replace('_', ' ').title() or '(none)'}")
        raw = self.host._input(f"Choose [{current}]: ").strip()
        if not raw:
            return current
        if raw.lower() == "none" and "" in values:
            return ""
        if raw in values:
            return raw
        try:
            index = int(raw) - 1
            if not 0 <= index < len(values):
                raise ValueError("selection out of range")
            return values[index]
        except (ValueError, IndexError):
            print("Invalid selection, keeping current.")
            return current
