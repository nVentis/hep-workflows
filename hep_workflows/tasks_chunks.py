from typing import cast
import os.path as osp

from .utils.tasks import BaseTask
import luigi, law
import numpy as np

class AbstractCreateChunks(BaseTask):
    """Splits the samples of an index into chunks, the branches of a Final task, whose runtime fits jobtime (seconds,
    a luigi.IntParameter of the subclass), using the time per event measured by a Runtime task. requires() returns the
    index task, the Runtime task and optionally the chunks task of the previous stage, whose chunks are then grouped
    back by sample (MANY_TO_MANY instead of ONE_TO_MANY)."""
    fraction:float = cast(float, luigi.FloatParameter(description='Ratio of available events (as estimated from AbstractIndex task)', default=1.))
    
    overview:bool = cast(bool, luigi.BoolParameter(description='Whether or not to force showing the overview when the task is already done.', default=False))
    
    max_events_per_chunk:int = cast(int, luigi.IntParameter(description='If > 0, caps the number of events per chunk (only when splitting samples, '
                                                         'i.e. ONE_TO_MANY), in addition to jobtime. Used e.g. by the integration tests '
                                                         'to get several chunks per sample.', default=0))
    
    # time to start up Marlin/k4run; is substracted in the RuntimeAnalysis
    T_STARTUP:int = 10
    
    # every stage has its own default jobtime (and chunk cap); don't let them leak from a downstream CreateChunks
    # task into the CreateChunks tasks it requires (which law's req() would do for parameters of the same name)
    exclude_params_req_get = {'jobtime', 'max_events_per_chunk'}
    
    def requires(self):
        raise NotImplementedError("""requires must be implemented by an inheriting class and return at least two items with a third optional:
first a task implementing AbstractIndex
second a task implementing AbstractRecoAna
[third, optional: a task implementing AbstractCreateChunks; this will be assumed to be the basis for a RecoAna task giving rise to the samples in AbstractIndex]""")
    
    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    def output(self):
        return [
            self.local_target('chunks.npy'),
            self.local_target('runtime_analysis.npy'),
            self.local_target('time_per_event.npy'),
            self.local_target('process_normalization.npy'),
            
            self.local_target('chunks.csv'),
            self.local_target('runtime_analysis.csv'),
            self.local_target('time_per_event.csv'),
            self.local_target('process_normalization.csv'),
        ]
    
    def custom_statistics(self)->None|list[tuple[float, list[str]]|tuple[float|list[str]|str]]:
        """If not None, can be used to adjust the number of used events per process using the custom_statistics argument of get_sample_chunk_splits.

        If a list of two-element tuples, the first element will be the ratio of events to use, and the second a list of processes (e.g. e2e2hh).
        If three-element tuples are supplied, the third element may either be 'total' or 'expected'.  

        Returns:
            None|list[tuple[float, list[str]]|tuple[float|list[str]|str]]: _description_
        """

        # e.g. config.custom_statistics
        
        return None
    
    def run(self):
        from .utils.runtime_analysis import get_runtime_analysis, get_adjusted_time_per_event
        from .utils.normalization import get_process_normalization, get_sample_chunk_splits, construct_sample_groups, CHUNK_SPLIT_MODES
        
        # inputs
        inputs = self.input()
        input_targets = {
            'index': inputs[0],
            'marlin': inputs[1]
        }
        
        PROCESS_INDEX = input_targets['index'][0].path
        SAMPLE_INDEX = input_targets['index'][1].path
        DATA_ROOT = osp.dirname(input_targets['marlin']['collection'][0][0].path)
        
        processes = np.load(PROCESS_INDEX)
        samples = np.load(SAMPLE_INDEX)
        
        # construct sample_groups
        sample_groups = None

        if len(inputs) > 2:
            src_chunks = np.load(inputs[2][0].path)
            sample_groups = construct_sample_groups(src_chunks, samples)
        
        runtime_analysis = get_runtime_analysis(DATA_ROOT)
        process_normalization = get_process_normalization(processes, samples,
                                                          RATIO_BY_TOTAL=self.fraction)
        time_per_event = get_adjusted_time_per_event(runtime_analysis, T0=self.T_STARTUP)

        chunks = get_sample_chunk_splits(samples, process_normalization=process_normalization,
                    adjusted_time_per_event=time_per_event, MAXIMUM_TIME_PER_JOB=cast(int, self.jobtime),
                    custom_statistics=self.custom_statistics(), sample_groups=sample_groups,
                    split_mode=CHUNK_SPLIT_MODES['ONE_TO_MANY'] if sample_groups is None else CHUNK_SPLIT_MODES['MANY_TO_MANY'],
                    MAXIMUM_EVENTS_PER_JOB=self.max_events_per_chunk)

        self.save_chunk_outputs(chunks, runtime_analysis, time_per_event, process_normalization)

    def save_chunk_outputs(self, chunks:np.ndarray, runtime_analysis:np.ndarray,
                           time_per_event:np.ndarray, process_normalization:np.ndarray):
        """Writes the four result arrays to this task's output() targets (as both
        .npy and, for compatibility, .csv) and shows the overview. Factored out of
        run() so that subclasses computing chunks/runtime_analysis differently
        can still reuse the same output-writing/overview logic instead of duplicating it.
        """

        BaseTask.touch_parent(self.output()[0])

        np.save(str(self.output()[0].path), chunks)
        np.save(str(self.output()[1].path), runtime_analysis)
        np.save(str(self.output()[2].path), time_per_event)
        np.save(str(self.output()[3].path), process_normalization)

        # For compatability, also save the final results as CSV
        np.savetxt(str(self.output()[4].path), chunks, delimiter=',', fmt='%s', header=','.join(chunks.dtype.names))
        np.savetxt(str(self.output()[5].path), runtime_analysis, delimiter=',', fmt='%s', header=','.join(runtime_analysis.dtype.names))
        np.savetxt(str(self.output()[6].path), time_per_event, delimiter=',', fmt='%s', header=','.join(time_per_event.dtype.names))
        np.savetxt(str(self.output()[7].path), process_normalization, delimiter=',', fmt='%s', header=','.join(process_normalization.dtype.names))

        self.printOverview()

    def printOverview(self):
        from law.util import colored
        from .utils.task_overviews import chunk_overview
        
        chunks = np.load(str(self.output()[0].path))
        time_per_event = np.load(str(self.output()[2].path))
        process_normalization = np.load(str(self.output()[3].path))
        
        self.publish_message(colored(chunk_overview(chunks, time_per_event, process_normalization, self),
                                     color='green', background='black'))
        
    def complete(self):
        complete = super().complete()
        
        if complete and self.overview:
            self.printOverview()
        
        return complete

