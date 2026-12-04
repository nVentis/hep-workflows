import os.path as osp
import law
from abc import abstractmethod
from collections.abc import Callable
from typing import cast

from .utils.types import SGVOptions
from law.util import flatten
from .framework import configurations, BaseWorkflowTask, HTCondorWorkflow
from .utils import ShellTask, SGVSteeringModifier
import law, uuid

class AbstractSGVExternalReadJob(ShellTask, BaseWorkflowTask, HTCondorWorkflow, law.LocalWorkflow):
    """Abstract class for fast simulation jobs using SGV, reading in
    LCIO/STDHEP and out-putting LCIO files
    
    We assume a working installation of SGV using the -EXTREAD option
    with LCIO/STDHEP support. This can be achieved by following the
    steps in https://gitlab.desy.de/mikael.berggren/sgv specifically
    in the samples directory.
    
    We assume sourcing sgv_env and calling the executable usesgvlcio
    works provided the input_file exists. This can be accomplished by
    using the default options when installing sgv.
    We thus copy the directory including the executable to the working
    node, symlink the input file to a location given by input_file and
    expect the output at output_file (again within the current working
    directory).

    The SGV executable is given by executable() and defaults to
    '$SGV_DIR/tests/usesgvlcio.exe'.
    
    Assign the location to SGV_DIR in the .env file
    
    The parameters for running SGV can be set here or overwritten in a
    child class by a custom implementation of get_steering_file. Per
    default, custom SGV steering options can be supplied using
    AnalysisConfiguration.sgv_inputs.

    A base steering file must be supplied via steering_file_src. Any
    custom steering options are merged into the job's steering file on
    the fly (see SGVSteeringModifier). The location of the base file
    is defined in steering_file_src and can be customized using
    AnalysisConfiguration.sgv_steering_file_src.
    """
    
    @property
    def executable(self)->str:
        return '$SGV_DIR/tests/usesgvlcio.exe'
    
    @property
    def steering_file_src(self)->str:
        return configurations.get(str(self.tag)).sgv_steering_file_src or '$SGV_DIR/tests/sgv.steer'
    
    # these must fit the compilation of usesgvlcio and the steering file and should not needed to be changed
    steering_file_fortran_unit = 'fort.17'
    geometry_description_fortran_unit = 'fort.51'
    
    sgv_env = '$SGV_DIR/sgvenv.sh'
    sgv_input = 'input.slcio' # this must fit the steering file, also the GENERATOR_INPUT_TYPE
    sgv_output = 'sgvout.slcio' # this must fit the steering file
    
    # False to allow for checks
    tmp_steering_name = 'sgv-final.steer'
    tmp_dir: str|None = None

    geometry_file:str|None = None
    
    def get_steering_file(self)->str:
        """Default implementation for creating a SGV steering
        file. Reads in steering_file_src, merges any options in
        input_options and returns the content for the steering
        file.

        Args:
            branch (int): _description_
            input_file (str): _description_

        Returns:
            str: merged steering file content
        """
        
        input_file, input_options = cast(tuple[str, SGVOptions], self.branch_data)
        
        # change the name of the expected input file to SGV if it was supplied
        # in input_options
        if isinstance(input_options, dict) and 'external_read_generation_steering.INPUT_FILENAMES' in input_options:
            self.sgv_input = input_options['external_read_generation_steering.INPUT_FILENAMES']
        
        modifier = SGVSteeringModifier(osp.expandvars(self.steering_file_src))
        
        return modifier.merge_properties(input_options if isinstance(input_options, dict) else {})
    
    def get_temp_dir(self):
        if not self.tmp_dir:
            output_path = cast(str, self.output().path)
            self.tmp_dir = f'{osp.dirname(output_path)}/TMP-{osp.splitext(osp.basename(output_path))[0]}-{str(uuid.uuid4())}'
            
        return self.tmp_dir
    
    def build_command(self, **kwargs):    
        input_file, input_options = cast(tuple[str, SGVOptions], self.branch_data)
        target_path = str(self.output().path)
        
        steering_file_content = self.get_steering_file()
        with open(f'{kwargs["cwd"]}/{self.tmp_steering_name}', 'w') as sf:
            sf.write(steering_file_content)
        
        # create steering file: parse source file and merge input_options into it
        
        cmd  = f'source "{self.sgv_env}"'
        cmd += f' && echo "SRC={input_file} DST={target_path}"'
        cmd += f' && cp -R "{osp.dirname(self.executable)}/." .'
        cmd += f' && ( [[ -f {self.steering_file_fortran_unit} ]] && rm {self.steering_file_fortran_unit} && echo "Existing steering fortran unit removed" || echo "No existing steering fortran unit removed" )'
        cmd += f' && ln -s "{self.tmp_steering_name}" "{self.steering_file_fortran_unit}"'

        if self.geometry_file is not None:
            cmd += f' && rm -f "{self.geometry_description_fortran_unit}" && ln -s "{self.geometry_file}" "{self.geometry_description_fortran_unit}" && echo "Using geometry file {self.geometry_description_fortran_unit}"'

        cmd += f' && rm -f "{self.sgv_input}" && ln -s "{input_file}" {self.sgv_input}'
        cmd += f' && echo "Starting SGV at $(date)"'
        cmd += f' && ( ./{osp.basename(self.executable)}'
        cmd += f' && echo "Finished SGV at $(date)"'
        cmd += f' && echo "Moving from worker node to destination"'
        cmd += f' && mv "{self.sgv_output}" "{target_path}"'
        cmd += f' )'
        
        return cmd
    
    def run(self, **kwargs):
        ShellTask.run(self, cwd=self.get_temp_dir(), **kwargs)

