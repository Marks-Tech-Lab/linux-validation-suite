from __future__ import annotations

from typing import List, Optional

from .lvs_cli_compat import BackRequested
from .lvs_cli_screen import clear_cli_screen
from .lvs_profile_models import ValidationProfile
from .lvs_run_metadata import RunMetadata
from .lvs_run_setup_controller import RunSetupReviewController
from .lvs_service_models import RunSetupState


class RunSetupReviewLoopMixin:
    """CLI rendering loop for run setup review actions."""

    def _run_setup_review_loop(
        self,
        review_controller: RunSetupReviewController,
        setup: RunSetupState,
        profile: ValidationProfile,
        labels: List[str],
        *,
        readiness=None,
    ) -> Optional[RunMetadata]:
        from .lvs_storage_thermal_execution import release_preparation
        try:
            return self._review_run_settings(review_controller, setup, profile, labels, readiness)
        finally:
            if not getattr(setup, '_thermal_review_accepted', False):
                release_preparation(profile)

    def _review_run_settings(self, review_controller, setup, profile, labels, readiness):
        from .lvs_cli_preflight_summary import compact_cli_preflight_summary
        from .lvs_run_launch import RunLaunchRequest
        from .lvs_storage_thermal_execution import (
            confirm_system_execution, confirmation_summary, limited_coverage, preparation_current, readiness_scope, release_preparation,
            unmonitored_requests,
        )
        from .lvs_storage_thermal_stage import consent_text, record_unmonitored_decision

        reviewed = None
        while True:
            clear_cli_screen()
            print("\nReview Run Settings")
            print(review_controller.overview_text())
            limited = reviewed is not None and limited_coverage(profile, reviewed)
            if reviewed is not None:
                print(confirmation_summary(profile, reviewed))
                print('Thermal Assist coverage is reduced. Select Proceed to accept the listed coverage.'
                      if limited else 'Select Review and run again to start.')
            actions = review_controller.action_specs()
            print("\nActions")
            print("-------")
            choices = {}
            for action in actions:
                detail = f": {action.detail}" if str(action.detail or "").strip() else ""
                key = str(action.key).lower()
                label = 'Proceed with the coverage shown' if limited and action.action == 'run_selected' else action.label or action.target or action.action
                choices[key] = f"{key.upper()}. {label}{detail}"
            if limited:
                choices['retry'] = 'RETRY. Retry Thermal Assist preparation'
            choices["b"] = "B. Back / Cancel"
            for label in choices.values():
                print(label)
            try:
                choose = getattr(self, "_choose_cli_menu", None)
                raw = choose("Select action: ", choices) if choose else self._input("Select action: ")
                choice = raw.strip().lower()
            except (BackRequested, EOFError, KeyboardInterrupt):
                return None
            if review_controller.is_cancel_choice(choice):
                return None
            if limited and choice == 'retry':
                release_preparation(profile)
                reviewed = None
                choice = next(str(action.key).lower() for action in actions if action.action == 'run_selected')
            action = review_controller.action_for_choice(choice)
            if action is None:
                print("Invalid selection.")
                continue
            try:
                if action.action != 'run_selected' and reviewed is not None:
                    release_preparation(profile)
                    reviewed = None
                finalized = review_controller.handle_action(action)
                if finalized is not None:
                    labels[:] = list(setup.labels)
                    thermal = any(stage.enabled and stage.modules.storage_thermal.enabled for stage in profile.stages)
                    if thermal:
                        receipt = profile.__dict__.get('_thermal_execution_preparation', {})
                        if reviewed is None or not preparation_current(profile, receipt) or receipt.get('plans') != reviewed:
                            if readiness is not None:
                                prepared = self.run_flow.prepare_setup_run(readiness, setup)
                                if prepared.preflight_action.blocked:
                                    print(compact_cli_preflight_summary(
                                        prepared.preflight_decision.report,
                                        report_dir=prepared.preflight_action.report_dir), end="")
                                    return None
                            manager = self.privileged_telemetry
                            prompt = manager.thermal_review_prompt()
                            if isinstance(prompt, str):
                                print(prompt)
                                print('1. Authorize Thermal Assist\n2. Continue review without authorization [default]\n3. Return to setup')
                                answer = self._input('Choose [2]: ').strip() or '2'
                                if answer not in {'1', '2'}:
                                    continue
                                if answer == '1':
                                    manager.authorize_supported_features()
                                else:
                                    manager.decline_thermal_authorization()
                            print('Preparing Thermal Assist for Review and run…')
                            reviewed = self.run_launcher.prepare_execution(
                                RunLaunchRequest.from_setup(setup), privilege_manager=self.privileged_telemetry,
                                session_only=True, status=print)
                            requests = unmonitored_requests(profile, reviewed)
                            if requests:
                                print(consent_text(requests))
                                print('1. Approve the listed bounded unmonitored activity\n'
                                      '2. Continue with eligible monitored drives [default]\n3. Cancel run')
                                decision = self._input('Choose [2]: ').strip() or '2'
                                if decision not in {'1', '2'}:
                                    return None
                                record_unmonitored_decision(profile, requests, decision == '1')
                            if readiness is not None:
                                receipt = profile.__dict__.get('_thermal_execution_preparation', {})
                                with readiness_scope(profile, receipt):
                                    final = self.run_flow.prepare_setup_run(readiness, setup)
                                if final.preflight_action.blocked:
                                    print(confirmation_summary(profile, reviewed))
                                    print('This configuration cannot run. Review the effective preflight report.')
                                    if final.preflight_action.report_dir:
                                        print(final.preflight_action.report_dir)
                                    if limited_coverage(profile, reviewed):
                                        print('1. Retry Thermal Assist preparation\n2. Return to menu [default]')
                                        if self._input('Choose [2]: ').strip() == '1':
                                            release_preparation(profile)
                                            reviewed = None
                                            continue
                                    return None
                            continue
                        if not confirm_system_execution(profile, reviewed):
                            print('System-drive readiness changed. Use Review and run again.')
                            return None
                        setup._thermal_review_accepted = True
                    return finalized
            except BackRequested:
                continue
            except KeyboardInterrupt:
                print('Run review cancelled.')
                return None
            except Exception as exc:
                from .lvs_run_flow import run_failure_message
                print(run_failure_message(getattr(self, 'profile_reports', None), setup, exc, review=True))
                return None
            finally:
                review_controller.normalize_setup()
                setup.profile = profile
                labels[:] = list(setup.labels)