class CreateRecoChunks(AbstractCreateChunks):
    """Chunks of RecoFinal, from RawIndex and RecoRuntime"""

    jobtime:int = cast(int, luigi.IntParameter(description='Maximum runtime of each job. Uses DESY NAF defaults for the vanilla queue.', default=7200))
    
    T_STARTUP = 16
    
    def requires(self):
        from .tasks_index import RawIndex
        from .tasks_reco_ana import RecoRuntime
        return [ RawIndex.req(self), RecoRuntime.req(self) ]

class CreateAnalysisChunks(AbstractCreateChunks):
    """Chunks of AnalysisFinal, from AnalysisIndex and AnalysisRuntime; groups the chunks of RecoFinal back by sample"""

    jobtime:int = cast(int, luigi.IntParameter(description='Maximum runtime of each job. Uses DESY NAF defaults for the vanilla queue.', default=1800))
    
    T_STARTUP = 2
    
    def requires(self):
        from .tasks_index import AnalysisIndex
        from .tasks_reco_ana import AnalysisRuntime
        return [ AnalysisIndex.req(self), AnalysisRuntime.req(self), CreateRecoChunks.req(self) ]


class CreateDDSimChunks(AbstractCreateChunks):
    """Chunks of DDSimFinal, from GeneratorIndex and DDSimRuntime"""

    # kept below BaseWorkflowTask.max_runtime's default of 3h (see utils/tasks/BaseWorkflowTask.py) - a jobtime
    # exceeding that plans chunks that can outrun the reserved htcondor runtime, which condor
    # then holds with "Job runtime longer than reserved"
    jobtime:int = cast(int, luigi.IntParameter(description='Maximum runtime of each ddsim job, in seconds.', default=7200))

    # ddsim/geometry-loading startup overhead, in seconds; subtracted from the measured
    # per-branch runtime before deriving a time-per-event estimate.
    T_STARTUP = 20

    def requires(self):
        from .tasks_index import GeneratorIndex
        from .tasks_sim_full import DDSimRuntime

        return [ GeneratorIndex.req(self), DDSimRuntime.req(self) ]

class CreateLowLevelRecoChunks(AbstractCreateChunks):
    """Chunks of LowLevelRecoFinal, from LowLevelRecoIndex and LowLevelRecoRuntime; groups the chunks of DDSimFinal
    back by sample"""

    jobtime:int = cast(int, luigi.IntParameter(description='Maximum runtime of each low-level reconstruction job, in seconds.', default=3600))

    # k4run/geometry-loading startup overhead, in seconds
    T_STARTUP = 20

    def requires(self):
        from .tasks_low_level_reco import LowLevelRecoIndex, LowLevelRecoRuntime

        # the chunks of the simulation are grouped back together by originating sample (see construct_sample_groups)
        return [ LowLevelRecoIndex.req(self), LowLevelRecoRuntime.req(self), CreateDDSimChunks.req(self) ]
