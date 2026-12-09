# coding: utf-8

from enum import Enum
from collections.abc import Callable
from typing import Optional, Union, TYPE_CHECKING, Any, Literal
import os
import warnings
from unittest import mock

from .utils.types import SGVOptions, WhizardOption
from .utils.beams import BeamSpectrum
from .utils.tasks import BaseTask
# independent of the batch system; exported here for `from .framework import BaseWorkflowTask`
from .utils.tasks.BaseWorkflowTask import BaseWorkflowTask
from law import Task
import luigi
import law, law.util, law.contrib, law.contrib.htcondor, law.job.base, law.contrib.htcondor.workflow

class EVENT_SIM_ENUM(str, Enum):
    """Values determining which workflow to use for event simulation
    and low level reconstruction.

    fast_sgv: uses SGV for fast detector simluation and low-level reconstruction (until
              and including ParticleFlow-like reconstruction).
              after FastSimSGV, the pipeline continues with high-level reconstruction
              
              example: WhizardEventGeneration
                        -> [FastSimSGV]
                        -> RawIndex
                        -> RecoRuntime -> ...
    
    full_ddsim: uses ddsim for full detector simulation and k4run with separate steps for
                low level reconstruction
                
                example: WhizardEventGeneration
                            -> [DDSimRuntime
                            -> CreateDDSimChunks
                            -> DDSimFinal
                            -> LowLevelRecoIndex
                            -> LowLevelRecoRuntime
                            -> CreateLowLevelRecoChunks
                            -> LowLevelRecoFinal]
                            -> RawIndex
                            -> RecoRuntime -> ...

    None (AnalysisConfiguration.simulation = None): no simulation, e.g. for configurations that
          only generate events (up to and including GeneratorIndex); sgv_inputs is then not used

    Args:
        str (_type_): _description_
        Enum (_type_): _description_
    """

    FAST_SGV = 'fast_sgv'
    FULL_DDSIM = 'full_ddsim'

ValidSimValue = Literal['fast_sgv', 'full_ddsim']

class RECO_ANA_RUNMODES(str, Enum):
    """Run modes of LowLevelReco, HighLevelReco and Analysis tasks

    LowLevelReco only supports k4run.
    HighLevelReco and Analysis tasks support both.
    
    Args:
        str (_type_): _description_
        Enum (_type_): _description_
    """

    MARLIN = 'marlin'
    K4RUN = 'k4run'

ValidAnalysisValue = Literal['marlin', 'k4run']

if TYPE_CHECKING:
    from .tasks_sim import FastSimSGV
    from .tasks_index import AbstractIndex, RawIndex, AnalysisIndex

def event_generation_output_files(
        index_task:'AbstractIndex',
        event_generation:str='whizard_event_generation'
    )->list[str]:
    """Generator-level LCIO files produced by WhizardEventGeneration, which an index task
    has as a requirement under the key `event_generation` (see AnalysisConfiguration.task_dependencies)
    """
    collection = index_task.input()[event_generation]['collection']

    return [collection[i][0].path for i in range(len(collection))]

def all_subclasses(cls):
    subclasses = set(cls.__subclasses__())

    for sub in cls.__subclasses__():
        subclasses.update(all_subclasses(sub))

    return subclasses

class TaskRegistry:
    """Helper to resolve task classes from their name
    Can only find tasks inheriting from one of rootClasses
    """
    def __init__(self, rootClasses:list[Task]=[BaseTask]):
        self.rootClasses = rootClasses

    def resolveClasses(self):
        res = {}

        for cls in self.rootClasses:
            classes = all_subclasses(cls)
            res.update({c.__name__: c for c in classes})
            
        return res

    def addRootClass(self, cls:Task):
        self.rootClasses.append(cls)

    def findClass(self, cls_name:str):
        registry = self.resolveClasses()

        if cls_name in registry:
            return registry[cls_name]
        else:
            raise ValueError(f'Class {cls_name} not found in registry. Available classes: {", ".join(registry.keys())}')
        
task_registry = TaskRegistry()

# the htcondor workflow implementation is part of a law contrib package
# so we need to explicitly load it
law.contrib.load('htcondor')

