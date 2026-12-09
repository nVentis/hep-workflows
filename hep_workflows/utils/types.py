from typing import TypedDict, NotRequired

SGVOptions = dict[str, str|int|float]

class WhizardOption(TypedDict):
    """Description of options for WhizardEventGeneration and other Whizard classes. Each entry of this type
    registered in an AnalysisConfiguration is interpreted to generate events of one process using a given
    sindarin_file (see AnalysisConfiguration). The number of samples to be produced is given by
    iters_per_polarization and the number of events per sample by nevents. The sindarin file must have a
    specific structure to be supported by hep_workflows. See 
    """

    process_name: str
    """The process to generate. Must be defined either already in the sindarin file or in process_definition"""
    sindarin_file: str
    """Template in AnalysisConfiguration.whizard_template_dir"""
    iters_per_polarization: NotRequired[dict[str, int]]
    """Number of runs per beam configuration (POLARIZATION_KEY); default: one run for each of eL.pL, eL.pR, eR.pL, eR.pR.
    Besides L/R (polarized e-/e+), a side can be U (unpolarized), W (virtual photon, EPA) or B (real beamstrahlung
    photon), e.g. { 'eW.pW': 1, 'eW.pB': 1, 'eB.pW': 1, 'eB.pB': 1 } for photon-photon processes; see utils.beams"""
    nevents: NotRequired[int]
    """Number of events per run (default tasks_generator.DEFAULT_NEVENTS, 100000)"""
    process_definition: NotRequired[str]
    """Sindarin inserted at $PROCESS_DEFINITION of the template, e.g. the definition of process_name if the template
    does not have it (default empty)"""
    integration_seed: NotRequired[int]
    """Seed of the integration ($SEED of the integration file, default tasks_generator.DEFAULT_INTEGRATION_SEED). The
    seeds of the event generation are derived from the integration and OUTPUT_INDEX, see generation_seed."""
    kwargs: NotRequired[dict[str, str|int|float]]
    """Additional properties of the runs, e.g. { 'SAMPLE_NAME': 'ttbar' }: each is interpreted as a placeholder of the
    template ($SAMPLE_NAME), a field of output_name and import_grids ({SAMPLE_NAME}) and will be replaced accordingly if
    given; values are converted to strings. Properties set by the Whizard tasks (e.g. PROCESS_NAME, POLARIZATION_KEY,
    NEVENTS, SEED, the beam properties) cannot be overwritten; see tasks_generator.RESERVED_PROPERTIES."""
    first_output_index: NotRequired[int]
    """OUTPUT_INDEX of the first iteration (default 0). The seed of the event generation follows from the integration
    (process, polarization and Whizard version) and OUTPUT_INDEX: to add events to an existing sample from another tag,
    start after its last OUTPUT_INDEX."""
    import_grids: NotRequired[str]
    """Directory holding the integration of an existing production (grids *.vg2, phase space configurations *.phs),
    which WhizardIntegration then uses instead of integrating. Format string filled like output_name, environment
    variables are expanded when the grids are copied. The integration must have been done with the same process,
    model and beam setup, see WhizardSteeringFileConstructor.imported_grid_settings."""
    output_name: NotRequired[str]
    """Format string of the output basename (sindarin, working directory and .slcio file), filled with
    the properties of the run, i.e. COM_ENERGY, PROCESS_NAME, WHIZARD_VERSION, POLARIZATION_KEY,
    OUTPUT_INDEX and all kwargs, and WHIZARD_VERSION_TAG (3_1_5 for 3.1.5, as in the ILC productions).
    Defaults to tasks_generator.DEFAULT_OUTPUT_NAME."""

RecoAnaBranchValue = tuple[list[str]|str, int, int, int|None, int, str, str|None, str]
"""A branch in a task inheriting from AbstractRecoAna

    0. input file: str if [6] is None, else must be list[str] input files
    1. chunk index of the given input file
    2. total number of chunks for the file
    3. n_events_skip
    4. n_events_max
    5. mcp_col_name
    6. str output basename or None (if using debug mode or non-grouped submission, i.e. no sub_branch_size column in chunks typed array)
    7. name of the output file written by the steering file (to be moved to the output location); part of the branch value
    instead of a property of the task because output() depends on it and branch values are the same in all processes

      """

class RecoAnaSteeringDict(TypedDict):
    executable: str
    input_files: list[str]
    n_events_skip: int|None
    n_events_max: int|None
    mcp_col_name: str
    output_bname: str|None
    output_file: str

DDSimBranchValue = tuple[str, int, int, int|None, int, str, str]
""" A branch in a task inheriting from AbstractDDSim

0. input LCIO file (generator-level, e.g. from WhizardEventGeneration)
1. chunk index of the given input file
2. total number of chunks for the file
3. n_events_skip (chunk_start), or None
4. n_events_max (chunk_size); -1 means "unset", falling back to AbstractDDSim.n_events_max
5. process
6. proc_pol
"""

# 