class FastSimSGV(AbstractSGVExternalReadJob):
    """Workflow task for running SGV fast simulation on already existing
    generator level samples in LCIO format.

    The SGV executable and other parameters can be overwritten in a
    config by task_kwargs['FastSimSGV']['sgv_executable'].
    """

    branch_data: tuple[str, SGVOptions]

    def sgv_inputs(self)->tuple[list[str], list[SGVOptions]]:
        """_summary_

        Returns:
            tuple[list[str], list[SGVOptions]]: _description_
        """

        config = configurations.get(str(self.tag))
        assert(isinstance(config.sgv_inputs, Callable))
        input_files, input_options = config.sgv_inputs(self)
        assert(len(input_files) == len(input_options))

        return input_files, input_options

    def workflow_requires(self):
        reqs = super().workflow_requires()
        configurations.get(str(self.tag)).task_requires(self, reqs) # call to inject dynamic workflow requirements
        
        return reqs
    
    @law.dynamic_workflow_condition
    def workflow_condition(self):
        # the branch map depends on the generator-level input (see sgv_inputs); it can be built only
        # once the workflow requirements exist
        return all(cast(law.FileSystemTarget, elem).exists() for elem in flatten(self.input()))

    def requires(self):
        # branch-level mirror of workflow_requires(); see DDSimBaseJob.requires()
        return self.workflow_requires()

    @workflow_condition.create_branch_map
    def create_branch_map(self):
        input_files, input_options = self.sgv_inputs()
        assert(len(input_files) == len(input_options))
        
        return { k: [file, options] for (k, file, options) in zip(
            list(range(len(input_files))),
            input_files,
            input_options
        )}
    
    @workflow_condition.output
    def output(self):
        # output filename = input filename but extension changed to 'slcio'; necessary for stdhep input
        return self.local_target(f'{osp.splitext(osp.basename(self.branch_data[0]))[0]}.slcio')

    # inject parameters from configuration
    def pre_run_command(self, **kwargs):
        config = configurations.get(str(self.tag))
        
        if 'FastSimSGV' in config.task_kwargs:
            for prop, value in (
                    config.task_kwargs['FastSimSGV'](self) if isinstance(config.task_kwargs['FastSimSGV'], Callable) else \
                    config.task_kwargs['FastSimSGV']).items():
                setattr(self, prop, value)