class BranchMapOutputProxyMixin(law.workflow.base.BaseWorkflowProxy):
    """Builds the workflow output collection without instantiating the branch tasks.

    law's default collects the outputs of all branch tasks, i.e. creates one task instance per
    branch (several ms each for luigi parameter handling, plus re-evaluating requires() and a
    dynamic workflow condition per branch); for O(10k) branches this dominates complete() and
    the job submission. Tasks may define ``workflow_branch_outputs()`` returning
    {branch: outputs} computed directly from the branch map (or NotImplemented to fall back to
    the default). If all outputs share one directory, a SiblingFileCollection is used, so the
    existence check is a single listdir instead of one stat per target.

    Placed in the MRO between law's remote proxy and BaseWorkflowProxy, so the remote proxy's
    output() (job data file etc.) stays untouched and only the "collection" part is replaced.
    """
    def output(self):
        get_outputs = getattr(self.task, 'workflow_branch_outputs', None)
        targets = get_outputs() if get_outputs is not None else NotImplemented

        if targets is NotImplemented or not targets:
            return super().output()

        threshold = self.threshold(len(targets))
        cls = self.task.output_collection_cls

        # law.util.flatten concatenates with sum(lists, []), i.e. is quadratic in the number of
        # branches (~10s for 16k branches) when TargetCollection.__init__ flattens all targets
        with mock.patch.object(law.target.collection, 'flatten', _flatten_linear):
            if cls is None:
                try:
                    collection = law.SiblingFileCollection(targets, threshold=threshold)
                except Exception:
                    # targets not located in one directory
                    collection = law.TargetCollection(targets, threshold=threshold)
            else:
                collection = cls(targets, threshold=threshold)

        return law.util.DotDict([('collection', collection)])


def _flatten_linear(*structs, **kwargs):
    """law.util.flatten (same semantics and result) in linear instead of quadratic time"""
    if len(structs) == 0:
        return []

    struct = structs if len(structs) > 1 else structs[0]
    flat = []

    def visit(obj):
        if isinstance(obj, dict):
            if kwargs.get('flatten_dict', True):
                for v in obj.values():
                    visit(v)
                return
        elif isinstance(obj, list):
            if kwargs.get('flatten_list', True):
                for v in obj:
                    visit(v)
                return
        elif isinstance(obj, tuple):
            if kwargs.get('flatten_tuple', True):
                for v in obj:
                    visit(v)
                return
        elif isinstance(obj, set):
            if kwargs.get('flatten_set', True):
                for v in obj:
                    visit(v)
                return
        elif law.util.is_lazy_iterable(obj):
            for v in obj:
                visit(v)
            return

        flat.append(obj)

    visit(struct)

    return flat


class HTCondorWorkflowProxy(law.contrib.htcondor.workflow.HTCondorWorkflowProxy, BranchMapOutputProxyMixin):
    pass


class HTCondorWorkflow(law.contrib.htcondor.HTCondorWorkflow):
    """HTCondor as batch system of a workflow: writes the requests of BaseWorkflowTask (memory, cpus,
    runtime; see BaseWorkflowTask.resource and job_runtime_seconds) to the job file. Inherit it next to
    BaseWorkflowTask, e.g. class MyTask(BaseWorkflowTask, HTCondorWorkflow, law.LocalWorkflow)."""

    workflow_proxy_cls = HTCondorWorkflowProxy

    transfer_logs = luigi.BoolParameter(
        default=True,
        significant=False,
        description="transfer job logs to the output directory; default: True",
    )

    def __init__(self, *args, **kwargs):
        super(HTCondorWorkflow, self).__init__(*args, **kwargs)
        self.cwd = self.htcondor_output_directory().path

    def htcondor_output_directory(self):
        # the directory where submission meta data should be stored
        return law.LocalDirectoryTarget(self.local_path())

    def htcondor_bootstrap_file(self):
        # each job can define a bootstrap file that is executed prior to the actual job
        # configure it to be shared across jobs and rendered as part of the job itself
        bootstrap_file = law.util.rel_path(__file__, 'bootstrap.sh')
        return law.JobInputFile(bootstrap_file, share=True, render_job=True)

    def htcondor_job_config(self, config:law.job.base.BaseJobFileFactory.Config, branch_keys:list, branch_values:list):
        # render_variables are rendered into all files sent with a job
        if 'REPO_ROOT' in os.environ:
            config.render_variables['REPO_ROOT'] = os.getenv('REPO_ROOT')
        
        config.render_variables['DOT_ENVIRONMENT_FILE'] = os.getenv('DOT_ENVIRONMENT_FILE', '')
        config.render_variables['SH_ENVIRONMENT_FILE'] = os.getenv('SH_ENVIRONMENT_FILE', '')
        config.render_variables['K4H_RELEASE'] = os.getenv('K4H_RELEASE', '')
        
        config.render_variables['ANALYSIS_PATH'] = os.getenv('ANALYSIS_PATH', '')
        config.render_variables['DATA_PATH'] = os.getenv('DATA_PATH')

        # copy the entire environment
        #config.custom_content.append(('getenv', 'true'))
        #config.custom_content.append(('request_cpus', '1'))
        
        name:Optional[str] = None
        for key, value in config.custom_content:
            if key == 'initialdir':
                name = os.path.basename(os.path.dirname(value))
        
        # the requests of BaseWorkflowTask; a task without it gets 3000 MB and the defaults of the batch system
        # (at DESY NAF: 1.5 GB RAM, 1 cpu and 3 h of runtime)
        if isinstance(self, BaseWorkflowTask):
            memory_mb, cpus, runtime_seconds = (self.resource('request_memory_mb'), self.resource('request_cpus'),
                                                self.job_runtime_seconds(branch_keys))
        else:
            memory_mb, cpus, runtime_seconds = 3000, None, None

        config.custom_content.append(('request_memory', f'{int(memory_mb)} Mb'))
        if cpus is not None:
            config.custom_content.append(('request_cpus', int(cpus)))

        # None on the first attempt unless a runtime is configured (see BaseWorkflowTask.job_runtime_seconds): the
        # bulk of the jobs keep the default reservation
        if runtime_seconds is not None:
            runtime_seconds = int(runtime_seconds)
            self.publish_message(f'Submitting jobs with non-default runtime of {runtime_seconds} seconds')
            config.custom_content.append(('+RequestRuntime', runtime_seconds))

        config.custom_content.append(('requirements', 'Machine =!= LastRemoteHost'))
        config.custom_content.append(('max_idle', 4000))

        return config




