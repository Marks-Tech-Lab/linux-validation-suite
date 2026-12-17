from __future__ import annotations

"""Textual TUI run execution and post-run adapter methods."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import threading
import time
from pathlib import Path

from Modules.lvs_run_progress import RunProgressEvent
from Modules.lvs_run_timing import calculate_run_timing
from Modules.lvs_service_models import FrontendActionSpec
from Modules.lvs_tui_input_state import tui_input_state
from Modules.lvs_tui_post_run_flow import (
    POST_RUN_ACTION_COMPLETE,
    POST_RUN_ACTION_FAILED,
    POST_RUN_ACTION_UPLOAD_PROMPT,
    POST_RUN_ACTION_WALL_WATTAGE,
    TuiPostRunPromptSpec,
    post_run_completion_transition,
    post_run_prompt_presentation,
    post_run_skip_upload_base_text,
    post_run_upload_prompt_spec,
    post_run_wall_wattage_prompt_spec,
    should_prompt_for_post_run_upload,
)
from Modules.lvs_tui_run_presentation import (
    initial_run_active_presentation,
    live_detail_content_width,
    live_snapshot_detail_text,
    live_snapshot_is_stale,
    locked_post_run_upload_text,
    locked_post_run_wall_wattage_text,
    locked_run_detail_text,
    post_run_operator_presentation,
    run_confirmation_presentation,
)
from Modules.lvs_tui_run_execution_flow import (
    apply_run_output_line,
    interaction_locked,
    run_progress_text,
    run_success_thread_text,
    tail_text,
    upload_active_detail,
    upload_active_presentation,
    upload_finish_result,
    upload_not_ready_detail,
    upload_thread_failure_text,
    upload_target_result_dir,
    upload_return_view_mode,
    upload_workflow_detail,
    uploaded_result_dir,
)
from Modules.lvs_tui_view_models import profile_row_label


class TuiRunExecutionAdapterMixin:
    async def _apply_post_run_prompt_spec(self, spec: TuiPostRunPromptSpec) -> None:
        presentation = post_run_prompt_presentation(spec)
        if presentation.view_mode:
            self.view_mode = presentation.view_mode
        self._apply_input_state(
            tui_input_state(
                presentation.pending_field,
                placeholder=presentation.placeholder,
                detail=presentation.detail,
                enabled=presentation.enabled,
                focus=presentation.focus,
            )
        )
        if presentation.sidebar_title:
            self.query_one("#sidebar-title").update(presentation.sidebar_title)
        if presentation.sidebar_options:
            list_view = self.query_one("#items")
            await self._replace_sidebar_labels(
                list_view,
                list(presentation.sidebar_options),
                selected_index=presentation.selected_index,
                focus=True,
            )
        self._set_status(presentation.status)

    def action_run_selected(self) -> None:
        if (getattr(self, '_thermal_preparing', False)
                or getattr(self, 'pending_input_field', None) in {'__thermal_authorization', '__thermal_limited'}):
            return
        if self.view_mode == "settings":
            self._set_detail(self.service.toggle_bool_setting_text("google_drive_move_to_uploaded_on_success"))
            self._set_status("Settings updated | toggle move successful uploads")
            return
        if self.view_mode not in {"profiles", "setup"} or self.selected_profile is None:
            self._set_detail("Select a profile first.")
            return
        if self.run_in_progress:
            self._set_detail("A run is already in progress.")
            return
        if self.run_setup is None or self.run_setup.profile_path != self.selected_profile.path:
            self.run_setup = self.service.create_run_setup(self.selected_profile.path)
        run_action = next(
            (action for action in self.service.setup_action_specs(self.run_setup) if action.action == "run_selected"),
            FrontendActionSpec("u", "run_selected", label="Review and run"),
        )
        self._handle_sync_run_setup_action(run_action)
        if not self.confirm_run:
            request = None
            try:
                prepared_flow = self._prepare_run_confirmation_flow(save_blocked_report=False)
                from .lvs_storage_thermal_stage import consent_requests
                requests = consent_requests(prepared_flow.preflight_decision.report, self.run_setup.profile)
                if requests:
                    self._prompt_thermal_coverage(requests)
                    return
                readiness_text = self._prepared_run_readiness_text(prepared_flow)
                can_run = not bool(getattr(getattr(prepared_flow, "preflight_action", None), "blocked", False))
                request = getattr(prepared_flow, "launch_request", None)
            except Exception as exc:
                from Modules.lvs_run_flow import run_failure_message
                self._set_detail(run_failure_message(getattr(self.service, 'profile_reports', None),
                                                     self.run_setup, exc, review=True))
                return
            if can_run and request is not None and any(
                    stage.enabled and stage.modules.storage_thermal.enabled for stage in request.setup.profile.stages):
                self._begin_thermal_review(request)
                return
            self.confirm_run = can_run
            presentation = run_confirmation_presentation(
                profile_name=self.selected_profile.name,
                setup_summary=self.service.run_setup_summary_text(self.run_setup),
                readiness_text=readiness_text,
                can_run=can_run,
            )
            self._set_detail(presentation.detail)
            return
        try:
            from Modules.lvs_storage_thermal_execution import readiness_scope
            profile = self.run_setup.profile
            with readiness_scope(profile, profile.__dict__.get('_thermal_execution_preparation', {})):
                prepared_flow = self._prepare_run_confirmation_flow(save_blocked_report=True)
            if bool(getattr(getattr(prepared_flow, "preflight_action", None), "blocked", False)):
                self.confirm_run = False
                self._set_detail(
                    run_confirmation_presentation(
                        profile_name=self.selected_profile.name,
                        setup_summary=self.service.run_setup_summary_text(self.run_setup),
                        readiness_text="This configuration cannot run. Review the effective preflight report.",
                        can_run=False,
                    ).detail
                )
                return
        except Exception as exc:
            self.confirm_run = False
            from Modules.lvs_run_flow import run_failure_message
            self._set_detail(run_failure_message(getattr(self.service, 'profile_reports', None),
                                                 self.run_setup, exc, review=True))
            return
        review = self.__dict__.pop('_thermal_review', None)
        self.confirm_run = False
        if review:
            from Modules.lvs_storage_thermal_execution import confirm_system_execution, preparation_current, release_preparation
            request, plans = review
            profile = request.setup.profile
            receipt = profile.__dict__.get('_thermal_execution_preparation', {})
            if (request.setup is not prepared_flow.launch_request.setup
                    or not preparation_current(profile, receipt) or receipt.get('plans') != plans
                    or not confirm_system_execution(profile, plans)):
                release_preparation(profile)
                self._set_detail('Run readiness changed. Use Review and run again.')
                return
        try:
            self._start_confirmed_run()
        except BaseException:
            if review:
                release_preparation(profile)
            raise

    def _discard_thermal_review(self):
        review = self.__dict__.pop('_thermal_review', None) or self.__dict__.pop('_thermal_pending_review', None)
        self.__dict__.pop('_thermal_pending_requests', None)
        self.__dict__.pop('_thermal_authorization_request', None)
        if review:
            from Modules.lvs_storage_thermal_execution import release_preparation
            release_preparation(review[0].setup.profile)

    def _begin_thermal_review(self, request):
        manager = self.service.privileged_telemetry
        prompt = manager.thermal_review_prompt()
        if isinstance(prompt, str):
            self._apply_input_state(tui_input_state(
                '__thermal_authorization', placeholder='1 authorize, Enter/2 continue, 3 return',
                detail=prompt + '\n\n1. Authorize Thermal Assist\n'
                '2. Continue review without authorization [default]\n3. Return to setup',
                enabled=True, focus=True))
            self._thermal_authorization_request = request
            return
        self._start_thermal_preparation(request)

    def _start_thermal_preparation(self, request):
        self._thermal_preparing = True
        self._thermal_review_cancelled = False
        self._thermal_preparation_task = asyncio.create_task(self._prepare_thermal_review(request))

    def _answer_thermal_authorization(self, choice):
        request = self.__dict__.pop('_thermal_authorization_request', None)
        if request is None or request.setup is not self.run_setup or choice not in {'', '1', '2'}:
            self._set_detail('Run review cancelled.')
            return
        manager = self.service.privileged_telemetry
        if choice == '1':
            from textual.app import SuspendNotSupported
            try:
                if manager.sudo_noninteractive_ready():
                    manager.authorize_supported_features()
                else:
                    with self.suspend():
                        try:
                            manager.authorize_supported_features()
                        except KeyboardInterrupt:
                            manager.decline_thermal_authorization()
            except SuspendNotSupported:
                manager.fail_thermal_authorization('This terminal cannot host a foreground sudo prompt')
        else:
            manager.decline_thermal_authorization()
        self._start_thermal_preparation(request)

    def _prompt_thermal_coverage(self, requests):
        from .lvs_storage_thermal_stage import consent_text
        self._apply_input_state(tui_input_state(
            '__thermal_coverage', placeholder='1 approve, Enter/2 monitored only, 3 cancel run',
            detail=consent_text(requests) + '\n\n1. Approve bounded unmonitored activity\n'
            '2. Continue with eligible monitored drives [default]\n3. Cancel run', enabled=True, focus=True))
        self._thermal_pending_requests = requests

    def _show_thermal_run_confirmation(self, request, plans):
        from Modules.lvs_storage_thermal_execution import confirmation_summary, limited_coverage, readiness_scope
        profile = request.setup.profile
        with readiness_scope(profile, profile.__dict__.get('_thermal_execution_preparation', {})):
            final = self._prepare_run_confirmation_flow(save_blocked_report=True)
        can_run = not final.preflight_action.blocked
        readiness_text = self._prepared_run_readiness_text(final)
        if not can_run:
            readiness_text = 'This configuration cannot run. Review the effective preflight report.'
            report_dir = getattr(final.preflight_action, 'report_dir', None)
            if report_dir:
                readiness_text += f'\n{report_dir}'
        presentation = run_confirmation_presentation(
            profile_name=self.selected_profile.name,
            setup_summary=self.service.run_setup_summary_text(self.run_setup),
            readiness_text=readiness_text + '\n\n' + confirmation_summary(profile, plans),
            can_run=can_run,
        )
        self._set_detail(presentation.detail)
        self._set_status('Review and run')
        limited = limited_coverage(profile, plans)
        if limited:
            choices = ('1. Proceed with the coverage shown\n' if can_run else '')
            self._apply_input_state(tui_input_state(
                '__thermal_limited', placeholder=('1 proceed, ' if can_run else '') + '2 retry, Enter/3 return',
                detail=self.service.run_setup_summary_text(self.run_setup) + '\n\n' + readiness_text + '\n\n'
                + confirmation_summary(profile, plans) + '\n\nThermal Assist coverage is reduced.\n'
                + choices + '2. Retry Thermal Assist preparation\n3. Return to setup [default]',
                enabled=True, focus=True))
        if can_run or limited:
            self._thermal_review = (request, plans)
            if can_run:
                self.confirm_run = True
        return can_run or limited

    async def _prepare_thermal_review(self, request):
        from Modules.lvs_storage_thermal_execution import (
            PreparationCancelled, release_preparation, unmonitored_requests,
        )

        loop = asyncio.get_running_loop()
        abandoned = threading.Event()
        handed_off = False
        pending = None
        executor = ThreadPoolExecutor(max_workers=1)
        self._set_detail('Preparing Thermal Assist for Review and run…')

        def prepare():
            try:
                return self.service.run_launcher.prepare_execution(
                    request, privilege_manager=getattr(self.service, 'privileged_telemetry', None),
                    session_only=True, status=lambda message: loop.call_soon_threadsafe(self._set_status, message),
                    cancel_check=lambda: abandoned.is_set() or self._thermal_review_cancelled)
            finally:
                if abandoned.is_set():
                    release_preparation(request.setup.profile)

        try:
            pending = loop.run_in_executor(executor, prepare)
            plans = await asyncio.shield(pending)
            if (self._thermal_review_cancelled or self.run_setup is not request.setup
                    or self.view_mode not in {'setup', 'profiles'}):
                return
            requests = unmonitored_requests(request.setup.profile, plans)
            if requests:
                self._prompt_thermal_coverage(requests)
                self._thermal_pending_review = (request, plans)
                handed_off = True
            else:
                handed_off = self._show_thermal_run_confirmation(request, plans)
        except PreparationCancelled:
            pass
        except Exception as exc:
            from Modules.lvs_run_flow import run_failure_message
            self._set_detail(run_failure_message(getattr(self.service, 'profile_reports', None),
                                                 request.setup, exc, review=True))
        finally:
            self._thermal_preparing = False
            if not handed_off:
                abandoned.set()
                if pending is not None and not pending.done():
                    pending.add_done_callback(lambda _: release_preparation(request.setup.profile))
                else:
                    release_preparation(request.setup.profile)
            executor.shutdown(wait=False)
            if self._thermal_review_cancelled:
                self._set_detail('Run review cancelled.')

    def _start_confirmed_run(self):
        self.confirm_run = False
        self.run_in_progress = True
        self.run_cancel_requested = False
        self.run_cancel_event.clear()
        profile = self.selected_profile
        self.run_live_lines = []
        self.run_live_telemetry_snapshot = None
        self.run_timing_anchor = None
        self.run_timing_snapshot = None
        self.run_live_telemetry_detail = False
        self.run_live_profile_name = profile.name
        self.run_live_phase_line = ""
        self.run_status_tracker.reset()
        self.view_mode = "run_active"
        presentation = initial_run_active_presentation(
            profile.name,
            float(self.run_setup.heatsoak_minutes or 0.0) if self.run_setup else 0.0,
        )
        self._set_status(presentation.status)
        self._set_detail(presentation.detail)
        asyncio.create_task(self._show_run_active_sidebar())
        try:
            self.set_timer(0.1, lambda: self._set_detail(self._run_progress_text()))
        except Exception:
            pass
        thread = threading.Thread(target=self._run_profile_thread, args=(profile,), daemon=True)
        thread.start()

    def action_edit_wall_wattage(self) -> None:
        if self.view_mode == "settings":
            self._set_detail(self.service.toggle_bool_setting_text("prompt_for_wall_wattage"))
            self._set_status("Settings updated | wall-wattage prompt")
            return
        if self.last_run_dir is None or self.last_run_metadata is None:
            self._set_detail("No completed TUI run is available for wall-wattage entry yet.")
            return
        outcome = self.service.wall_wattage_prompt_outcome(self.last_run_dir)
        spec = post_run_wall_wattage_prompt_spec(
            outcome,
            placeholder="Enter max wall wattage, for example 850 or 850W, then press Enter",
        )
        self._apply_input_state(
            tui_input_state(
                spec.pending_field,
                placeholder=spec.placeholder,
                detail=spec.detail,
                enabled=spec.enabled,
                focus=spec.focus,
            )
        )
        self._set_status(spec.status)

    def action_upload_last_result(self) -> None:
        if self.view_mode == "settings":
            self._set_detail(self.service.toggle_bool_setting_text("google_drive_prompt_after_run"))
            self._set_status("Settings updated | Google Drive upload prompt")
            return
        self._start_upload_last_result()

    def _start_upload_last_result(self) -> bool:
        result_dir = upload_target_result_dir(
            self.view_mode,
            getattr(self, "selected_result", None),
            self.last_run_dir,
        )
        if result_dir is None:
            message = (
                "Select a result folder in Results before uploading."
                if self.view_mode == "results"
                else "No completed TUI run is available for upload yet."
            )
            self._set_detail(self._post_run_operator_text(None, message))
            return False
        if self.upload_in_progress:
            active_dir = getattr(self, "upload_result_dir", None) or result_dir
            self._set_detail(
                upload_workflow_detail(
                    title="Google Drive Upload",
                    result_dir=active_dir,
                    status="uploading",
                    body=upload_active_detail(active_dir),
                )
            )
            return False
        self._set_status("Checking Google Drive readiness")
        readiness = self.service.google_drive_readiness()
        if not readiness.get("ready"):
            self._set_detail(
                upload_workflow_detail(
                    title="Google Drive Upload Not Ready",
                    result_dir=result_dir,
                    status="not ready",
                    body=upload_not_ready_detail(result_dir, readiness),
                )
            )
            self._set_status("Google Drive not ready")
            return False
        self.upload_return_view_mode = upload_return_view_mode(self.view_mode)
        self.upload_result_dir = result_dir
        self.upload_in_progress = True
        presentation = upload_active_presentation(result_dir)
        self.view_mode = presentation.view_mode
        self._rendered_context_action_mode = None
        self._rendered_global_action_mode = None
        self._set_status(presentation.status)
        self._set_detail(
            upload_workflow_detail(
                title="Google Drive Upload",
                result_dir=result_dir,
                status="uploading",
                body=upload_active_detail(result_dir),
            )
        )
        self._refresh_global_action_buttons()
        asyncio.create_task(self._show_upload_active_sidebar(presentation))
        thread = threading.Thread(target=self._upload_last_result_thread, args=(result_dir,), daemon=True)
        thread.start()
        return True

    def _run_profile_thread(self, profile) -> None:
        setup = self.run_setup
        try:
            metadata = setup.metadata if setup is not None else None
            heatsoak_minutes = float(setup.heatsoak_minutes or 0.0) if setup is not None else 0.0
            result = self.service.run_profile_capture_output(
                profile.path,
                metadata=metadata,
                heatsoak_minutes=heatsoak_minutes,
                setup=setup,
                output_callback=lambda line: self.call_from_thread(self._append_run_output_line, line),
                progress_callback=lambda event: self.call_from_thread(self._append_run_progress_event, event),
                live_telemetry_callback=lambda snapshot: self.call_from_thread(
                    self._append_live_telemetry_snapshot, snapshot
                ),
                live_timing_callback=lambda anchor: self.call_from_thread(
                    self._append_run_timing_anchor, anchor
                ),
                cancel_check=self.run_cancel_event.is_set,
                operator_stop_source="tui",
            )
            text = run_success_thread_text(self.service, result)
        except Exception as exc:
            from Modules.lvs_run_flow import run_failure_message
            text = run_failure_message(getattr(self.service, 'profile_reports', None), setup, exc)
            result = None
        finally:
            if setup is not None:
                from Modules.lvs_storage_thermal_execution import release_preparation
                release_preparation(setup.profile)
        self.call_from_thread(self._finish_run_from_thread, text, result)

    def _append_run_output_line(self, line: str) -> None:
        self.run_status_tracker.update_line(line)
        update = apply_run_output_line(
            line=line,
            output_lines=self.run_live_lines,
            phase_line=self.run_live_phase_line,
            status_snapshot=self.run_status_tracker.snapshot,
            tracker_status_text=self.run_status_tracker.status_text(96),
        )
        if update is None:
            return
        self.run_live_lines = update.output_lines
        self.run_live_phase_line = update.phase_line
        if update.is_progress:
            self._set_status(f"Run active | {update.status_text}")
        if self.run_in_progress:
            self._refresh_run_detail()

    def _append_run_progress_event(self, event: RunProgressEvent) -> None:
        self.run_status_tracker.update_event(event)
        self.run_live_phase_line = event.raw_line
        self._set_status(f"Run active | {self.run_status_tracker.status_text(96)}")
        if self.run_in_progress:
            self._refresh_run_detail()

    def _append_live_telemetry_snapshot(self, snapshot) -> None:
        self.run_live_telemetry_snapshot = snapshot
        self._refresh_live_system_pane()
        if self.run_in_progress and self.run_live_telemetry_detail:
            self._refresh_run_detail()

    def _append_run_timing_anchor(self, anchor) -> None:
        self.run_timing_anchor = anchor
        tracker_snapshot = self.run_status_tracker.snapshot
        position = getattr(anchor, "current_stage_position", None)
        stages = getattr(anchor, "stages", ())
        if position is not None and 0 <= position < len(stages):
            tracker_snapshot.stage = stages[position].label
        if getattr(anchor, "lifecycle", "") == "preparing":
            tracker_snapshot.status = "stage_preparing"
            tracker_snapshot.elapsed = ""
            tracker_snapshot.remaining = ""
            tracker_snapshot.stage_elapsed = ""
            tracker_snapshot.stage_remaining = ""
        elif getattr(anchor, "lifecycle", "") == "between_stages":
            tracker_snapshot.status = "between_stages"
            tracker_snapshot.elapsed = ""
            tracker_snapshot.remaining = ""
            tracker_snapshot.stage_elapsed = ""
            tracker_snapshot.stage_remaining = ""
        elif getattr(anchor, "lifecycle", "") == "finalizing":
            tracker_snapshot.status = "run_finalizing"
        elif getattr(anchor, "lifecycle", "") == "completed":
            tracker_snapshot.status = "run_complete"
            tracker_snapshot.active = False
        elif getattr(anchor, "lifecycle", "") == "aborted":
            tracker_snapshot.status = "run_aborted"
            tracker_snapshot.active = False
        elif getattr(anchor, "lifecycle", "") == "stopped":
            tracker_snapshot.status = "run_failed"
            tracker_snapshot.active = False
        self._refresh_run_timing_display()

    def _refresh_run_timing_display(self) -> None:
        anchor = getattr(self, "run_timing_anchor", None)
        if anchor is None:
            return
        self.run_timing_snapshot = calculate_run_timing(anchor, time.monotonic())
        if self.run_in_progress:
            self._refresh_run_detail()

    def _refresh_run_detail(self) -> None:
        snapshot = getattr(self, "run_live_telemetry_snapshot", None)
        if getattr(self, "run_live_telemetry_detail", False) and snapshot is not None:
            terminal_width = int(getattr(getattr(self, "size", None), "width", 0) or 0)
            self._update_run_detail_content(
                live_snapshot_detail_text(
                    snapshot,
                    stale=live_snapshot_is_stale(snapshot, time.monotonic()),
                    content_width=live_detail_content_width(terminal_width),
                    timing_snapshot=getattr(self, "run_timing_snapshot", None),
                )
            )
            return
        self._update_run_detail_content(self._run_progress_text())

    def _update_run_detail_content(self, text: str) -> None:
        update_content = getattr(self, "_update_detail_content", None)
        if callable(update_content):
            update_content(text)
            return
        self._set_detail(text)

    def action_telemetry_detail(self) -> None:
        if not self.run_in_progress:
            self._set_status("Live telemetry detail is available during a run")
            return
        self.run_live_telemetry_detail = not bool(getattr(self, "run_live_telemetry_detail", False))
        self._set_status(
            "Run active | telemetry detail" if self.run_live_telemetry_detail else "Run active | progress detail"
        )
        self._refresh_run_detail()

    def _run_progress_text(self) -> str:
        return run_progress_text(
            profile_name=self.run_live_profile_name,
            status_snapshot=self.run_status_tracker.snapshot,
            phase_line=self.run_live_phase_line,
            events=self.run_status_tracker.events,
            output_lines=self.run_live_lines,
            timing_snapshot=getattr(self, "run_timing_snapshot", None),
        )

    def _request_run_cancel(self) -> None:
        if not self.run_in_progress:
            self._set_status("No active run to cancel")
            return
        if not self.run_cancel_requested:
            self.run_cancel_requested = True
            self.run_cancel_event.set()
        self._set_status("Run cancel requested | stopping safely")
        self._set_detail(
            locked_run_detail_text(
                profile_name=self.run_live_profile_name,
                status_snapshot=self.run_status_tracker.snapshot,
                phase_line=self.run_live_phase_line,
                events=self.run_status_tracker.events,
                cancel_requested=True,
                timing_snapshot=getattr(self, "run_timing_snapshot", None),
            )
        )

    def _upload_last_result_thread(self, result_dir: Path) -> None:
        try:
            payload = self.service.upload_result_folder(result_dir)
            text = self.service.upload_result_outcome(payload).text
        except Exception as exc:
            payload = {}
            text = upload_thread_failure_text(exc)
        self.call_from_thread(self._finish_upload_from_thread, text, payload)

    def _finish_run_from_thread(self, text: str, result) -> None:
        self.run_in_progress = False
        self.run_live_telemetry_detail = False
        self.run_cancel_requested = False
        self.run_cancel_event.clear()
        self.confirm_run = False
        if result is not None:
            self.last_run_dir = result.run_dir
            self.last_run_metadata = result.metadata
            if self.run_setup is not None:
                try:
                    self.service.save_run_setup_history(self.run_setup)
                except Exception:
                    pass
        # One-off configuration belongs to this completed attempt only.
        self.run_setup = None
        transition = post_run_completion_transition(
            result_available=result is not None,
            completed_text=text,
            prompt_for_wall_wattage=(
                result is not None and bool(getattr(self.service.settings, "prompt_for_wall_wattage", True))
            ),
            prompt_for_upload=(result is not None and self._should_post_run_upload_prompt()),
        )
        if transition.action == POST_RUN_ACTION_WALL_WATTAGE:
            asyncio.create_task(
                self._restore_profiles_sidebar_and_begin_wall_wattage_prompt(transition.detail)
            )
            return
        if transition.action == POST_RUN_ACTION_UPLOAD_PROMPT:
            if self._queue_post_run_upload_prompt(transition.detail):
                return
            transition = post_run_completion_transition(
                result_available=True,
                completed_text=transition.detail,
                prompt_for_wall_wattage=False,
                prompt_for_upload=False,
            )
        if transition.action in {POST_RUN_ACTION_COMPLETE, POST_RUN_ACTION_FAILED}:
            asyncio.create_task(self._restore_profiles_sidebar_after_post_run())
            self._set_status(transition.status)
            self._set_detail(
                self._post_run_operator_text(
                    self.last_run_dir if result is not None else None,
                    transition.detail,
                )
            )

    def _begin_post_run_wall_wattage_prompt(self, completed_text: str) -> None:
        outcome = self.service.wall_wattage_prompt_outcome(self.last_run_dir, completed_text)
        spec = post_run_wall_wattage_prompt_spec(outcome)
        self._apply_input_state(
            tui_input_state(
                spec.pending_field,
                placeholder=spec.placeholder,
                detail=spec.detail,
                enabled=spec.enabled,
                focus=spec.focus,
            )
        )
        self._set_status(spec.status)

    async def _restore_profiles_sidebar_and_begin_wall_wattage_prompt(
        self,
        completed_text: str,
    ) -> None:
        # Sidebar restoration focuses the list, so it must complete before the
        # wall-wattage input takes final focus.
        await self._restore_profiles_sidebar_after_post_run()
        self._begin_post_run_wall_wattage_prompt(completed_text)

    def _should_post_run_upload_prompt(self) -> bool:
        return should_prompt_for_post_run_upload(
            self.last_run_dir,
            bool(getattr(self.service.settings, "google_drive_prompt_after_run", True)),
        )

    def _queue_post_run_upload_prompt(self, completed_text: str) -> bool:
        if not self._should_post_run_upload_prompt():
            return False
        asyncio.create_task(self._begin_post_run_upload_prompt(completed_text))
        return True

    async def _begin_post_run_upload_prompt(self, completed_text: str) -> None:
        if not self._should_post_run_upload_prompt():
            self._set_detail(self._post_run_operator_text(self.last_run_dir, completed_text))
            self._set_status("Run complete")
            return
        self.post_run_upload_prompt_text = completed_text
        outcome = self.service.upload_prompt_outcome(self.last_run_dir, completed_text)
        spec = post_run_upload_prompt_spec(outcome)
        await self._apply_post_run_prompt_spec(spec)
        self._set_detail(
            upload_workflow_detail(
                title="Google Drive Upload Prompt",
                result_dir=self.last_run_dir,
                status=spec.status,
                body=(
                    f"{spec.detail}\n\n"
                    "Choose Upload to Google Drive or Skip upload from the left-side list."
                ),
            )
        )

    async def _select_post_run_upload_option(self, index: int) -> None:
        self.pending_input_field = None
        self.pending_input_blank_default = ""
        if index == 0:
            self.post_run_upload_prompt_text = ""
            if not self._start_upload_last_result():
                await self._restore_profiles_sidebar_after_post_run()
            return
        await self._skip_post_run_upload_prompt()

    async def _skip_post_run_upload_prompt(self) -> None:
        base_text = post_run_skip_upload_base_text(
            self.post_run_upload_prompt_text,
            self._post_run_text(self.last_run_dir) if self.last_run_dir is not None else "Run complete",
        )
        await self._restore_profiles_sidebar_after_post_run()
        outcome = self.service.upload_skipped_outcome(base_text)
        self._set_detail(
            upload_workflow_detail(
                title="Google Drive Upload Skipped",
                result_dir=self.last_run_dir,
                status="skipped",
                body=outcome.text,
            )
        )
        self._set_status(outcome.status)

    async def _restore_profiles_sidebar_after_post_run(self) -> None:
        self.view_mode = "profiles"
        self.pending_input_field = None
        self.pending_input_blank_default = ""
        self.post_run_upload_prompt_text = ""
        self.query_one("#sidebar-title").update(
            f"Profiles | {self.service.environment_mode_label()}"
        )
        list_view = self.query_one("#items")
        self.profiles = self.service.list_profiles()
        selected_index = 0
        for index, profile in enumerate(self.profiles):
            if self.selected_profile and profile.path == self.selected_profile.path:
                selected_index = index
        await self._replace_sidebar_labels(
            list_view,
            [profile_row_label(profile) for profile in self.profiles],
            selected_index=selected_index if self.profiles else None,
        )
        self._focus_items()

    async def _show_run_active_sidebar(self) -> None:
        if not self.run_in_progress:
            return
        presentation = initial_run_active_presentation(self.run_live_profile_name or "-")
        self.query_one("#sidebar-title").update(presentation.sidebar_title)
        list_view = self.query_one("#items")
        await self._replace_sidebar_labels(
            list_view,
            list(presentation.sidebar_rows),
            selected_index=0,
        )

    async def _show_upload_active_sidebar(self, presentation=None) -> None:
        if not self.upload_in_progress or self.view_mode != "upload_active":
            return
        current = presentation or upload_active_presentation(getattr(self, "upload_result_dir", None))
        self.query_one("#sidebar-title").update(current.sidebar_title)
        list_view = self.query_one("#items")
        list_view.disabled = False
        await self._replace_sidebar_labels(
            list_view,
            list(current.sidebar_rows),
            selected_index=0,
        )
        list_view.disabled = True

    def _interaction_locked(self) -> bool:
        return interaction_locked(self.run_in_progress, self.pending_input_field) or bool(
            getattr(self, "upload_in_progress", False)
        )

    def _show_locked_interaction_message(self, cancel_requested: bool = False) -> None:
        if self.run_in_progress:
            if cancel_requested:
                self._request_run_cancel()
                return
            self._set_status("Run active | navigation locked")
            self._set_detail(
                locked_run_detail_text(
                    profile_name=self.run_live_profile_name,
                    status_snapshot=self.run_status_tracker.snapshot,
                    phase_line=self.run_live_phase_line,
                    events=self.run_status_tracker.events,
                    cancel_requested=cancel_requested,
                    timing_snapshot=getattr(self, "run_timing_snapshot", None),
                )
            )
            return
        if self.upload_in_progress:
            self._set_status("Google Drive upload active | navigation locked")
            self._set_detail(
                upload_workflow_detail(
                    title="Google Drive Upload",
                    result_dir=getattr(self, "upload_result_dir", None),
                    status="uploading",
                    body=upload_active_detail(getattr(self, "upload_result_dir", None) or Path("-")),
                )
            )
            return
        if self.pending_input_field == "__post_wall_wattage":
            self._set_status("Run complete | waiting for wall wattage")
            self._set_detail(locked_post_run_wall_wattage_text())
            return
        if self.pending_input_field == "__post_upload_prompt" or self.view_mode == "post_run_upload_picker":
            self._set_status("Run complete | waiting for upload choice")
            self._set_detail(locked_post_run_upload_text())
            return
        if self.pending_input_field:
            self._set_status("Input active")
            self._set_detail("Finish or cancel the active input before changing views.")

    def _finish_upload_from_thread(self, text: str, payload: dict) -> None:
        self.upload_in_progress = False
        source_dir = getattr(self, "upload_result_dir", None) or self.last_run_dir
        moved_to = uploaded_result_dir(payload)
        if moved_to is not None and source_dir == self.last_run_dir:
            self.last_run_dir = moved_to
        status, detail, _outcome = upload_finish_result(payload, text, self.service)
        upload_status = ""
        if isinstance(payload, dict) and payload.get("result"):
            upload_status = str(payload.get("result"))
        completed_result_dir = moved_to or source_dir
        completed_detail = upload_workflow_detail(
            title="Google Drive Upload Complete",
            result_dir=completed_result_dir,
            status=upload_status or status,
            body=detail,
        )
        return_mode = upload_return_view_mode(getattr(self, "upload_return_view_mode", "results"))
        if moved_to is not None and return_mode == "results":
            self.selected_result = None
        self.upload_result_dir = None
        self.view_mode = return_mode
        asyncio.create_task(self._restore_navigation_after_upload(return_mode, status, completed_detail))

    async def _restore_navigation_after_upload(self, return_mode: str, status: str, detail: str) -> None:
        try:
            self.query_one("#items").disabled = False
        except Exception:
            pass
        if return_mode == "profiles":
            await self.action_show_profiles()
        else:
            await self.action_show_results()
        self.upload_return_view_mode = "results"
        self._rendered_context_action_mode = None
        self._rendered_global_action_mode = None
        self._set_status(status)
        self._set_detail(detail)
        self._refresh_global_action_buttons()

    def _post_run_text(self, result_dir: Path) -> str:
        return self.service.run_complete_outcome(result_dir).text

    def _post_run_operator_text(self, result_dir: Path | None, text: str, *, upload_status: str = "") -> str:
        artifact_item = None
        if result_dir is not None:
            try:
                artifact_item = self.service.result_artifact_inventory_item(result_dir)
            except Exception:
                artifact_item = None
        return post_run_operator_presentation(
            text,
            result_dir=result_dir,
            artifact_item=artifact_item,
            upload_status=upload_status,
        )

    def _tail_text(self, text: str, limit: int) -> str:
        return tail_text(text, limit)
