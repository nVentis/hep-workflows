# hep-workflows

This repository includes [luigi](https://github.com/spotify/luigi) and [law](https://github.com/riga/law) workflow implementations of common HEP workloads such as event generation in Whizard, detector simulation (ddsim or SGV) and reconstruction (Gaudi or Marlin).

## Setup

We assume key4hep is available through cvmfs. Also, we assume `law` is available on the command line and the `tqdm` Python module is installed.

If they are not, you can ensure both conditions by first sourcing the key4hep environment (note down the release you use), then using a virtual environment (e.g. `python -m virtualenv testenv && source testenv/bin/activate`) and running

    pip install -e 
    
to install this package and all dependencies. 

When first running workflows, execute `law index --verbose`. Now all workflows tasks are available on the command line through `law run <task>`. Note: The index command must be rerun whenever `law.cfg` is changed or a new task is implemented in a Python file.

For all tasks that run shell scripts (specifically the batch jobs), it is important to get the software environment right. Batch jobs will source the `setup.sh` script before running.

To make sure the software environment is reproducible, we use an `.env` file which should minimally include

    DATA_PATH="/data/dust/user/$(whoami)/zhh"
    SGV_DIR="<PATH_TO_SGV> (if running fast sim is desired)"
    K4H_RELEASE or K4H_NIGHTLY="<RELEASE or WEEKDAY or latest>"
    PYTHON_ENVIRONMENT_PATH="this_dir/testenv (if you used the above command)"

Output data is stored at `$DATA_PATH`.

An example (usable at DESY) would be:

    DATA_PATH="/data/dust/user/$(whoami)/zhh"
    SGV_DIR="/afs/desy.de/group/flc/pool/$(whoami)/MarlinWorkdirs/ZHH/dependencies/sgv"
    K4H_RELEASE="2025-01-28"
    PYTHON_ENVIRONMENT_PATH="/afs/desy.de/group/flc/pool/$(whoami)/MarlinWorkdirs/ZHH/dependencies/hep-workflows/testenv"

Instead of `K4H_RELEASE`, you can set `K4H_NIGHTLY` (takes priority over `K4H_RELEASE`) to source a key4hep nightly build instead of a dated release - required for
`DDSim` and `LowLevelReco` tasks (see below), since ILD@FCC-ee support isn't available on a release
yet. On AlmaLinux 9, this is the LCG `devkey-head` view: the value is the weekday of the nightly (`Mon`, `Tue`, ..., `Sat`; there are no Sunday builds) or `latest`:

    K4H_NIGHTLY="latest"

`setup.sh` also adds the library directories of the view to `LIBRARY_PATH`, which Whizard needs to link its process libraries.

## Usage

After setup, you can execute tasks using `law run <TASK_NAME> [--TASK_PARAMETERS] [--branch=<BRANCH_NUMBER>]`. See the [tests](#tests) section for an example.

For certain tasks, you can supply additional parameters through the double "-" notation.

For workflow tasks, you can also specify the option `--branch=<BRANCH_NUMBER>` if you only want to run one out of a range of jobs to be submitted.

## Tasks and Workflows

Tasks are executed on the current node.

Workflows are executed on a cluster (here, so far only HTCondor is supported). They inherit `BaseWorkflowTask`, which defines what a job requests (memory, cpus, runtime, see below) independent of the batch system, and the workflow classes they can run as, the first being the default: `class MyTask(BaseWorkflowTask, HTCondorWorkflow, law.LocalWorkflow)`. `HTCondorWorkflow` writes the requests to the HTCondor job file; another batch system needs its own such class.

Tasks and workflows may depend on each other. If a task/workflow has an `output()` method, it can be used to define _targets_. Only once all targets exist, a task is only considered done. If a task `B` depends on a task `A` which provides targets, `B` can use them as inputs.

## Configurations

Maybe the most useful feature of this repository is that the whole flow from event generation in Whizard, detector simulation in SGV or ddim, to analysis in Marlin or Gaudi is covered when you use common configuration sets. For this, you need to register an `AnalysisConfiguration` in the `configurations` object from `framework.py`.

An `AnalysisConfiguration` can supply options for event generation or, alternatively, a list of generated event files, parameters for simulation and reconstruction in Marlin. Each configuration has a unique `tag` property, which allows to run tasks one after another using a syntax `law run <TASK_NAME> --tag=<TAG>`. The correct order of tasks is:

1. WhizardEventGeneration (requires WhizardSteeringFileConstructor and WhizardIntegration)
2. GeneratorIndex
3. FastSimSGV
4. RawIndex
5. RecoRuntime
6. CreateRecoChunks
7. RecoFinal
8. AnalysisIndex
9. AnalysisRuntime
10. CreateAnalysisChunks
11. AnalysisFinal

`RecoFinal` is supposed to run high-level reconstruction (e.g. isolated lepton ID, jet clustering, flavor tagging) while `AnalysisFinal` may run analysis-specific code (e.g. kinematic fits). Both may run either in Gaudi with EDM4hep or Marlin with LCIO data.   

You can also specify to start with the final task `AnalysisFinal`, `law` will figure out the rest for you and start with the first non-finished task/workflow.

For configurations with `simulation = EVENT_SIM_ENUM.FULL_DDSIM` (see [Full simulation](#full-simulation-ddsim-and-k4run-based-reconstruction-and-analysis)), step 3 (FastSimSGV) is replaced by:

3. DDSimRuntime
4. CreateDDSimChunks
5. DDSimFinal
6. LowLevelRecoIndex
7. LowLevelRecoRuntime
8. CreateLowLevelRecoChunks
9. LowLevelRecoFinal

followed by the same tasks as for fast simulation (with `high_level_reco`/`analysis = RECO_ANA_RUNMODES.K4RUN` they run Gaudi steering files via k4run instead of Marlin):

10. RawIndex
11. RecoRuntime
12. CreateRecoChunks
13. RecoFinal
14. AnalysisIndex
15. AnalysisRuntime
16. CreateAnalysisChunks
17. AnalysisFinal

Configurations that only generate events set `simulation = None`: they run up to and including `GeneratorIndex` and need no `sgv_inputs` (giving it is an error).

Examples are in `hep_workflows/configs`.

### Runtime escalation / multiplier

All workflows (subclasses of `BaseWorkflowTask`) accept two parameters controlling the wall time requested for their HTCondor jobs:

- `--runtime-escalation`: opt-in flag (default: off). When set, a job killed for exceeding its reserved runtime is granted progressively more wall time on each retry, capped after a few attempts. Disabled by default, so retries keep requesting the batch-system default runtime.
- `--runtime-multiplier=<factor>`: scales the requested runtime of every submitted job by `<factor>` (default: `1.0`), applying from the very first attempt regardless of `--runtime-escalation`. Useful to re-run a tag whose jobs previously timed out with more head room, e.g. `--runtime-multiplier=2`.

### Whizard: WhizardSteeringFileConstructor, WhizardIntegration, WhizardEventGeneration

These tasks generate the events of the `whizard_options` of the configuration, one run per process, polarization and iteration. Each process and polarization is integrated once and the integration is shared by all its iterations:

1. `WhizardSteeringFileConstructor` renders the `sindarin_file` template of each run twice, once for the integration and once for the event generation, replacing each `$<PROP>` by the property of the run. It writes the files, all other files of the template directory (e.g. beam spectra) and a `manifest.json` to `$DATA_PATH/WhizardSteeringFileConstructor/<tag>/`.
2. `WhizardIntegration` has one branch per integration, i.e. per process, polarization and Whizard version. It keeps the process library and grids in `$DATA_PATH/WhizardIntegration/<tag>/<PROCESS_NAME>-<POLARIZATION_KEY>-<WHIZARD_VERSION>/`.
3. `WhizardEventGeneration` has one branch per run. It copies the integration into its working directory `$DATA_PATH/WhizardEventGeneration/<tag>/<outputBasename()>/`, where Whizard only generates events, and moves the sample to `<outputBasename()>.slcio` next to it. It fails if Whizard integrates again instead, i.e. if the two steering files describe different setups. It expects exactly one `.slcio` file (`sample_split_*` is not supported).

The templates are taken from the `whizard_template_dir` of the configuration. It is required: the templates in `hep_workflows/resources/whizard_template` are examples only.

#### Templates

Lines starting with `$INTEGRATE_ONLY` are only part of the integration file, lines starting with `$SIMULATE_ONLY` only of the event generation file. All other lines are part of both:

```
$INTEGRATE_ONLY seed = $SEED
$INTEGRATE_ONLY integrate ( $PROCESS_NAME )
$SIMULATE_ONLY n_events = $NEVENTS
$SIMULATE_ONLY $sample = "$OUTPUT_NAME"
$SIMULATE_ONLY simulate ( $PROCESS_NAME ) { ?polarized_events = true }
```

Whizard reuses the grids as long as everything evaluated up to `integrate`/`simulate` describes the same setup. Hence:

- `$NEVENTS`, `$OUTPUT_NAME` and `$OUTPUT_INDEX` may only be used in `$SIMULATE_ONLY` lines, not even in comments of other lines (comments are not parsed).
- `$SIMULATE_ONLY` lines and `sindarin_post_hook` must not change anything the integration depends on. Whizard does not notice every such change: the value of a user variable used in `cuts` (`real default_Mll_cut = 20 GeV`) is not part of the checksum of the grids, unlike the cut expression, so the event generation would silently use the grids and cross-section of the other cut.
- A placeholder is the longest name of letters, digits and underscores after `$`: `$PROCESS_NAME_lib` is not `$PROCESS_NAME` followed by `_lib`. Concatenate in sindarin instead (`"$PROCESS_NAME" & "_lib"`).
- All runs with the same process, polarization and Whizard version share one integration, so their integration files must not differ; otherwise give the processes different names.

#### Change detection

The output of a `WhizardIntegration` branch is `fingerprint.<fingerprint>.json` in its directory, written last. The fingerprint is a hash of the integration file, the other files of the template directory, the Whizard version and an imported integration. Blank lines, comment lines and trailing whitespace do not count. Once it changes, e.g. after editing a statement of the template, the integration is done again. Events generated before are kept.

#### Seeds

`$SEED` is a placeholder for the seed in the sindarin file: in the integration file 814995 unless set by `integration_seed` of a `WhizardOption` (not `kwargs`), in the event generation file the generation seed (see below). Unless the template sets `seed = $SEED`, it is inserted before the first `integrate`/`simulate`; a template that sets another seed is rejected.

The seeds of the event generation are derived from the name of the integration and `OUTPUT_INDEX`. They are unique and do not change when the steering files are edited. (Whizard only uses seeds modulo 2^15 and, without a seed, the clock, so random seeds would give identical samples for some iterations.)

- To add events to a sample from another tag, set `first_output_index` of the `WhizardOption` to continue after its last `OUTPUT_INDEX`.
- For samples generated with other seeds, the offset of the seeds of an integration (its `seed_offset` in the manifest) can be set: `{ 'WhizardSteeringFileConstructor': { 'generation_seed_offsets': { '<PROCESS_NAME>-<POLARIZATION_KEY>-<WHIZARD_VERSION>': <offset> } } }`.

#### Resources and Whizard version

The resources of the batch jobs are `request_memory_mb` (default 3000), `request_cpus` and `request_runtime_h` of `BaseWorkflowTask`, independent of the batch system. They can be set through `task_kwargs`, e.g. `{ 'WhizardEventGeneration': { 'request_memory_mb': 5000 }, 'WhizardIntegration': { 'request_cpus': 8 } }` (`'WhizardBaseTask'` for both Whizard tasks, `'BaseWorkflowTask'` for all tasks).

- They are read when the jobs are submitted. A function of the task in `task_kwargs` is then called with the workflow task: it may use its parameters (e.g. `--branches`), but not `branch_data`.
- `request_cpus` is also the number of OpenMP threads (default 1).
- `request_runtime_h` requests that runtime in hours from the first attempt on; `--runtime-multiplier` scales it. Without it, long integrations need `--runtime-multiplier`, e.g. `law run WhizardIntegration --tag=<tag> --runtime-multiplier=20` for 60 h (20 × `max_runtime` of 3 h).

Whizard runs in the environment law runs in, unless `task_kwargs` sets a setup command, e.g. to use the Whizard version of an existing production: `{ 'WhizardEnvironment': { 'whizard_setup': 'source /cvmfs/sw.hsf.org/key4hep/setup.sh -r 2026-04-08' } }`.

- Every Whizard call then runs after this command in a clean environment (`env -i`, keeping `HOME`, `USER`, `TMPDIR` and a few others), as the key4hep setup refuses to run in an environment it already set up.
- Set it for `WhizardEnvironment`, i.e. all Whizard tasks: the version is part of the output and integration names, and both tasks fail if their version differs from the one of the steering files.

#### Importing an existing integration

Set `import_grids` of the `WhizardOption` to the directory of the integration, a format string like `output_name`, e.g. `'/path/E{COM_ENERGY}.{PROCESS_NAME}.{POLARIZATION_KEY}'`. Use the Whizard version of the production (`whizard_setup`).

`WhizardIntegration` then copies its grids (`*.vg2`) and phase space configurations (`*.phs`) and only builds the process library. It fails if Whizard integrates again or changes them, i.e. if the setup differs from the production.

Both steering files get the `imported_grid_settings` of `WhizardSteeringFileConstructor` at their top. The defaults are:

- `?omega_openmp = false`: it is true by default in OpenMP builds such as key4hep's, and the process checksums of OpenMP and non-OpenMP builds (e.g. MPI) differ otherwise.
- `?check_grid_file = false`: the checksum in the grid header includes the beam setup verbatim, e.g. the path of the circe2 file. The checks of process, model and phase space stay on.

Other settings can be given through `task_kwargs`, e.g. for a production made with an OpenMP build: `{ 'WhizardSteeringFileConstructor': { 'imported_grid_settings': '?check_grid_file = false\n' } }`.

#### Beam configurations: photon-photon and electron-photon processes

The keys of `iters_per_polarization` (`POLARIZATION_KEY`) name the beam configuration, one letter per side, as in the ILC productions (see `hep_workflows/utils/beams.py`):

| Letter | Meaning | Beam | Structure function | Polarization |
|---|---|---|---|---|
| `L`, `R` | polarized e-/e+ | `e1`/`E1` | `isr` | -1 / +1 |
| `U` | unpolarized e-/e+ | `e1`/`E1` | `isr` | none |
| `W` | virtual photon (EPA) | `e1`/`E1` | `epa` | none |
| `B` | real beamstrahlung photon | `A` | `none` | none |

Without `iters_per_polarization`, the default runs are `eL.pL`, `eL.pR`, `eR.pL`, `eR.pR` (see `DEFAULT_POLARIZATION_KEYS`). Photon-photon processes (`A, A => ...`) use `eW.pW`, `eW.pB`, `eB.pW`, `eB.pB`; electron-photon (`e1, A => ...`) uses `eL.pW`, `eL.pB`, `eR.pW`, `eR.pB`; positron-photon (`A, E1 => ...`) uses `eW.pL`, `eB.pL`, `eW.pR`, `eB.pR`. Each key has its own integration. A process whose initial state does not fit the key is rejected.

One template serves all beam configurations through these placeholders:

```
beams = $BEAMS => circe2 => $BEAM_SF
$circe2_file = "$CIRCE2_FILE"
beams_pol_density = @($BEAMPOL1),@($BEAMPOL2)
?isr_handler = $ISR_HANDLER
?epa_handler = $EPA_HANDLER
logical ?bmrem_both = $BMREM_BOTH            ! sides with an EPA beam remnant, e.g. to exclude it from cuts
logical ?bmrem_electron = $BMREM_ELECTRON
logical ?bmrem_positron = $BMREM_POSITRON
```

`$INITIAL_STATE` is the colliding pair (e.g. `e1, A`). `$CIRCE2_FILE` comes from `AnalysisConfiguration.beam_spectrum`, the spectrum of all runs of the configuration (another spectrum needs another configuration). It holds one circe2 file per colliding pair, relative to the template directory, plus the luminosities of those pairs:

```python
beam_spectrum = {
    'circe2_files': { 'ee': '250_SetA_ee024.circe', 'eg': '250_SetA_eg024.circe',
                      'ge': '250_SetA_ge024.circe', 'gg': '250_SetA_gg024.circe' },
    'luminosities': { 'ee': 1.720e34, 'eg': 0.9043e34, 'ge': 0.9081e34, 'gg': 0.7460e34 },  # per bunch crossing
}
```

Each circe2 photon spectrum is normalized to one, so Whizard's cross-section of runs with real photons (`B`) is per luminosity of their pair. The factor converting it to the e+e- luminosity, `L_pair / L_ee`, is the `lumi_ratio` of the integration in the manifest. It is 1 for all other runs, and it is not yet applied to the cross-section that Whizard writes into the LCIO files. Virtual photons need no factor, since the EPA flux is part of the structure function.

Note for Whizard versions < 3.0.3: the ILC MC productions multiplied the cross-section of EPA (`W`) processes by 2 per EPA side (`weight = 2` or `weight = 4` in their sindarins) to work around a bug. With current key4hep versions (Whizard >= 3.0.3), make sure *not* to include these, otherwise cross-sections are 2 or 4 times too high.

`hep_workflows/configs/test_e250_photons.py` is an example: one template for all beam configurations (`resources/whizard_template_photons/whizard.photons250.sin`), a synthetic beam spectrum, whose small circe2 files its `setup()` builds with Whizard's `circe2_tool` (no download, nothing in the repository), and seven beam configurations (`eW.pW`, `eB.pB`, `eW.pB`, `eL.pW`, `eL.pB`, `eW.pR`, `eB.pR`) with tiny processes and 10 events each. It has no simulation (`simulation = None`); CI runs it up to `GeneratorIndex` (`test_integration_photons.py`, about a minute).

Files the template includes must be in a subdirectory of the template directory (e.g. `include("sindarins/cuts.sin")`): `.sin` files at its top level are not copied to the runs.

#### Output names and use without an AnalysisConfiguration

`outputBasename()` defaults to `E{COM_ENERGY}_TDR.P{PROCESS_NAME}.Gwhizard-{WHIZARD_VERSION}.{POLARIZATION_KEY}.{OUTPUT_INDEX}`. The `output_name` of a `WhizardOption` sets another format string. It may use the same fields, `WHIZARD_VERSION_TAG` (the version with underscores, as in the ILC productions: `Gwhizard-3_1_5`) and all keys of its `kwargs`, e.g. `E{COM_ENERGY}-{BEAM_LABEL}.P{PROCESS_NAME}...` with `kwargs = {'BEAM_LABEL': 'SetA'}`. The names of all runs of a configuration must differ and should keep `.Gwhizard-{WHIZARD_VERSION}.`, by which `WhizardTaskReport` finds the working directories.

Without an `AnalysisConfiguration`, the runs are defined by subclassing:

1. Override `whizard_option_branches` and `whizard_template_dir` in a subclass of `WhizardSteeringFileConstructor`.
2. Set it as `steering_files_task` of a subclass of `WhizardIntegration`.
3. Set that as `integration_task` of a subclass of `WhizardEventGeneration`.

`hep_workflows/configs/test_e550_bbbb.py` is an example, including the overrides for `FastSimSGV`.

### FastSimSGV

This workflow runs [SGV](https://gitlab.desy.de/mikael.berggren/sgv) fast simulation on the provided input files and a given steering file. For this to work, the `SGV_DIR` environment variable must exist.

For each input `LCIO` file, exactly one output `LCIO` file is written.

### GeneratorIndex / RawIndex / AnalysisIndex

The index tasks (`AbstractIndex`) read a set of files and write two indices to `$DATA_PATH/<task>/<tag>/`, as `.npy` and `.csv`:

- `samples`: each file with its location, number of events, process and polarization (`proc_pol`) and MCParticle collection.
- `processes`: each process and polarization with its cross-section.

Each index covers one stage:

| Task | Indexes | Used by |
|---|---|---|
| `GeneratorIndex` | the generator-level LCIO files `generator_files` (default: the output of `WhizardEventGeneration`, if `whizard_options` are given; must be set for full simulation without them) | `FastSimSGV`, `DDSim*` |
| `RawIndex` | the input of the high-level reconstruction, `high_level_reco_input_files` (default: `slcio_files`, for legacy reasons; for fast simulation the output of `FastSimSGV`, for full simulation that of `LowLevelRecoFinal`) | `RecoRuntime`, `CreateRecoChunks`, `RecoFinal` |
| `AnalysisIndex` | the output of `RecoFinal` | `AnalysisRuntime`, `CreateAnalysisChunks`, `AnalysisFinal` |

LCIO files carry the process bookkeeping Whizard writes. edm4hep files (`K4RUN` stages, see [Stages](#stages-low_level_reco-high_level_reco-analysis)) do not: their process, polarization and event numbers are read from the `meta.json` sidecar each job writes, and the cross-sections from the index of the previous stage (`GeneratorIndex` for `RawIndex`, `RawIndex` for `AnalysisIndex`), required as `upstream_index`.

The suffix of `proc_pol` is the beam configuration, one letter per side (see [Beam configurations](#beam-configurations-photon-photon-and-electron-photon-processes)): `LL`, `LR`, `RL`, `RR` and `NN` (unpolarized) for e+e-, and with photons e.g. `LB` (`eL.pB`), `WB` (`eW.pB`), `BB`. The LCIO header cannot tell photons apart: it has polarization 0 for virtual and real photons and unpolarized leptons alike. The index therefore takes the beam key from the file name (e.g. `.eW.pB.`, as in ILC productions), else from the `meta.json` sidecar, else from the header polarization. The key must agree with the header polarization. The cross-section is always the one in the file. For beamstrahlung photons (`B`) it is therefore per luminosity of the colliding pair, not of e+e-, as in the ILC productions; `combined_cross_section` and `get_process_normalization` rescale it to the e+e- luminosity if given the luminosities of the beam spectrum (`luminosities=config.beam_spectrum['luminosities']`), and `sample_weight` if given `lumi_ratio` (see `suffix_lumi_ratio`); without, their results for `B` samples are too high by `1 / lumi_ratio`.

Both indices have, as their last columns, `beam_type_e` and `beam_type_p`: what collides on each side, derived from the suffix, as `utils.beams.BeamType` (`LEPTON` = 0, `VIRTUAL_PHOTON` = 1 for EPA, `BEAMSTRAHLUNG` = 2). The polarization of a lepton stays in `pol_e`/`pol_p`, so `L`, `R` and `N` are `LEPTON` with -1, +1 and 0. They are for selections, e.g. `samples[samples['beam_type_p'] == BeamType.BEAMSTRAHLUNG]`; weights use `proc_pol`. Read indices with `ProcessIndex.read_processes`/`read_samples` instead of `np.load`: indices written before these columns existed get them from `proc_pol`.

Samples are weighted per beam configuration (`sample_weight` with the suffix, `combined_cross_section`). A lepton side contributes (1 ∓ P)/2, as before, and a photon side 1. All beam configurations of a process add up, e.g. `aa_2f_z_h` with `WW`, `WB`, `BW` and `BB`.

`--overview` prints the overview of a finished index again.

### RecoAnaBaseJob

The base of the reconstruction and analysis workflows (`RecoRuntime`/`RecoFinal`, `AnalysisRuntime`/`AnalysisFinal` and, for full simulation, the low-level reconstruction). Depending on the stage in the configuration, a branch runs Marlin or k4run with the task's `steering_file` on its input. It writes:

- a working directory, holding everything the steering file writes and a `meta.json` sidecar (runtime, number of events, process, ...);
- the `output_file` of the steering file, moved next to it (e.g. `reco.slcio`, `AIDA.root`).

The task attributes are set per configuration through `task_kwargs`, for any class of the inheritance chain: `'RecoAnaBaseJob'` (all), `'RecoAbstract'` (`RecoRuntime`/`RecoFinal`) or `'AnalysisAbstract'` (`AnalysisRuntime`/`AnalysisFinal`). An entry is a dict or a function of the task returning one. Examples:

- `steering_file`, `output_file`;
- the output checks `check_output_lcio_files`, `check_output_root_ttrees` and `check_output_files_exist`;
- `debug_n_files_to_process`.

The `constants` and `globals` of the configuration are passed as `--constant.K=V`/`--global.K=V` to Marlin and as `--K V` to k4run.

### RecoRuntime / AnalysisRuntime

Runtime measurement. They run the steering file on the first `debug_n_files_to_process` files (default 3, `None` for all) of each process and polarization of their index, one branch per file, with all events (or `n_events_max` of the task). `CreateRecoChunks`/`CreateAnalysisChunks` derive the time per event from the `meta.json` of these runs.

### CreateRecoChunks / CreateAnalysisChunks

These split the samples of the index into chunks (the branches of the Final task) whose runtime fits `--jobtime`, using:

- the time per event measured by the Runtime task, minus the start-up time (`T_STARTUP`);
- `--fraction`, the fraction of the available events to use (default 1).

| Task | `--jobtime` default | Split |
|---|---|---|
| `CreateRecoChunks` | 7200 s | splits each sample into chunks of events (`ONE_TO_MANY`) |
| `CreateAnalysisChunks` | 1800 s | groups the chunks of `RecoFinal` back by sample (`MANY_TO_MANY`) |

`--max-events-per-chunk` additionally caps the events per chunk. The outputs (`chunks`, `runtime_analysis`, `time_per_event`, `process_normalization`, as `.npy` and `.csv`) are shown as an overview, which `--overview` prints again.

### RecoFinal / AnalysisFinal

The production run. They process all events of the chunk plan, one branch per chunk of `CreateRecoChunks`/`CreateAnalysisChunks`. `AnalysisIndex` indexes the output of `RecoFinal`.

### Full simulation (ddsim) and k4run based reconstruction and analysis

These run full simulation (via `ddsim`), reconstruction (via `k4run`) and analysis for the [ILD@FCC-ee](https://github.com/HEP-FCC/FCC-config/blob/main/FCCee/FullSim/ILD_FCCee/README.md) detector models (`ILD_FCCee_v01`/`ILD_FCCee_v02`) and the ILD@ILC models, as an alternative to `FastSimSGV` and Marlin. All output a single edm4hep ROOT file per chunk - no AIDA/PfoAnalysis/log files are kept - and the output of `K4RunLowLevelRecoFinal` includes a `PandoraPFOs` collection, making it usable wherever `FastSimSGV`'s output would be.

Full ILD@FCC-ee support currently only exists on **key4hep nightlies**, not a dated release - set `$K4H_NIGHTLY` (see [Setup](#setup)) so setup.sh/bootstrap.sh sources a nightly before these tasks run. They deliberately don't (re-)source a nightly stack themselves: key4hep's nightly setup.sh refuses to run on top of an already-sourced stack, which is always the case by the time a job's command runs.

Like `RecoRuntime`/`RecoFinal`, each stage is really a Runtime/CreateChunks/Final triple performing a runtime analysis, then a chunking, then the full production run:

- `DDSimRuntime` / `CreateDDSimChunks` / `DDSimFinal` (`tasks_sim_full.py`) - reads `GeneratorIndex`'s generator-level LCIO samples (ddsim reads LCIO input directly, no conversion needed) and writes edm4hep files with simulated hits (one file and one directory per sample chunk, via a `ONE_TO_MANY` split, same as `CreateRecoChunks`).
- `LowLevelRecoIndex` / `LowLevelRecoRuntime` / `CreateLowLevelRecoChunks` / `LowLevelRecoFinal` (`tasks_low_level_reco.py`) - the low level reconstruction after ddsim. The index re-indexes `DDSimFinal`'s actual output (using `edm4hep_event_count()`, since these are edm4hep, not LCIO, files) into the same samples.npy/processes.npy shape `AbstractIndex` produces, analogous to how `AnalysisIndex` re-indexes `RecoFinal`'s output. The reconstruction (`LowLevelRecoAbstract`, a `RecoAnaBaseJob`) runs the detector's reconstruction chain (tracking, calo digitisation, PandoraPFA), grouping `DDSimFinal`'s per-source-file chunks back together (a `MANY_TO_MANY` split, same as `CreateAnalysisChunks`).
- `RecoRuntime` / `CreateRecoChunks` / `RecoFinal` and `AnalysisRuntime` / `CreateAnalysisChunks` / `AnalysisFinal` (`tasks_reco_ana.py`, `tasks_chunks.py`) - the high level reconstruction (e.g. jet clustering, isolated lepton/photon identification) and the channel-specific analysis. They are used for both Marlin and k4run: with `high_level_reco`/`analysis = RECO_ANA_RUNMODES.K4RUN`, a Gaudi steering file is run via `k4run` instead of a Marlin steering file via `Marlin` (see `AbstractRecoAna.build_command`). For full simulation, `RawIndex` indexes the output of `LowLevelRecoFinal`, i.e. the input of `RecoRuntime`/`RecoFinal`. Chunking works exactly as with Marlin (events are skipped via `LcioEvent.skipNEvents` for LCIO and `IOSvc.FirstEventEntry` for edm4hep input).

All these tasks derive from `AbstractRecoAna` (`tasks_reco_ana.py`): depending on the `RECO_ANA_RUNMODES` of the stage, it runs `Marlin` or `k4run <steering_file>` with the input files, the compact file and an output file name; what happens is up to the steering file. What the tasks do is independent of the implementation. Every job has a directory (everything the steering file writes, and a `meta.json` sidecar with timing, number of events and process) and a file (`output_file`, stored in the branch values; set it via `task_kwargs`) as output, as do the `DDSim` jobs. Steering files with a non-standard command line can have their command built differently by overwriting `build_run_command` via `task_kwargs` (a function receiving the task and the steering parameters, which may call `AbstractRecoAna.build_run_command`), as done by `LowLevelRecoAbstract` for ILDConfig's `ILDReconstruction.py`.

For a config to use this path instead of `FastSimSGV`, set `simulation = EVENT_SIM_ENUM.FULL_DDSIM` on its `AnalysisConfiguration` (see `framework.py`); `slcio_files` is not used for full-sim workflows; the input of ddsim is given by `generator_files`. Marlin cannot read the edm4hep output of ddsim/k4run, see [Stages](#stages-low_level_reco-high_level_reco-analysis) for how to select k4run for the stages after the simulation.

#### Stages: `low_level_reco`, `high_level_reco`, `analysis`

Which framework runs the stages after the simulation is selected per stage by these `AnalysisConfiguration` options (values of `RECO_ANA_RUNMODES`), and the required task dependencies are injected automatically:

| option | values | default |
|---|---|---|
| `low_level_reco` (tracking, calorimeter digitisation, PandoraPFA) | `K4RUN`, or `None` to skip it | `K4RUN` for `FULL_DDSIM`; always `None` (forced) for `FAST_SGV`, whose output is already reconstructed |
| `high_level_reco` (`RecoRuntime`/`RecoFinal`) | `MARLIN`, `K4RUN` | `MARLIN` |
| `analysis` (`AnalysisRuntime`/`AnalysisFinal`) | `MARLIN`, `K4RUN` | `MARLIN` |

Since Marlin cannot read edm4hep, once a stage runs k4run, all following stages must, too (checked when the configuration is created). Gaudi can run on fast simulation samples: for `FAST_SGV`, set `high_level_reco` and/or `analysis` to `K4RUN`; k4run then reads the LCIO output of SGV. Examples: `hep_workflows/configs/test_e250_zh_full_k4run.py` (full simulation) and `test_e250_zh_fast_k4run.py` (fast simulation). There is no full-simulation configuration with a Marlin based high-level reconstruction; for fast simulation, see `test_e250_zh_fast_marlin.py`.

`steering_file`/`compact_file` are obligatory parameters (no built-in default) on both `AbstractDDSim` and the reconstruction/analysis tasks - set them and other options via `task_kwargs['DDSimBaseJob']`/`task_kwargs['LowLevelRecoAbstract']`/..., same mechanism as `task_kwargs['RecoAnaBaseJob']`. `task_kwargs` entries can be given for any class in the inheritance chain, e.g. `'RecoAnaBaseJob'` (all), `'RecoAbstract'` (`RecoRuntime`/`RecoFinal`), `'AnalysisAbstract'` or `'LowLevelRecoAbstract'`. `ddsim_arguments` (same task_kwargs keys) passes extra CLI arguments to `ddsim`. For the reconstruction/analysis tasks, `constants` and `globals` (the `AnalysisConfiguration` options and task attributes, formerly `marlin_constants`/`marlin_globals`) are passed as `--constant.K=V`/`--global.K=V` to Marlin and as `--K V` to k4run. No such parameters (e.g. `ILDConfigDir` for Marlin, `cmsEnergy` for ILDReconstruction.py) are hard-coded: define them in the configuration.

The k4run low level reconstruction runs [ILDConfig](https://github.com/iLCSoft/ILDConfig)'s own `StandardConfig/production/ILDReconstruction.py` directly (via `LowLevelRecoAbstract`'s `steering_file`; set `constants = { 'lcioOutput': 'off', 'cmsEnergy': <energy> }`) - it requires `$ILD_CONFIG_DIR` (an `ILDConfig` checkout) to be set, for the `Calibration`/`Config`/`Tracking`/`CaloDigi`/`ParticleFlow`/`HighLevelReco` files it imports from there.

For the high level reconstruction and the analysis, `resources/k4run` has example steering files. They are called as `k4run <steering_file> --inputFiles <files> --compactFile <file> --outputFile <file> -n <n> [--IOSvc.FirstEventEntry=<n>]` and must write the file given by `--outputFile`. Everything else they write into the working directory ends up in the output directory of the task, next to a `meta.json` sidecar (timing, number of events, process; written for both Marlin and k4run, and replacing the `FinalStateMeta.json` of the ZHH repository, which is still read for already existing directories):

- `high_level_reco.py` runs FastJet, isolated lepton and isolated photon identification (the lepton MVA weights are detector specific: pass `isoElectronWeights`/`isoMuonWeights` via `constants`; by default, the ILD ones from `$ILD_CONFIG_DIR` are used) (adapted from [HInv_ExScalar](https://github.com/ILDAnaSoft/HInv_ExScalar/blob/main/scripts/steering_example.py)).
- `analysis_lepton_pairing.py` only runs the `LeptonPairing` processor on the output of the former. This processor is part of the [ZHH](https://github.com/ILDAnaSoft/ZHH) repository and not of the key4hep stack: it has to be compiled against the key4hep stack in use, and the library is attached via `constants = { 'marlinDll': '<path to library>' }`. The ROOT file with the TTree it fills ends up in the output directory of the task.

An example for all of this is `hep_workflows/configs/test_e250_zh_full_k4run.py`.

**Known upstream issue** (as of the 2026-08-12 nightly): `MyConformalTracking` (from `Tracking/TrackingReco_FCCeeMDI.py`) throws a `map::at` exception while processing events, for both `ILD_FCCee_v01` and `ILD_FCCee_v02`, reproduced with several different `ddsim` particle-gun inputs. This looks like an `ILDConfig`/`k4geo` compatibility gap rather than anything fixable from this repository; ddsim itself (`DDSimFinal`) is unaffected and was verified end-to-end against real `ILD_FCCee_v01`/`v02` geometry.

## Tests

### Test configurations

`hep_workflows/configs` contains small `AnalysisConfiguration`s (e+e- -> mu+mu- h at 250 GeV, two polarizations, 100 events each). Except `test_e250_photons`, they all run the chain from `WhizardEventGeneration` to `RecoFinal` (the analysis stage is not covered). Together, they cover the combinations of simulation and framework per stage:

| module | simulation | low-level reco | high-level reco | stack |
|---|---|---|---|---|
| `test_e250_zh_fast_marlin` | SGV | - | Marlin (`resources/marlin/high_level_reco.xml`) | release or nightly |
| `test_e250_zh_fast_k4run` | SGV | - | k4run | nightly |
| `test_e250_zh_full_k4run` | ddsim | k4run | k4run | nightly |
| `test_e250_photons` | `None` (up to `GeneratorIndex`) | - | - | release or nightly |

Each configuration installs its dependencies beyond CVMFS in `setup()` (see `configs/provisioning.py`) if `$SGV_DIR`/`$ILD_CONFIG_DIR` do not exist, to `$PROVISION_DIR` (default: `$HOME`). Note that SGV is compiled against the key4hep stack in use: it has to be reinstalled if the stack changes. The Python environment (`PYTHON_ENVIRONMENT_PATH`) is tied to the stack as well.

Run them with an explicit `--module` (law only imports the module defining the requested task). `HEP_WORKFLOWS_DEFAULT_WORKFLOW=local` runs all workflows on the current node instead of HTCondor (the default workflow of all tasks):

    export HEP_WORKFLOWS_DEFAULT_WORKFLOW=local
    law run RecoFinal --tag=250-e2e2h-ild-fast-marlin --module hep_workflows.configs.test_e250_zh_fast_marlin --local-scheduler

`hep_workflows/configs/test_e550_bbbb.py` additionally includes a minimal example to run event generation using Whizard, fast simulation using SGV and an overview of the produced files using the `ProcessIndex` class: `law run TestIndex550bbbb`.

### pytest

    pip install -e ".[test]"
    pytest                      # unit tests; need no software stack
    pytest -m integration       # integration tests

The unit tests cover `utils/filenames.py`, `utils/normalization.py` and the consistency of the configurations and `law.cfg` (`test_configs.py`).

The integration tests (`tests/test_integration.py`) run `law` in a subprocess after sourcing `setup.sh`, i.e. in the same software environment as the batch jobs (key4hep from CVMFS and the Python environment), see `tests/conftest.py`. They check the dependency tree of each configuration and run the chain up to `RecoFinal`, checking that all outputs contain events and that the chunks of `RecoFinal` (forced to several per sample) process exactly the events of the chunk plan, without overlaps or gaps between neighbouring chunks. `tests/test_event_boundaries.py` checks the same quickly (~1 min) for the Marlin and k4run commands on small files with known event numbers, using minimal steering files. The environment is taken from `$HEP_WORKFLOWS_TEST_ENV` (an `.env` file), else `$DOT_ENVIRONMENT_FILE`, else `hep_workflows/.env`, and from the environment variables of the calling process (e.g. in CI); `DATA_PATH` is always replaced by a temporary directory. Tests of the configurations requiring a nightly are skipped unless `K4H_NIGHTLY` is set.

### Continuous integration

`.github/workflows/ci.yml` builds the `Dockerfile` on every push to `main`, pull request and manual run, pushes the image to `ghcr.io/<owner>/<repo>` (tagged with the branch/PR and commit), and runs the tests in parallel jobs in exactly that image (referenced by digest): the unit tests, and one integration test job per test configuration (`fast-marlin`, `fast-k4run`, `full-k4run`, `photons`).

The image contains the repository, the `law` index (`law index`; `law run` does not find any task without it), the Python environment and SGV, which are tied to the key4hep stack. It also needs `libtirpc-devel`, which Whizard links its process libraries against. ILDConfig (large, independent of the stack) is not part of it: the configurations that need it clone it when the tests run. It is built with the latest key4hep nightly (`K4H_NIGHTLY=latest` is resolved to the weekday of the LCG `devkey-head` view and pinned in `hep_workflows/.env`, so that the tests use the stack the image was built with). CVMFS is mounted by `/mount.sh` (a step of the jobs, and a privileged `RUN` for the build, which needs `docker buildx build --allow security.insecure`). The build cache is deliberately not used: it cannot know about changes of the nightly. Pull requests from forks cannot push to the registry and are not tested.

To run the tests in the image locally:

    docker buildx build --allow security.insecure -t hep-workflows .
    docker run --privileged -it hep-workflows
    source hep_workflows/setup.sh && pytest -m "integration" -k fast-marlin

## Plugins

In order to extend this code, you can use Python entrypoints, which are loaded in `framework.py` when executing tasks using `law`. If you are implementing tasks in a repository `repo-B`, you can use the following structure to use this mechanism

    repo-B/
    ├── pyproject.toml
    └── repo_B/
        ├── __init__.py
        ├── plugin.py
        └── tasks.py

In the `pyproject.toml` file, you can reference a function that registers your tasks under the `hep_workflows.tasks` entrypoint:

    [project]
    name = "repo-b"
    version = "0.1.0"

    [project.entry-points."hep_workflows.tasks"]
    repo_b = "repo_b.plugin:register"

Then, finally, in `repo_b/plugin.py`, you can have

    def register():
        from .tasks import *

assuming you have defined all your tasks at `repo_b/tasks.py`. Then, when `framework.py` looks for registered entrypoints, it will call the `register` function in the external repository and all tasks are loaded.

Note: Entrypoints only work when the package in `repo-b` was installed correctly, e.g. using `pip install -e .`. Including the directory in PYTHONPATH is _not_ enough.

## More examples

For more examples, see the ILDAnaSoft [ZHH](https://github.com/ILDAnaSoft/ZHH) repository.