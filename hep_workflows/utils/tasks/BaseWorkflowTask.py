# coding: utf-8

import os
from typing import Optional

import law
import luigi
from law.parameter import NO_STR

from .BaseTask import BaseTask


class BaseWorkflowTask(BaseTask, law.BaseWorkflow):
    """Common base of every batch-submitting task in this package, independent of the batch system.

    It defines what a job requests (request_memory_mb, request_cpus, request_runtime_h, see resource) and the
    runtime parameters (--max-runtime, --runtime-multiplier, --runtime-escalation, see job_runtime_seconds).
    The batch system is chosen by the workflow classes a task inherits besides, e.g.

        class MyTask(BaseWorkflowTask, HTCondorWorkflow, law.LocalWorkflow): ...

    where the first one (HTCondorWorkflow) is the default and translates the requests into its job file.
    """

    max_runtime = law.DurationParameter(
        default=3.0,
        unit='h',
        significant=False,
        description='reference job runtime; default unit is hours; default: 3. '
                    'On the first attempt this is NOT sent to the batch system (the '
                    'default reservation is used); it is the basis for the runtime '
                    'granted to automatically resubmitted jobs, see job_runtime_seconds().',
    )

    runtime_multiplier = luigi.FloatParameter(
        default=1.0,
        significant=False,
        description='scale the requested runtime of every submitted job by this factor '
                    '(e.g. --runtime-multiplier 2 to re-run a tag whose jobs timed out '
                    'with double the reservation); combines multiplicatively with the '
                    'automatic per-retry escalation and, unlike it, also applies on the '
                    'first attempt. default: 1.0',
    )

    runtime_escalation = luigi.BoolParameter(
        default=False,
        significant=False,
        description='enable automatic runtime escalation for resubmitted jobs: a job '
                    'killed for exceeding its reserved runtime is granted progressively '
                    'more wall time on each retry (see BaseWorkflowTask.job_runtime_seconds). '
                    'disabled by default so retries keep requesting the batch-system '
                    'default runtime; pass --runtime-escalation to opt in.',
    )

    # --- resources requested per job ----------------------------------
    # set by subclasses or per AnalysisConfiguration through task_kwargs (see resource), for all tasks
    # ('BaseWorkflowTask') or the tasks of a class and its subclasses (e.g. 'WhizardEventGeneration'):
    #     task_kwargs = { 'WhizardEventGeneration': { 'request_memory_mb': 20000 } }
    # request_cpus None: the default of the batch system. request_runtime_h: runtime in hours requested from the
    # first attempt on (None: batch-system default), see job_runtime_seconds
    request_memory_mb:int = 3000
    request_cpus:Optional[int] = None
    request_runtime_h:Optional[float] = None

    # --- runtime escalation for resubmitted jobs ----------------------
    # A job the batch system killed for exceeding its reserved runtime is resubmitted by law (status "retry").
    # With --runtime-escalation, attempt N is granted max_runtime * runtime_growth_per_retry ** N, capped at
    # max_runtime * max_runtime_growth, so the few stragglers stop bouncing without changing the request of the bulk
    runtime_growth_per_retry:float = 2.0
    max_runtime_growth:float = 4.0

    def resource(self, name:str):
        """request_memory_mb, request_cpus or request_runtime_h of this task, with the task_kwargs of its
        AnalysisConfiguration applied if there is one (see framework.task_setting)"""
        from ...framework import task_setting

        return task_setting(self, name)

    def job_runtime_seconds(self, job_nums) -> Optional[int]:
        """Wall time to request for the job(s) about to be (re)submitted, in seconds, or None to leave the
        batch-system default. Independent of the batch system: its workflow class phrases the request.

        Args:
            job_nums: law job number(s) of this submission. The escalation keys off the largest resubmission
                attempt among them; law persists job_data.attempts in <workflow_type>_jobs_*.json, so the
                granted runtime also grows across separate `law run` invocations.

        - --runtime-escalation: on retries, grow the runtime (see runtime_growth_per_retry); off by default.
        - --runtime-multiplier: scales the result, and forces an explicit request from the first attempt on.
        - request_runtime_h (e.g. via task_kwargs): requested from the first attempt on, replacing max_runtime
          as the base.
        """
        if not isinstance(job_nums, (list, tuple, set, frozenset)):
            job_nums = [job_nums]

        attempts = 0
        if self.runtime_escalation:
            try:
                job_data = self.workflow_proxy.job_data
                attempts = max((int(job_data.attempts.get(jn, 0)) for jn in job_nums), default=0)
            except Exception:
                pass

        multiplier = float(self.runtime_multiplier or 1.0)
        configured = self.resource('request_runtime_h')

        # first attempt and no manual or configured override: keep the batch system default
        if attempts == 0 and abs(multiplier - 1.0) < 1e-9 and configured is None:
            return None

        base = float(configured if configured is not None else self.max_runtime) * 3600.0
        growth = min(self.runtime_growth_per_retry ** attempts, self.max_runtime_growth)

        return max(60, int(round(base * growth * multiplier)))

    @classmethod
    def modify_param_values(cls, params):
        # `law run` only accepts --workflow for the root task, but the batch system is the default
        # workflow of all tasks; HEP_WORKFLOWS_DEFAULT_WORKFLOW=local runs the whole dependency tree
        # locally instead (e.g. for tests), unless a workflow was requested explicitly
        default_workflow = os.getenv('HEP_WORKFLOWS_DEFAULT_WORKFLOW')

        if default_workflow and params.get('workflow') in (None, NO_STR):
            params['workflow'] = default_workflow

        return super().modify_param_values(params)