# default task dependencies injected into compatible tasks

class AnalysisConfiguration:
    """Base class for defining law task tags that contain steering information over multiple tasks and to inject task dependencies.

    Raises:
        Exception: _description_

    Returns:
        _type_: _description_
    """
    
    tag:str

    # COM energy
    sqrt_s:float

    # which simulation to use; only accepts items within EVENT_SIM_ENUM
    # defaults to SGV fast simulation. None: no simulation, for configurations that only generate
    # events (up to and including GeneratorIndex); sgv_inputs must then not be given
    simulation:Optional[ValidSimValue] = 'fast_sgv'

    # which framework to use for the individual stages after the simulation; only accept items
    # within RECO_ANA_RUNMODES:
    # - low_level_reco (tracking, calorimeter digitisation, PandoraPFA): K4RUN or None (skipped).
    #   Forced to None for the fast simulation (SGV), which already produces reconstructed particles.
    #   MARLIN is not implemented
    # - high_level_reco (e.g. jet clustering, isolated lepton ID): MARLIN or K4RUN (RecoRuntime/RecoFinal)
    # - analysis: MARLIN or K4RUN (AnalysisRuntime/AnalysisFinal)
    # Marlin cannot read edm4hep, so once a stage runs k4run, all following stages must, too.
    low_level_reco:Optional[ValidAnalysisValue] = RECO_ANA_RUNMODES.K4RUN
    high_level_reco:ValidAnalysisValue = 'marlin'
    analysis:ValidAnalysisValue = 'marlin'
    
    # possible entries: the names of task classes (applies to all classes inheriting from them), e.g. RecoAnaBaseJob, RecoAbstract, DDSimBaseJob
    # e.g. 'RecoAnaBaseJob': { 'analysis_runtime_n_files_to_process': 0, 'steering_file': 'some path.xml' }
    task_kwargs:dict[str, dict] = {}
    
    # whizard_options: should return a list of whizard option entries,
    # where one entry is for each process to generate
    whizard_options:Optional[list[WhizardOption]] = None

    # directory of the sindarin templates of all whizard_options (their sindarin_file) and of the files they read, e.g.
    # beam spectra; all files but the .sin files are copied to each Whizard run. Environment variables are expanded.
    # Required with whizard_options: the Whizard tasks fail if it is None. The templates in hep_workflows/resources/whizard_template
    # are examples only
    whizard_template_dir:str|None = None

    # circe2 beam spectrum and luminosities of the collider setup, per colliding pair (ee, eg, ge, gg), for the beam
    # configurations with photons (e.g. eL.pB, eW.pW in iters_per_polarization; see hep_workflows.utils.beams).
    # The files are relative to the event generator template dir (e.g. whizard_template_dir for Whizard).
    # Only needed by templates using $CIRCE2_FILE and for real photons (B)
    beam_spectrum:BeamSpectrum|None = None
    
    task_dependencies:dict[str, list[Callable[['AnalysisConfiguration', 'Task'], dict[str, 'Task']]]] = {
        'FastSimSGV': [
            lambda config, this_task: { } if config.whizard_options is None else
                { 'whizard_event_generation': task_registry.findClass('WhizardEventGeneration').req(this_task) },
            # index of the generator-level input of the fast simulation, if it is known (see generator_files)
            lambda config, this_task: { 'generator_index': task_registry.findClass('GeneratorIndex').req(this_task) }
                if config.generator_files is not None else { }
        ],
        'AnalysisIndex': [
            lambda config, this_task: { 'reco_final': task_registry.findClass('RecoFinal').req(this_task) },
            # edm4hep files carry no physics information; it is taken from the index of the input of the high-level reconstruction
            lambda config, this_task: { 'upstream_index': task_registry.findClass('RawIndex').req(this_task) }
                if config.uses_k4run('high_level_reco') else { }
        ],
        'GeneratorIndex': [
            # GeneratorIndex indexes the generator-level LCIO files, i.e. WhizardEventGeneration's raw
            # output if whizard_options are given. These are the input to the simulation, i.e. to FastSimSGV
            # and DDSimFinal (see tasks_sim_full.py)
            lambda config, this_task: { 'whizard_event_generation': task_registry.findClass('WhizardEventGeneration').req(this_task) }
                if config.whizard_options is not None else { }
        ],
        'RawIndex': [
            lambda config, this_task: { 'fast_sim': task_registry.findClass('FastSimSGV').req(this_task) } if config.sgv_inputs is not None else { },
            # with k4run based low-level reconstruction, RawIndex describes its output which serves as the
            # input to the high-level reconstruction. edm4hep files carry no physics information; it is
            # taken from the GeneratorIndex
            lambda config, this_task: {
                'low_level_reco_final': task_registry.findClass('LowLevelRecoFinal').req(this_task),
                'upstream_index': task_registry.findClass('GeneratorIndex').req(this_task)
            } if config.uses_k4run('low_level_reco') else { }
        ]
    }

    def add_task_dependency(self, task_name:str, dependency_func:Callable[['AnalysisConfiguration', 'Task', 'Task'], dict[str, 'Task']]):
        if not task_name in self.task_dependencies:
            self.task_dependencies[task_name] = []

        self.task_dependencies[task_name].append(dependency_func)

    def task_requires(self, task:Task, requirements:dict[str, Task]):
        task_name = task.__class__.__name__

        if task_name in self.task_dependencies:
            for dependency_func in self.task_dependencies[task_name]:
                dependencies = dependency_func(self, task)

                for key, value in dependencies.items():
                    requirements[key] = value
        
        return requirements

    def sgv_requires(self, sgv_task: 'FastSimSGV', requirements:dict[str, Task]):
        if self.whizard_options is not None:
            # when using Whizard, we require fast sim
            if not isinstance(self.sgv_inputs, Callable):
                raise Exception('sgv_inputs must be defined when generating whizard events')
            
            from .tasks_generator import WhizardEventGeneration            
            requirements['whizard_event_generation'] = WhizardEventGeneration.req(sgv_task)
    
    # these optional properties can overwrite steering options, the executable
    # and base steering file to use for FastSimSGVExternalReadJob tasks 
    sgv_inputs:Optional[Callable[['FastSimSGV'], tuple[list[str], list[SGVOptions]]]] = None
    sgv_steering_file_src:str|None = None
    
    def analysis_index_requires(self, analysis_index_task: 'AnalysisIndex'):
        """Must return a dictionary with a key 'reco_final'
        pointing to task.req(analysis_index_task) of a task
        producing samples with high-level reconstruction (HLR)
        done. Defaults to RecoFinal for FastSimSGV, but may be
        overwritten for other tasks
        
        """
        from .tasks_reco_ana import RecoFinal
        return { 'reco_final': RecoFinal.req(analysis_index_task) }      
    
    """For fast-sim workflows: All SLCIO files that should be included in the analysis
    (i.e. after low-level-reconstruction and ParticleFlow, before high-level-reco). 
    For full-sim workflows: See high_level_reco_input_files() instead."""
    slcio_files:Optional[Union[list[str], Callable[['FastSimSGV'], list[str]]]] = None

    @property
    def generator_files(self)->Optional[Union[list[str], Callable[['AbstractIndex'], list[str]]]]:
        """All generator-level LCIO files that are input to simulation (SGV or ddsim),
        indexed by GeneratorIndex. Either a list of paths or a function receiving the
        GeneratorIndex task and returning such a list. May be overwritten by inheriting
        classes.

        Defaults to
        - the output of WhizardEventGeneration, if whizard_options are given (GeneratorIndex then
            requires WhizardEventGeneration, see task_dependencies)
        - else None; GeneratorIndex is then not required by FastSimSGV, and must be
            provided for full-sim workflows
        """
        if self.whizard_options is not None:
            return event_generation_output_files

        return None

    def uses_k4run(self, stage:str)->bool:
        """Whether stage ('low_level_reco', 'high_level_reco' or 'analysis') runs k4run"""
        return getattr(self, stage) == RECO_ANA_RUNMODES.K4RUN

    @property
    def high_level_reco_input_files(self)->Optional[Union[list[str], Callable[['RawIndex'], list[str]]]]:
        """All files that are the input to the high-level reconstruction, i.e. the files
        indexed by RawIndex. Either a list of paths or a function receiving the RawIndex
        task and returning such a list. May be overwritten by inheriting classes.

        Defaults to
        - for low_level_reco = 'k4run': the edm4hep output of LowLevelRecoFinal; RawIndex then
            requires LowLevelRecoFinal (see task_dependencies)
        - else (legacy): slcio_files
        """

        if self.uses_k4run('low_level_reco'):
            
            def low_level_reco_output_files(raw_index_task: 'RawIndex')->list[str]:
                # edm4hep files produced by LowLevelRecoFinal which RawIndex requires;
                # targets[branch][0] is the directory and [1] the file
                
                targets = raw_index_task.input()['low_level_reco_final']['collection'].targets

                return [str(targets[branch][1].path) for branch in sorted(targets)]

            return low_level_reco_output_files

        return self.slcio_files
    
    statistics:float = 1. 
    """Fration of available events that will be used for all channels
    Will only be used if not 1.
    DEPRECATED: Not used anymore. Instead, use the --fraction parameter to
        AbstractCreateChunks tasks
    """
    
    custom_statistics:Optional[list] = None
    """If custom_statistics is a list of entries, it will be assumed as custom_statistics
    input for the get_chunk_splits function. Each entry should have the following
    shape:
        first: a number/ratio.
        second: the physics processes
        third, optional: reference; either 'expected' or 'total'. defaults to total.
        
    Example: [100, ["e1e1hh", "e2e2hh", "e3e3hh", "e1e1qqh", "e2e2qqh", "e3e3qqh",
    "n1n1hh", "n23n23hh", "n1n1qqh", "n23n23qqh",
    "qqhh", "qqqqh"], "expected"]
    """
    
    # constants and globals passed to Marlin/k4run, see AbstractRecoAna
    globals:dict[str,Union[int,float,str]] = {}
    constants:dict[str,Union[int,float,str]]|Callable[[int, Any], dict[str,Union[int,float,str]]] = {}

    def __init__(self):
        """Defines parameters and functions to inject into law tasks
        at runtime.

        Returns:
            _type_: _description_
        """
        
        # deprecated names
        for old_name, new_name in (('marlin_constants', 'constants'), ('marlin_globals', 'globals')):
            if hasattr(self, old_name):
                warnings.warn(f'{old_name} is deprecated; use {new_name}', DeprecationWarning)
                setattr(self, new_name, getattr(self, old_name))
        
        self.validate_stages()

        # if no slcio files are supplied, add the outputs from SGV
        # if any other case, slcio_files must be implemented manually
        if self.sgv_inputs is not None and self.slcio_files is None:
            def slcio_files(raw_index_task: 'RawIndex'):
                input_targets = raw_index_task.input()['fast_sim']['collection'].targets.values()

                return [f.path for f in input_targets]

            self.slcio_files = slcio_files

    def validate_stages(self):
        """Normalizes simulation, low_level_reco, high_level_reco and analysis to enum members and checks that they are compatible"""
        self.simulation = None if self.simulation is None else EVENT_SIM_ENUM(self.simulation)

        if self.simulation is None and self.sgv_inputs is not None:
            raise ValueError(f'sgv_inputs is given, but simulation is None in configuration <{self.tag}>; '
                             f"set simulation = 'fast_sgv' or remove sgv_inputs")

        if self.simulation != EVENT_SIM_ENUM.FULL_DDSIM:
            # SGV directly produces reconstructed particles; without simulation, there is nothing to reconstruct
            if self.low_level_reco not in (None, RECO_ANA_RUNMODES.K4RUN):
                warnings.warn(f'low_level_reco is ignored (set to None) for simulation = '
                              f'{None if self.simulation is None else self.simulation.value} in configuration <{self.tag}>')

            self.low_level_reco = None
        
        for stage in ('low_level_reco', 'high_level_reco', 'analysis'):
            value = getattr(self, stage)

            if value is None and stage != 'low_level_reco':
                raise ValueError(f'{stage} must not be None in configuration <{self.tag}>')
            
            setattr(self, stage, None if value is None else RECO_ANA_RUNMODES(value))
        
        if self.low_level_reco == RECO_ANA_RUNMODES.MARLIN:
            raise NotImplementedError(f"low_level_reco = 'marlin' is not implemented (configuration <{self.tag}>)")

        k4run_stage = None
        for stage in ('low_level_reco', 'high_level_reco', 'analysis'):
            if self.uses_k4run(stage):
                k4run_stage = stage
            elif k4run_stage is not None and getattr(self, stage) is not None:
                raise ValueError(f"{stage} = 'marlin' cannot follow {k4run_stage} = 'k4run' (Marlin cannot read edm4hep) in configuration <{self.tag}>")

    def setup(self):
        """method to setup a configuration before first use, e.g. to provision necessary files;
        setup() method will be called when an AnalysisConfiguration is first read by an
        AnalysisConfigurationRegistry
        """
        
        pass

    is_setup = False

    # Provide a key-value storage. This is used to define defaults
    storage:dict[str, Any] = {}

    def setProperty(self, property:str, value:Any):
        self.storage[property] = value

    def getPropery(self, property:str):
        return self.storage[property]
    
    def hasProperty(self, property:str):
        return property in self.storage

    def removeProperty(self, property:str):
        del self.storage[property]

