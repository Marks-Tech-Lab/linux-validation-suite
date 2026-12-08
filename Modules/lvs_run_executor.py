#!/usr/bin/env python3
"""Run execution wrapper for UI frontends."""

from __future__ import annotations

import contextlib
import traceback
from pathlib import Path
from typing import Any, Callable, Optional

from .lvs_core import now_local_iso
from .lvs_run_execution_context import CallbackStringIO, build_heatsoak_debug, build_profile_run_context
from .lvs_run_lifecycle import phase_line
from .lvs_run_progress import RunProgressEvent, RunStatusSnapshot, RunStatusTracker, parse_progress_event
from .lvs_run_metadata import RunMetadata
from .lvs_service_models import RunResult, RunSetupState


class RunExecutionError(RuntimeError):
    """Carries captured service-run context when execution raises."""

    def __init__(
        self,
        message: str,
        *,
        output: str,
        metadata: RunMetadata,
        progress_events: list[RunProgressEvent],
        run_status: RunStatusSnapshot,
        run_dir: Path | None = None,
        exception_type: str = "",
        traceback_text: str = "",
    ) -> None:
        super().__init__(message)
        self.output = output
        self.metadata = metadata
        self.progress_events = progress_events
        self.run_status = run_status
        self.run_dir = run_dir
        self.exception_type = str(exception_type or "")
        self.traceback_text = str(traceback_text or "")


