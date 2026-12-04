"""Example of using hep_workflows without an AnalysisConfiguration: the tasks are subclassed and the methods which
would read the configuration (e.g. the Whizard runs, the SGV inputs) are overwritten. The tag (default: test) only
names the output directories and need not be registered.

    law run TestIndex550bbbb --module hep_workflows.configs.test_e550_bbbb
"""

from typing import cast
import os, subprocess

from hep_workflows.tasks_generator import (WhizardEventGeneration, WhizardIntegration, WhizardSteeringFileConstructor,
                                           whizard_runs)
from hep_workflows.tasks_sim import AbstractSGVExternalReadJob, FastSimSGV
from hep_workflows.configs.common import EXAMPLE_WHIZARD_TEMPLATE_DIR
from hep_workflows.tasks_index import AbstractIndex
from hep_workflows.utils.tasks import BaseTask
from hep_workflows.utils.types import WhizardOption
from hep_workflows.framework import BaseWorkflowTask, HTCondorWorkflow
import law

class TestBatchEnvironmentE550bbbb(BaseTask):
    """Writes the environment of the task (`set`) to env.txt, e.g. to compare it between local and batch runs"""

    def output(self):
        return self.local_target('env.txt')

    def run(self):
        subprocess.check_output([f'mkdir -p "{self.output().absdirname}" && set > "{self.output().abspath}"'], shell=True)

class TestExampleWorkflow(BaseWorkflowTask, HTCondorWorkflow):
    """Minimal workflow: 10 branches, each writing one line computed from its branch data"""

    def create_branch_map(self):
        branch_map = {}

        for i in range(10):
            branch_map[i] = ( i, 'some_other_argument' )

        return branch_map

    def output(self):
        return self.local_target(f'{self.branch}.txt')

    def computation(self, value):
        return value ** 2

    def run(self):
        i, arg = cast(tuple, self.branch_data)

        target = self.output()
        parent = cast(law.LocalDirectoryTarget, target.parent)
        parent.touch()

        with open(cast(str, target.abspath), 'w') as file:
            file.write(f'computation({i}) = {self.computation(i)}; arg = {arg}')

# Whizard: the runs are defined by the steering file task (instead of AnalysisConfiguration.whizard_options); the
# integration and event generation use it through steering_files_task and integration_task

class TestSteeringFilesE550bbbb(WhizardSteeringFileConstructor):
    """bbbb events at 550 GeV with the ILC beam spectrum: for each polarization, 3 runs with 1000 events each, which
    share one integration. COM_ENERGY is only used for the names; whizard.base550.sin sets sqrts itself."""

    def whizard_template_dir(self) -> str:
        return os.path.expandvars(EXAMPLE_WHIZARD_TEMPLATE_DIR)

    def whizard_option_branches(self) -> dict[int, dict]:
        option:WhizardOption = {
            'process_name': 'bbbb_sl0',
            'process_definition': '',
            'sindarin_file': 'whizard.base550.sin',
            'iters_per_polarization': { pol: 3 for pol in ('eL.pL', 'eL.pR', 'eR.pL', 'eR.pR') },
            'nevents': 1000
        }

        return dict(enumerate(whizard_runs(550., [option], self.whizard_version())))

class TestIntegrationE550bbbb(WhizardIntegration):
    """Integrations of the runs of TestSteeringFilesE550bbbb"""

    steering_files_task = TestSteeringFilesE550bbbb

class TestGeneratorE550bbbb(WhizardEventGeneration):
    """Event generation of the runs of TestSteeringFilesE550bbbb, using the integrations of TestIntegrationE550bbbb
    (and thus their steering files, see WhizardEventGeneration.steering_files_task)"""

    integration_task = TestIntegrationE550bbbb

class TestSGVE550bbbb(FastSimSGV):
    """Fast simulation (SGV) of each file of TestGeneratorE550bbbb"""

    # FastSimSGV reads these from the AnalysisConfiguration
    @property
    def steering_file_src(self)->str:
        return '$SGV_DIR/tests/sgv.steer'

    def pre_run_command(self, **kwargs):
        # FastSimSGV injects the task_kwargs of the configuration here; there is none
        pass

    def workflow_requires(self):
        requirements = super(AbstractSGVExternalReadJob, self).workflow_requires()
        requirements['whizard_event_generation'] = TestGeneratorE550bbbb.req(self)

        return requirements

    def sgv_inputs(self):
        inputs = self.input()
        assert('whizard_event_generation' in inputs)

        whiz_outputs = inputs['whizard_event_generation']['collection']
        input_files:list[str] = []
        for i in range(len(whiz_outputs)):
            input_files.append(whiz_outputs[i][0].path)

        input_options = [{
            'global_steering.MAXEV': 999999,
            'global_generation_steering.CMS_ENE': 550,
            'external_read_generation_steering.GENERATOR_INPUT_TYPE': 'LCIO',
            'external_read_generation_steering.INPUT_FILENAMES': 'input.slcio',
            'analysis_steering.CALO_TREATMENT': 'PERF'
        }] * len(input_files)

        return input_files, input_options

class TestIndex550bbbb(AbstractIndex):
    """Index of the samples and processes (with cross-sections) of the output of TestSGVE550bbbb"""
    def requires(self):
        reqs = {}
        reqs['sgv_task'] = TestSGVE550bbbb.req(self)

        return reqs

    def input_files(self)->list[str]:
        inputs = self.input()
        assert('sgv_task' in inputs and 'collection' in inputs['sgv_task'])

        collection = inputs['sgv_task']['collection']

        return [ collection[i].path for i in range(len(collection)) ]