class Registry():
    definitions:dict = {}
    
    def __init__(self, cls:Callable):
        self._cls = cls
    
    def add(self, item):
        if item.tag == '':
            raise ValueError(f'Tag must be defined for item')
        
        if item.tag in self.definitions:
            raise ValueError(f'Item with tag <{item.tag}> already exists')
        
        self.definitions[item.tag] = item

    def has(self, tag:str)->bool:
        return tag in self.definitions

    def get(self, tag:str):
        if not tag in self.definitions:
            raise ValueError(f'Tag <{tag}> not a known item. Make sure to register it via registry.add() beforehand')
        
        return self.definitions[tag]
    
class AnalysisConfigurationRegistry(Registry):
    def __init__(self):
        super().__init__(AnalysisConfiguration)
        
    def add(self, config:AnalysisConfiguration):
        super().add(config)
    
    def get(self, tag:str)->AnalysisConfiguration:
        configuration:AnalysisConfiguration = super().get(tag)

        if not configuration.is_setup:
            configuration.setup()
            configuration.is_setup = True

        return configuration    

# Create the registry and load the configurations
configurations = AnalysisConfigurationRegistry()

def task_setting(task:Task, name:str):
    """Attribute name of task, overridden by the entries of the task_kwargs of the task's AnalysisConfiguration for
    its classes, from the most general to the most specific one (e.g. BaseWorkflowTask, WhizardBaseTask,
    WhizardEventGeneration). An entry is either a dict or a callable taking the task and returning one.

    The AnalysisConfiguration is optional: for a task without a tag, or whose tag has no registered configuration,
    this is the attribute itself.

    A callable is also called with workflow tasks, e.g. for the resources when the batch jobs are submitted (see
    HTCondorWorkflow.htcondor_job_config), where it may use the parameters of the workflow, like --branches. It must
    not read branch_data or branch of a workflow (check task.is_workflow())."""
    value = getattr(task, name)
    tag = getattr(task, 'tag', None)
    if tag is None or not configurations.has(str(tag)):
        return value

    task_kwargs = configurations.get(str(tag)).task_kwargs
    for cls in reversed(type(task).__mro__):
        kwargs = task_kwargs.get(cls.__name__, {})
        if callable(kwargs):
            kwargs = kwargs(task)

        value = kwargs.get(name, value)

    return value

default = AnalysisConfiguration()