class RunExecutor:
    """Captures CLI-style run output while delegating actual execution."""

    def __init__(
        self,
        *,
        settings: Any,
        profile_loader: Any,
        orchestrator: Any,
        default_run_metadata: Callable[[Path], RunMetadata],
        ensure_enhanced_telemetry_ready: Callable[[], bool],
        run_heatsoak_if_requested: Callable[..., bool],
    ) -> None:
        self.settings = settings
        self.profile_loader = profile_loader
        self.orchestrator = orchestrator
        self.default_run_metadata = default_run_metadata
        self.ensure_enhanced_telemetry_ready = ensure_enhanced_telemetry_ready
        self.run_heatsoak_if_requested = run_heatsoak_if_requested

    def run_profile_capture_output(
        self,
        profile_path: Path,
        metadata: Optional[RunMetadata] = None,
        heatsoak_minutes: float = 0.0,
        setup: Optional[RunSetupState] = None,
        output_callback: Optional[Callable[[str], None]] = None,
        progress_callback: Optional[Callable[[RunProgressEvent], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        operator_stop_source: str = "cli",
        live_telemetry_callback: Optional[Callable[[Any], None]] = None,
        live_timing_callback: Optional[Callable[[Any], None]] = None,
    ) -> RunResult:
        context = self._profile_run_context(profile_path, metadata, setup)
        profile = context.profile
        labels = context.labels
        run_metadata = context.metadata
        thermal_preparation = profile.__dict__.pop('_thermal_execution_preparation', {})
        progress_events: list[RunProgressEvent] = []
        progress_tracker = RunStatusTracker()

        def capture_line(line: str) -> None:
            if output_callback:
                output_callback(line)
            event = parse_progress_event(line)
            if event is not None:
                progress_events.append(event)
                progress_tracker.update_event(event)
                if progress_callback:
                    progress_callback(event)

        def cancelled() -> bool:
            return bool(cancel_check is not None and cancel_check())

        output = CallbackStringIO(capture_line)
        run_dir = None
        try:
            with contextlib.redirect_stdout(output):
                if cancelled():
                    output.write(phase_line(now_local_iso(), "operator-stop", source=operator_stop_source) + "\n")
                    raise RuntimeError("run cancelled before workload start")
                self._require_runnable(profile_path, profile, labels, thermal_preparation)
                self.ensure_enhanced_telemetry_ready()
                heatsoak_debug = None
                heatsoak_requested = float(heatsoak_minutes or 0.0) > 0
                if float(heatsoak_minutes or 0.0) > 0 and bool(getattr(run_metadata, "advanced_debug_logging", False)):
                    run_dir, heatsoak_debug = build_heatsoak_debug(self.orchestrator, profile.profile_name)
                if heatsoak_requested:
                    output.write(
                        phase_line(
                            now_local_iso(),
                            "heatsoak-start",
                            minutes=f"{float(heatsoak_minutes or 0.0):g}",
                        )
                        + "\n"
                    )
                if cancelled():
                    output.write(phase_line(now_local_iso(), "operator-stop", source=operator_stop_source) + "\n")
                    raise RuntimeError("run cancelled before heatsoak start")
                if not self.run_heatsoak_if_requested(
                    heatsoak_minutes,
                    advanced_debug=heatsoak_debug,
                    cancel_check=cancel_check,
                ):
                    if heatsoak_requested:
                        output.write(
                            phase_line(now_local_iso(), "heatsoak-cancel", verdict="cancelled")
                            + "\n"
                        )
                    raise RuntimeError("run cancelled during heatsoak")
                if heatsoak_requested:
                    output.write(
                        phase_line(now_local_iso(), "heatsoak-end", verdict="completed")
                        + "\n"
                    )
                if cancelled():
                    output.write(phase_line(now_local_iso(), "operator-stop", source=operator_stop_source) + "\n")
                    raise RuntimeError("run cancelled before validation stages")
                run_dir = self._run_with_preparation(
                    profile_path,
                    profile,
                    labels,
                    run_metadata,
                    thermal_preparation=thermal_preparation,
                    run_dir=run_dir,
                    cancel_check=cancel_check,
                    operator_stop_source=operator_stop_source,
                    live_telemetry_callback=live_telemetry_callback,
                    live_timing_callback=live_timing_callback,
                )
        except Exception as exc:
            failure_run_dir = getattr(exc, "lvs_run_dir", run_dir)
            output.write(
                phase_line(
                    now_local_iso(),
                    "run-error",
                    verdict="failed",
                    error=type(exc).__name__,
                )
                + "\n"
            )
            raise RunExecutionError(
                str(exc),
                output=output.getvalue(),
                metadata=run_metadata,
                progress_events=progress_events,
                run_status=progress_tracker.snapshot,
                run_dir=failure_run_dir,
                exception_type=type(exc).__name__,
                traceback_text=traceback.format_exc(),
            ) from exc
        finally:
            if thermal_preparation.get('lease') is not None:thermal_preparation['lease'].close()
        return RunResult(
            run_dir=run_dir,
            output=output.getvalue(),
            metadata=run_metadata,
            progress_events=progress_events,
            run_status=progress_tracker.snapshot,
        )

    def run_profile_direct(
        self,
        profile_path: Path,
        metadata: Optional[RunMetadata] = None,
        heatsoak_minutes: float = 0.0,
        setup: Optional[RunSetupState] = None,
        heatsoak_debug_callback: Optional[Callable[[Path], None]] = None,
    ) -> Optional[Path]:
        """Run a profile without output capture, for the CLI path."""
        context = self._profile_run_context(profile_path, metadata, setup)
        profile = context.profile
        labels = context.labels
        run_metadata = context.metadata
        thermal_preparation = profile.__dict__.pop('_thermal_execution_preparation', {})

        try:
            self._require_runnable(profile_path, profile, labels, thermal_preparation)
            self.ensure_enhanced_telemetry_ready()
            run_dir = None
            heatsoak_debug = None
            if float(heatsoak_minutes or 0.0) > 0 and bool(getattr(run_metadata, "advanced_debug_logging", False)):
                run_dir, heatsoak_debug = build_heatsoak_debug(self.orchestrator, profile.profile_name)
                if run_dir is not None and heatsoak_debug_callback is not None:
                    heatsoak_debug_callback(run_dir / "advanced_debug" / "heatsoak")
            if not self.run_heatsoak_if_requested(heatsoak_minutes, advanced_debug=heatsoak_debug):
                return None
            return self._run_with_preparation(profile_path, profile, labels, run_metadata,
                                              thermal_preparation=thermal_preparation, run_dir=run_dir)
        finally:
            if thermal_preparation.get('lease') is not None:thermal_preparation['lease'].close()

    def _require_runnable(self, profile_path, profile, labels, preparation):
        from .lvs_storage_thermal_execution import readiness_scope
        with readiness_scope(profile, preparation, execution=True):
            if not self.orchestrator.dry_run(profile_path, profile, labels)['runnable']:
                raise RuntimeError('No runnable validation plan. Review the run diagnostics.')

    def _run_with_preparation(self, profile_path, profile, labels, metadata, *, thermal_preparation, **kwargs):
        from .lvs_storage_thermal_execution import execution_scope
        with execution_scope(profile, thermal_preparation):
            return self.orchestrator.run(profile_path, profile, labels, metadata, **kwargs)

    def _profile_run_context(
        self,
        profile_path: Path,
        metadata: Optional[RunMetadata],
        setup: Optional[RunSetupState],
    ):
        try:
            return build_profile_run_context(
                profile_path,
                metadata,
                setup,
                settings=self.settings,
                profile_loader=self.profile_loader,
                default_run_metadata=self.default_run_metadata,
            )
        except BaseException:
            # Context construction precedes normal executor cleanup. A failed
            # metadata/setup callback must not leave a no-work helper held open.
            if setup is not None:
                receipt=setup.profile.__dict__.pop('_thermal_execution_preparation', {})
                if receipt.get('lease') is not None:receipt['lease'].close()
            raise
