from collections.abc import Callable, Iterable
from typing import Literal, cast
from .utils import ShellTask, BaseTask
from .utils.types import WhizardOption
from .utils.beams import BeamSpectrum, beam_properties, check_initial_state
from .framework import BaseWorkflowTask, HTCondorWorkflow, configurations, task_setting
import functools, glob, hashlib, json, os, re, shlex, shutil
import os.path as osp
import subprocess, law

DEFAULT_OUTPUT_NAME = 'E{COM_ENERGY}_TDR.P{PROCESS_NAME}.Gwhizard-{WHIZARD_VERSION}.{POLARIZATION_KEY}.{OUTPUT_INDEX}'

# seed of the integration, unless given by integration_seed of the WhizardOption
DEFAULT_INTEGRATION_SEED = 814_995

# properties set by whizard_runs besides those of each run, which kwargs of a WhizardOption may not set either:
# CIRCE2_FILE (only set with a circe2 file for the colliding pair), OUTPUT_NAME and IMPORT_GRIDS (output_name and
# import_grids of the option) and WHIZARD_VERSION_TAG (see format_run_properties)
RESERVED_PROPERTIES = (
    'CIRCE2_FILE',
    'OUTPUT_NAME',
    'IMPORT_GRIDS',
    'WHIZARD_VERSION_TAG'
)

# events per run of a WhizardOption without nevents
DEFAULT_NEVENTS = 100_000

# beam keys (see utils.beams) of the runs of a WhizardOption without iters_per_polarization, in this order; this
# defines the default beam settings for which events are generated, see whizard_runs
DEFAULT_POLARIZATION_KEYS = (
    'eL.pL',
    'eL.pR',
    'eR.pL',
    'eR.pR'
)

# Whizard only uses seeds modulo 2^15 and increments the seed for each random number generator it creates (beam
# spectrum, integrator, simulation). The seeds of the event generation are therefore spaced by GENERATION_SEED_STRIDE
# within [1, N_GENERATION_SEEDS], starting at an offset per integration, see generation_seed
GENERATION_SEED_STRIDE = 8
N_GENERATION_SEEDS = 2**15 - GENERATION_SEED_STRIDE
MAX_GENERATIONS_PER_INTEGRATION = N_GENERATION_SEEDS // GENERATION_SEED_STRIDE

# Sindarin templates are rendered twice: once for the integration (WhizardIntegration), once for the event
# generation (WhizardEventGeneration). Lines starting with $INTEGRATE_ONLY are only part of the integration file,
# lines starting with $SIMULATE_ONLY only of the event generation file (the marker itself is removed).
INTEGRATE_ONLY = 'INTEGRATE_ONLY'
SIMULATE_ONLY = 'SIMULATE_ONLY'
MARKER_LINE = re.compile(r'^(\s*)\$(INTEGRATE_ONLY|SIMULATE_ONLY)\b[ \t]?(.*)$')
MARKER = re.compile(r'\$(INTEGRATE_ONLY|SIMULATE_ONLY)\b')
COMMENT_LINE = re.compile(r'^\s*[#!]')

# properties of a run which only concern the event generation; the integration file must not depend on them,
# so that all runs of one process and polarization share one integration. They must not appear anywhere in the
# integration file, not even in comments: only $SIMULATE_ONLY lines may use them (see render_integration)
GENERATION_ONLY_PROPERTIES = ('NEVENTS', 'OUTPUT_NAME', 'OUTPUT_INDEX')

# a placeholder is $ followed by the longest possible name of letters, digits and underscores: $PROCESS_NAME_lib is the
# placeholder PROCESS_NAME_lib (kept unless it is a property), not $PROCESS_NAME followed by _lib (see replace_placeholders)
PLACEHOLDER = re.compile(r'\$([A-Za-z_][A-Za-z0-9_]*)')

SEED_STATEMENT = re.compile(r'^[ \t]*seed\s*=\s*(\S+)', re.MULTILINE)
INTEGRATE_STATEMENT = re.compile(r'^[ \t]*integrate\s*\(', re.MULTILINE)
SIMULATE_STATEMENT = re.compile(r'^[ \t]*simulate\s*\(', re.MULTILINE)

# integration grids written by Whizard (VAMP: .vg/.vgx, VAMP2: .vg2/.vgx2)
GRID_FILE = re.compile(r'\.vgx?2?$')

# output of a branch of WhizardIntegration, in the directory of the integration: records the manifest entry of the
# integration, including its fingerprint (see integration_fingerprint). As the name contains the fingerprint, the
# integration is done again once it changes
FINGERPRINT_FILE = 'fingerprint.{}.json'
FINGERPRINT_FILE_PATTERN = re.compile(r'^fingerprint\.[0-9a-f]+\.json$')

# lines of the Whizard output telling that it (re-)integrates, i.e. the grids of WhizardIntegration were not used
REINTEGRATION_MESSAGES = (
    'parameter mismatch',               # VAMP2: header: parameter mismatch, discarding pass from file ...
    'Initialize new grids',             # VAMP2: Initialize new grids and write to file ...
    'discarding old configuration',     # Phase space: discarding old configuration (model parameters changed)
)

# default of WhizardSteeringFileConstructor.imported_grid_settings, set at the top of the integration and event generation
# files of runs importing the integration of an existing production (WhizardOption.import_grids):
# - the process checksum depends on ?omega_openmp; true by default in OpenMP builds of Whizard such as key4hep's, which
#   hep_workflows relies on, so that the checksums of a production with a build without OpenMP (e.g. MPI) only match if
#   it is false
# - the checksum in the header of the grid files includes the beam setup verbatim, e.g. the path of the circe2 file, which
#   generally differs between sites. Only this check is disabled: those of the process, model and phase space are kept
DEFAULT_IMPORTED_GRID_SETTINGS = '''?omega_openmp = false
?check_grid_file = false
'''

# layout of the output directory of WhizardSteeringFileConstructor
MANIFEST_NAME = 'manifest.json'
SHARED_DIR = 'shared'
INTEGRATION_DIR = 'integration'
GENERATION_DIR = 'generation'

SindarinMode = Literal['integration', 'generation']

def whizard_output_basename(properties: dict) -> str:
    """Basename of the sindarin file, working directory and .slcio file of one Whizard run: the
    format string OUTPUT_NAME (WhizardOption.output_name, default DEFAULT_OUTPUT_NAME) filled with
    the properties of the run. COM_ENERGY is given as integer if it is one."""
    basename = format_run_properties(properties.get('OUTPUT_NAME', DEFAULT_OUTPUT_NAME), properties, 'output_name')

    if osp.sep in basename:
        raise ValueError(f'No path separator allowed in the output name: <{basename}>')

    return basename

def format_run_properties(fmt:str, properties:dict, option:str)->str:
    """fmt filled with the properties of a Whizard run; COM_ENERGY is given as integer if it is one. Also provides
    WHIZARD_VERSION_TAG, the Whizard version with underscores as in the names of the ILC productions
    (Gwhizard-3_1_5); not a property of the run, so it is neither a placeholder of the sindarin files nor
    part of the fingerprint of the integration"""
    com_energy = float(properties['COM_ENERGY'])
    fields = {'WHIZARD_VERSION_TAG': str(properties['WHIZARD_VERSION']).replace('.', '_'), **properties,
              'COM_ENERGY': int(com_energy) if com_energy.is_integer() else com_energy}

    try:
        return fmt.format(**fields)
    except KeyError as e:
        raise KeyError(f'{option} <{fmt}> uses {e}, which is neither a property of the Whizard run nor in kwargs') from None

def imported_grids_dir(properties:dict)->str|None:
    """Directory of the integration the run imports (WhizardOption.import_grids), environment variables not expanded"""
    return format_run_properties(properties['IMPORT_GRIDS'], properties, 'import_grids') if 'IMPORT_GRIDS' in properties else None

def with_imported_grid_settings(sindarin:str, import_dir:str|None, settings:str)->str:
    """sindarin with the settings at its top if the run imports the integration in import_dir"""
    if import_dir is None:
        return sindarin

    return '\n'.join([f'! integration imported from {import_dir}', *settings.splitlines(), sindarin])

def whizard_runs(sqrt_s:float, whizard_options:list[WhizardOption], whizard_version:str,
                 beam_spectrum:BeamSpectrum|None=None)->list[dict]:
    """The properties of all Whizard runs (one per process, beam configuration and iteration) of the given
    WhizardOptions. In the sindarin template, each $<PROP> is replaced by the value of the property.

    The beam configurations are the POLARIZATION_KEYs of iters_per_polarization (default: the four polarized e+e- ones,
    one iteration each), e.g. eL.pB for an electron colliding with a beamstrahlung photon; see utils.beams for the
    beam properties (BEAMS, BEAM_SF, CIRCE2_FILE, ...) and beam_spectrum, the beam spectrum of all runs (that of the
    AnalysisConfiguration, see WhizardSteeringFileConstructor.whizard_option_branches)."""
    runs = []

    for whizard_option in whizard_options:
        if 'template_dir' in whizard_option:
            raise ValueError(f'WhizardOption <{whizard_option["process_name"]}>: template_dir was replaced by '
                             'AnalysisConfiguration.whizard_template_dir, one template directory for all runs')
        if 'nevents' in whizard_option and whizard_option['nevents'] is None:
            raise ValueError(f'WhizardOption <{whizard_option["process_name"]}>: nevents is None; give the number of '
                             f'events per run, or leave nevents out for the default of {DEFAULT_NEVENTS}')

        # None is still accepted for a missing iters_per_polarization
        iters_per_polarization = whizard_option.get('iters_per_polarization')

        first_index = whizard_option.get('first_output_index', 0)

        # the default keys first, in their order, then the other keys of the option
        pol_keys = list(DEFAULT_POLARIZATION_KEYS)
        if iters_per_polarization is not None:
            pol_keys += [key for key in iters_per_polarization if key not in pol_keys]

        for pol_key in pol_keys:
            niters = 1 if iters_per_polarization is None else iters_per_polarization.get(pol_key, 0)
            if not niters:
                continue

            try:
                beam = beam_properties(pol_key, beam_spectrum)
            except ValueError as e:
                raise ValueError(f'WhizardOption <{whizard_option["process_name"]}>: {e}') from None

            for output_index in range(first_index, first_index + niters):
                properties = {
                    'COM_ENERGY': sqrt_s,
                    'WHIZARD_VERSION': whizard_version,
                    'POLARIZATION_KEY': pol_key,
                    **beam,
                    'PROCESS_NAME': whizard_option['process_name'],
                    'PROCESS_DEFINITION': whizard_option.get('process_definition', ''),
                    'SINDARIN_FILE': whizard_option['sindarin_file'],
                    'OUTPUT_INDEX': output_index,
                    'NEVENTS': whizard_option.get('nevents', DEFAULT_NEVENTS),
                    
                    # seed of the integration
                    'SEED': whizard_option.get('integration_seed', DEFAULT_INTEGRATION_SEED)
                }

                kwargs = whizard_option.get('kwargs', {})
                builtin = sorted(key for key in kwargs if key in properties or key in RESERVED_PROPERTIES)
                if builtin:
                    hint = '; set the seed of the integration with integration_seed' if 'SEED' in builtin else ''
                    raise ValueError(f'WhizardOption <{whizard_option["process_name"]}>: kwargs may only add properties, '
                                     f'but sets {", ".join(builtin)}, set by the Whizard tasks{hint}')

                for key, value in kwargs.items():
                    properties[key] = value if isinstance(value, str) else str(value)

                # not a placeholder of the sindarin file: $OUTPUT_NAME is replaced by the basename
                if 'output_name' in whizard_option:
                    properties['OUTPUT_NAME'] = whizard_option['output_name']
                # neither a placeholder: see imported_grids_dir
                if 'import_grids' in whizard_option:
                    properties['IMPORT_GRIDS'] = whizard_option['import_grids']

                runs.append(properties)

    return runs

def seed_offset(integration_key:str)->int:
    """Offset of the event generation seeds of an integration, derived from its key (process, polarization and Whizard
    version), so that the processes and polarizations start at different seeds"""
    return int(hashlib.sha256(integration_key.encode()).hexdigest(), 16) % N_GENERATION_SEEDS

def generation_seed(integration_key:str, output_index:int, offset:int|None=None)->int:
    """Seed of the event generation with the given OUTPUT_INDEX. Unique among the runs sharing an integration and
    reproducible, i.e. a run which is repeated yields the same events, also from another tag. The offset defaults to
    seed_offset(integration_key)."""
    if not 0 <= output_index < MAX_GENERATIONS_PER_INTEGRATION:
        raise ValueError(f'OUTPUT_INDEX {output_index} of integration <{integration_key}> is not in [0, {MAX_GENERATIONS_PER_INTEGRATION}): '
                         'Whizard has no more independent seeds; use more events per run')

    if offset is None:
        offset = seed_offset(integration_key)

    return 1 + (offset + output_index*GENERATION_SEED_STRIDE) % N_GENERATION_SEEDS

def select_marked_lines(template:str, mode:SindarinMode)->str:
    """The template with only those INTEGRATE_ONLY or SIMULATE_ONLY lines which belong to mode, without the markers"""
    keep = INTEGRATE_ONLY if mode == 'integration' else SIMULATE_ONLY
    found:set[str] = set()
    lines = []

    for line in template.split('\n'):
        match = MARKER_LINE.match(line)

        if match is not None:
            indent, marker, statement = match.groups()
            found.add(marker)

            if marker == keep:
                lines.append(indent + statement)
        elif MARKER.search(line) and not COMMENT_LINE.match(line):
            raise ValueError(f'${INTEGRATE_ONLY} and ${SIMULATE_ONLY} must start a line: <{line.strip()}>')
        else:
            lines.append(line)

    for marker in (INTEGRATE_ONLY, SIMULATE_ONLY):
        if marker not in found:
            raise ValueError(f'The sindarin template contains no line starting with ${marker}; the lines only needed for the '
                             f'integration must start with ${INTEGRATE_ONLY}, those only needed for the event generation with ${SIMULATE_ONLY}')

    return '\n'.join(lines)

def replace_placeholders(sindarin:str, values:dict)->str:
    """Replaces each $<PROP> by values[<PROP>]. Other names starting with $, i.e. the string variables of sindarin
    (e.g. $sample), are kept. Placeholders inside of values are replaced, too (e.g. in PROCESS_DEFINITION).

    The name of a placeholder extends as far as letters, digits and underscores follow (see PLACEHOLDER): in
    "$PROCESS_NAME_lib", $PROCESS_NAME is not replaced, as the placeholder is PROCESS_NAME_lib. A property can therefore
    not be followed directly by such a character; concatenate sindarin strings instead, e.g. "$PROCESS_NAME" & "_lib".
    A placeholder which is no property stays in the file, so that Whizard fails on it."""
    def value(match:re.Match)->str:
        return str(values.get(match.group(1), match.group(0)))

    return PLACEHOLDER.sub(value, PLACEHOLDER.sub(value, sindarin))

def set_seed(sindarin:str, seed:int|str, before:re.Match, mode:SindarinMode)->str:
    """Inserts the seed before the given statement if sindarin does not set a seed. Fails if it sets another one."""
    seeds = SEED_STATEMENT.findall(sindarin)

    if any(s != str(seed) for s in seeds):
        raise ValueError(f'The {mode} file sets the seed {", ".join(seeds)} instead of {seed}; remove the line or write `seed = $SEED`')
    if seeds:
        return sindarin

    return f'{sindarin[:before.start()]}seed = {seed}\n{sindarin[before.start():]}'

def render_integration(template:str, properties:dict)->str:
    """Renders the integration file of the sindarin template of a Whizard run (see INTEGRATE_ONLY). Each $<PROP> is
    replaced by the value of the property, except for the GENERATION_ONLY_PROPERTIES, which may not be used. The
    file must contain an integrate and no simulate statement. The seed is $SEED; unless the template sets it,
    `seed = $SEED` is inserted before the first integrate statement.

    The check for GENERATION_ONLY_PROPERTIES is done on the whole rendered file, comments included: a comment like
    `! n_events = $NEVENTS` is rejected, too. Comments are deliberately not parsed; start such a line with
    $SIMULATE_ONLY or remove the $."""
    seed = properties.get('SEED', DEFAULT_INTEGRATION_SEED)
    values = { key: value for key, value in properties.items() if key not in GENERATION_ONLY_PROPERTIES }
    sindarin = replace_placeholders(select_marked_lines(template, 'integration'), { **values, 'SEED': seed })

    left = [f'${prop}' for prop in GENERATION_ONLY_PROPERTIES if re.search(rf'\${prop}\b', sindarin)]
    if left:
        raise ValueError(f'{", ".join(left)} may not be used in the integration, not even in comments; start the lines '
                         f'using them with ${SIMULATE_ONLY}')

    integrate = INTEGRATE_STATEMENT.search(sindarin)
    if integrate is None:
        raise ValueError(f'The integration file contains no integrate statement; add a line `${INTEGRATE_ONLY} integrate ( $PROCESS_NAME )`')
    if SIMULATE_STATEMENT.search(sindarin):
        raise ValueError(f'The integration file contains a simulate statement; start its line with ${SIMULATE_ONLY}')

    return set_seed(sindarin, seed, integrate, 'integration')

def render_generation(template:str, properties:dict, basename:str, seed:int)->str:
    """Renders the event generation file of the sindarin template of a Whizard run (see SIMULATE_ONLY). Each $<PROP> is
    replaced by the value of the property, $OUTPUT_NAME by basename and $SEED by seed (see generation_seed). The file
    must contain a simulate statement. Unless the template sets it, `seed = $SEED` is inserted before the first simulate
    statement; another seed is not allowed, as all runs of one process and polarization would produce the same events."""
    sindarin = replace_placeholders(select_marked_lines(template, 'generation'), { **properties, 'OUTPUT_NAME': basename, 'SEED': seed })

    simulate = SIMULATE_STATEMENT.search(sindarin)
    if simulate is None:
        raise ValueError(f'The event generation file contains no simulate statement; add a line `${SIMULATE_ONLY} simulate ( $PROCESS_NAME )`')

    return set_seed(sindarin, seed, simulate, 'generation')

def template_entries(template_dir:str)->list[str]:
    """Entries of template_dir which are copied to each Whizard run: all but the .sin files"""
    return sorted(entry for entry in os.listdir(template_dir) if not entry.lower().endswith('.sin'))

def copy_entries(src_dir:str, dst_dir:str, entries:Iterable[str]):
    for entry in entries:
        src, dst = osp.join(src_dir, entry), osp.join(dst_dir, entry)
        if osp.isdir(src):
            shutil.copytree(src, dst, dirs_exist_ok=True)
        else:
            shutil.copy2(src, dst)

def template_digest(template_dir:str)->str:
    """sha256 of the names and contents of the files copied from template_dir (see template_entries),
    e.g. the beam spectra Whizard reads"""
    h = hashlib.sha256()

    for entry in template_entries(template_dir):
        path = osp.join(template_dir, entry)
        files = [path] if not osp.isdir(path) else sorted(osp.join(root, name) for root, _, names in os.walk(path) for name in names)

        for file in files:
            h.update(osp.relpath(file, template_dir).encode() + b'\0')
            with open(file, 'rb') as f:
                h.update(hashlib.sha256(f.read()).digest())

    return h.hexdigest()

def integration_key(properties:dict)->str:
    """Name of the integration of a Whizard run: process, polarization and Whizard version (separated by -, as the
    latter two contain dots). All runs of a configuration with the same name share one integration, so their
    integration files must not differ (see integration_fingerprint); runs only differing in their event generation
    (e.g. OUTPUT_INDEX, NEVENTS) do."""
    return f'{properties["PROCESS_NAME"]}-{properties["POLARIZATION_KEY"]}-{properties["WHIZARD_VERSION"]}'

def integration_fingerprint(integration_sindarin:str, files_digest:str, whizard_version:str, import_dir:str|None)->str:
    """Detects changes of an integration (see FINGERPRINT_FILE): a hash of the rendered integration file, the files of the
    template directory (files_digest, see template_digest), the Whizard version and the directory of the imported
    integration. Blank lines, lines only holding a comment and trailing whitespace of the integration file are left out,
    as they cannot change the integration; comments at the end of a statement count."""
    statements = [line.rstrip() for line in integration_sindarin.split('\n') if line.strip() and not COMMENT_LINE.match(line)]

    h = hashlib.sha256()
    for part in (whizard_version, files_digest, import_dir or '', '\n'.join(statements)):
        h.update(part.encode() + b'\0')

    return h.hexdigest()[:12]

def identity(sindarin:str)->str:
    return sindarin

def write_steering_files(runs:Iterable[dict], template_dir:str, out_dir:str, imported_grid_settings:str,
                         pre_hook:Callable[[str], str]=identity, post_hook:Callable[[str], str]=identity,
                         seed_offsets:dict[str, int]|None=None)->dict:
    """Writes the steering files of all Whizard runs, rendered from the SINDARIN_FILE templates in template_dir, to out_dir
    and returns the manifest, which is written last to out_dir/manifest.json:

        out_dir/
            manifest.json
            shared/                   all files of the template directory but the .sin files
            integration/<key>.sin     one per integration_key, i.e. per process, polarization and Whizard version
            generation/<basename>.sin one per run

        {
            "integrations": { <key>: { "sindarin": "integration/<key>.sin", "process_name", "polarization_key", "whizard_version",
                                       "import_grids" (directory of the imported integration, or None),
                                       "fingerprint" (see integration_fingerprint), "seed_offset" (see generation_seed),
                                       "lumi_ratio" (factor of the cross-section, see utils.beams) } },
            "generations": { <basename>: { "sindarin": "generation/<basename>.sin", "integration": <key>, "nevents", "seed" } }
        }

    pre_hook is applied to the template, post_hook to each rendered file (integration and event generation).
    imported_grid_settings are added at the top of both files of runs importing an integration (IMPORT_GRIDS).
    seed_offsets sets the offset of the event generation seeds for some integration keys (default: seed_offset)."""
    template_dir = osp.expandvars(template_dir)
    seed_offsets = seed_offsets or {}

    for sub_dir in (SHARED_DIR, INTEGRATION_DIR, GENERATION_DIR):
        os.makedirs(osp.join(out_dir, sub_dir))

    copy_entries(template_dir, osp.join(out_dir, SHARED_DIR), template_entries(template_dir))
    files_digest = template_digest(template_dir)

    manifest:dict[str, dict] = { 'integrations': {}, 'generations': {} }
    templates:dict[str, str] = {}
    seeds:dict[tuple[str, int], str] = {}
    first_runs:dict[str, str] = {}

    for properties in runs:
        sindarin_file = properties['SINDARIN_FILE']
        if sindarin_file not in templates:
            with open(osp.join(template_dir, sindarin_file), 'r') as f:
                templates[sindarin_file] = pre_hook(f.read())
        template = templates[sindarin_file]

        basename = whizard_output_basename(properties)
        if basename in manifest['generations']:
            raise ValueError(f'Several Whizard runs have the output name <{basename}>; output_name must '
                             'tell apart process, polarization (POLARIZATION_KEY) and iteration (OUTPUT_INDEX)')

        import_dir = imported_grids_dir(properties)
        integration = post_hook(with_imported_grid_settings(render_integration(template, properties), import_dir, imported_grid_settings))
        check_initial_state(integration, str(properties['PROCESS_NAME']), str(properties['POLARIZATION_KEY']))
        key = integration_key(properties)
        fingerprint = integration_fingerprint(integration, files_digest, str(properties['WHIZARD_VERSION']), import_dir)

        if key not in manifest['integrations']:
            with open(osp.join(out_dir, INTEGRATION_DIR, f'{key}.sin'), 'w') as f:
                f.write(integration)

            manifest['integrations'][key] = {
                'sindarin': f'{INTEGRATION_DIR}/{key}.sin',
                'process_name': properties['PROCESS_NAME'],
                'polarization_key': properties['POLARIZATION_KEY'],
                'whizard_version': properties['WHIZARD_VERSION'],
                'import_grids': import_dir,
                'fingerprint': fingerprint,
                'seed_offset': int(seed_offsets.get(key, seed_offset(key))) % N_GENERATION_SEEDS,
                # factor converting Whizard's cross-section to the e+e- luminosity (real photons, see utils.beams);
                # missing in manifests written before, where it is 1
                'lumi_ratio': float(properties.get('LUMI_RATIO', 1.))
            }
            first_runs[key] = basename
        elif manifest['integrations'][key]['fingerprint'] != fingerprint:
            raise ValueError(f'<{basename}> and <{first_runs[key]}> share the integration <{key}> (process, polarization and '
                             'Whizard version), but their integration files differ; give the processes different names')

        seed = generation_seed(key, int(properties['OUTPUT_INDEX']), manifest['integrations'][key]['seed_offset'])
        if (key, seed) in seeds:
            raise ValueError(f'<{basename}> and <{seeds[(key, seed)]}> have the same integration and OUTPUT_INDEX, thus the same '
                             'seed, and would produce the same events; set first_output_index of one of the WhizardOptions')
        seeds[(key, seed)] = basename

        generation = post_hook(with_imported_grid_settings(render_generation(template, properties, basename, seed), import_dir,
                                                           imported_grid_settings))

        with open(osp.join(out_dir, GENERATION_DIR, f'{basename}.sin'), 'w') as f:
            f.write(generation)

        manifest['generations'][basename] = {
            'sindarin': f'{GENERATION_DIR}/{basename}.sin',
            'integration': key,
            'nevents': int(properties['NEVENTS']),
            'seed': seed
        }

    with open(osp.join(out_dir, MANIFEST_NAME), 'w') as f:
        json.dump(manifest, f, indent=2, sort_keys=True)

    return manifest

@functools.lru_cache(maxsize=8)
def _read_manifest(path:str, mtime_ns:int)->dict:
    with open(path, 'r') as f:
        return json.load(f)

def read_manifest(runcard_dir:str)->dict:
    """The manifest of write_steering_files; cached, as it is needed for each branch. Must not be modified."""
    path = osp.join(runcard_dir, MANIFEST_NAME)

    return _read_manifest(path, os.stat(path).st_mtime_ns)

def integration_keys(manifest:dict)->list[str]:
    """The integrations in the order of the branches of WhizardIntegration"""
    return sorted(manifest['integrations'])

def generation_basenames(manifest:dict)->list[str]:
    """The Whizard runs in the order of the branches of WhizardEventGeneration"""
    return sorted(manifest['generations'])

def file_digests(directory:str, entries:Iterable[str])->dict[str, str]:
    """sha256 of each of the given files in directory which exists"""
    digests = {}
    for entry in entries:
        path = osp.join(directory, entry)
        if osp.isfile(path):
            with open(path, 'rb') as f:
                digests[entry] = hashlib.sha256(f.read()).hexdigest()

    return digests

def grid_files(directory:str)->dict[str, str]:
    """sha256 of each integration grid file in directory"""
    return file_digests(directory, (entry for entry in os.listdir(directory) if GRID_FILE.search(entry)))

class WhizardReintegrationError(Exception):
    """Whizard did not use the grids of WhizardIntegration in the event generation, but integrated again"""

# variables passed on to the clean environment of a whizard_setup (see WhizardEnvironment), if they are set
WHIZARD_SETUP_KEEP_VARIABLES = ('HOME', 'USER', 'LOGNAME', 'TMPDIR', 'KRB5CCNAME', '_CONDOR_SCRATCH_DIR')

def whizard_shell(command:str, setup:str|None)->str:
    """Bash command running command after setup in a clean environment, or command itself if there is no setup"""
    if not setup:
        return command

    keep = ' '.join(f'${{{name}+"{name}=${name}"}}' for name in WHIZARD_SETUP_KEEP_VARIABLES)

    return f'env -i {keep} PATH=/usr/bin:/bin /bin/bash -c {shlex.quote(f"{setup} >/dev/null && {command}")}'

def whizard_version(setup:str|None=None)->str:
    # e.g. `WHIZARD 3.1.4`, followed by the copyright
    return subprocess.check_output(['/bin/bash', '-c', whizard_shell('whizard --version', setup)], text=True).split()[1]

class WhizardEnvironment:
    """Mixin of all Whizard tasks, defining the software stack Whizard runs with. By default, this is the environment
    law runs in. With whizard_setup, set through task_kwargs, each Whizard call instead runs in a clean environment
    (env -i) after this setup command, e.g. to use the Whizard version of an existing production:

        task_kwargs = { 'WhizardEnvironment': { 'whizard_setup': 'source /cvmfs/sw.hsf.org/key4hep/setup.sh -r 2026-04-08' } }

    The environment must be clean, since the key4hep setup refuses to run in an environment it already set up. Set it for
    WhizardEnvironment, i.e. for all Whizard tasks: the version is part of the output names and of the integration key,
    and the event generation must use the version of its integration (checked by WhizardBaseTask)."""

    whizard_setup:str|None = None

    def whizard_shell(self, command:str)->str:
        return whizard_shell(command, task_setting(cast(law.Task, self), 'whizard_setup'))

    def whizard_version(self)->str:
        return whizard_version(task_setting(cast(law.Task, self), 'whizard_setup'))

class WhizardSteeringFileConstructor(WhizardEnvironment, BaseTask):
    """Writes the sindarin steering files of all Whizard runs of the tag (see write_steering_files): one integration
    file per process, polarization and Whizard version, one event generation file per run, the other files of the
    template directory (see whizard_template_dir) and the manifest, over which WhizardIntegration and
    WhizardEventGeneration branch. Not a workflow."""

    # added at the top of both steering files of runs importing the integration of an existing production
    # (WhizardOption.import_grids), thus part of the fingerprint of the integration. Settings specific to the
    # production are set through task_kwargs, e.g. without ?omega_openmp = false for an OpenMP build of Whizard:
    #
    #     task_kwargs = { 'WhizardSteeringFileConstructor': { 'imported_grid_settings': '?check_grid_file = false\n' } }
    imported_grid_settings:str = DEFAULT_IMPORTED_GRID_SETTINGS

    # offset of the event generation seeds per integration key, for events generated with other seeds than those derived
    # from the key (see generation_seed). Set through task_kwargs:
    #
    #     task_kwargs = { 'WhizardSteeringFileConstructor': { 'generation_seed_offsets': { 'e2e2h-eL.pR-3.1.5': 1234 } } }
    generation_seed_offsets:dict[str, int] = {}

    def whizard_template_dir(self)->str:
        """Directory of the sindarin templates (WhizardOption.sindarin_file) and the files they need, e.g. beam spectra:
        whizard_template_dir of the AnalysisConfiguration of the tag, with environment variables expanded. There is no
        default: the templates of hep_workflows (resources/whizard_template) are examples, which a configuration must
        choose explicitly. Override it to define the runs without an AnalysisConfiguration."""
        tag = str(self.tag)
        template_dir = configurations.get(tag).whizard_template_dir if configurations.has(tag) else None

        if template_dir is None:
            raise ValueError(f'No Whizard template directory for tag <{tag}>: set whizard_template_dir of its AnalysisConfiguration '
                             f'(or override {type(self).__name__}.whizard_template_dir), e.g. to a copy of the examples in '
                             'hep_workflows/resources/whizard_template')

        return osp.expandvars(template_dir)

    def whizard_option_branches(self) -> dict[int, dict]:
        """The properties of all Whizard runs (see whizard_runs), by default of the whizard_options and sqrt_s of the
        AnalysisConfiguration of the tag, with its beam_spectrum. Override it to define the runs without an AnalysisConfiguration; the
        Whizard tasks then use the subclass through WhizardBaseTask.steering_files_task (see configs/test_e550_bbbb.py)"""
        config = configurations.get(str(self.tag))
        assert(config.whizard_options is not None and len(config.whizard_options))

        return dict(enumerate(whizard_runs(config.sqrt_s, config.whizard_options, self.whizard_version(),
                                           getattr(config, 'beam_spectrum', None))))

    def outputBasename(self, properties: dict) -> str:
        return whizard_output_basename(properties)

    def output(self):
        # the manifest is written last; the steering files are in its directory (see runcard_dir)
        return self.local_target(MANIFEST_NAME)

    def runcard_dir(self) -> str:
        return cast(law.LocalDirectoryTarget, self.output().parent).path

    def sindarin_pre_hook(self, sindarin:str)->str:
        """Hook to modify the sindarin template before rendering the integration and
        event generation files, i.e. before replacing the $<PROP> placeholders with their values."""

        return sindarin

    def sindarin_post_hook(self, sindarin:str)->str:
        """Hook to modify each rendered sindarin file (integration and event generation) before
        writing it to disk, i.e. after replacing the $<PROP> placeholders with their values. Changes
        before the integrate/simulate statement must be the same in both, or the integration is not used."""

        return sindarin

    def run(self):
        output_dir = self.runcard_dir()
        os.makedirs(osp.dirname(output_dir), exist_ok=True)

        # write into a sibling temp directory and only move it into place once everything has succeeded
        tmp_dir = f'{output_dir}.tmp'
        if osp.exists(tmp_dir):
            shutil.rmtree(tmp_dir)

        try:
            write_steering_files(self.whizard_option_branches().values(), self.whizard_template_dir(), tmp_dir,
                                 task_setting(self, 'imported_grid_settings'),
                                 self.sindarin_pre_hook, self.sindarin_post_hook,
                                 task_setting(self, 'generation_seed_offsets'))
        except BaseException:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            raise

        if osp.exists(output_dir):
            shutil.rmtree(output_dir)
        os.rename(tmp_dir, output_dir)

class WhizardBaseTask(WhizardEnvironment, ShellTask, BaseWorkflowTask, HTCondorWorkflow, law.LocalWorkflow):
    """Common base of WhizardIntegration and WhizardEventGeneration, which branch over the manifest of
    steering_files_task. Their resources (see BaseWorkflowTask) are set through task_kwargs, for both
    ('WhizardBaseTask') or one of them:

        task_kwargs = { 'WhizardEventGeneration': { 'request_memory_mb': 5000 } }

    For the Whizard version, see WhizardEnvironment."""

    # also the number of OpenMP threads of Whizard, which otherwise uses all cores of the node. OpenMP
    # parallelizes the integration of processes with many flavor combinations or helicities
    request_cpus:int|None = 1

    # the task writing the steering files this task branches over. A subclass of WhizardSteeringFileConstructor
    # defining its own runs is set here, in a subclass of WhizardIntegration (see configs/test_e550_bbbb.py)
    steering_files_task:type[WhizardSteeringFileConstructor] = WhizardSteeringFileConstructor

    def workflow_requires(self):
        reqs = super().workflow_requires()
        reqs['steering_files'] = self.steering_files_task.req(self)

        return reqs

    def runcard_dir(self)->str:
        return self.steering_files_task.req(self).runcard_dir()

    def manifest(self)->dict:
        return read_manifest(self.runcard_dir())

    def outputBasename(self)->str:
        return cast(str, self.branch_data)

    def integration_key(self)->str:
        raise NotImplementedError

    def reintegration_handler(self, grids_dir:str)->Callable[[str], None]:
        """Line handler failing as soon as Whizard integrates again instead of using the integration in grids_dir"""
        def handler(line:str):
            if any(message in line for message in REINTEGRATION_MESSAGES):
                raise WhizardReintegrationError(f'Whizard integrates again (<{line.strip()}>) instead of using the integration '
                                                f'{grids_dir}; the parts of the integration and event generation files '
                                                'before their integrate/simulate statements must describe the same setup')

        return handler

    @staticmethod
    def check_unchanged(reference:dict[str, str], used:dict[str, str], directory:str, source:str):
        """Fails unless the files used in directory are those of reference, copied from source (both name: sha256):
        none of them may be changed, removed or added"""
        changed = sorted(name for name in reference.keys() | used.keys() if reference.get(name) != used.get(name))
        if changed:
            raise WhizardReintegrationError(f'Whizard changed, removed or added {", ".join(changed)} in {directory} '
                                            f'instead of using those of {source}')

    def whizard_command(self, sindarin_file:str)->str:
        # the integration key includes the version, so the setup must give the version the manifest was written with
        expected = self.manifest()['integrations'][self.integration_key()]['whizard_version']
        if (version := self.whizard_version()) != expected:
            raise Exception(f'The setup of {type(self).__name__} gives Whizard {version}, but the steering files were '
                            f'written for {expected}: set whizard_setup for WhizardEnvironment, i.e. all Whizard tasks')

        whizard = self.whizard_shell(f'export OMP_NUM_THREADS={self.resource("request_cpus") or 1} && whizard "{sindarin_file}"')

        return f'echo "Starting {type(self).__name__} at $(date)" && {whizard} && echo "Finished {type(self).__name__} at $(date)"'

class WhizardIntegration(WhizardBaseTask):
    """One branch per integration of the manifest, i.e. per process, polarization and Whizard version. A branch
    integrates in the directory <key>/ (process library, phase space configuration, grids), which
    WhizardEventGeneration copies, so that Whizard does not integrate again.

    The output is the FINGERPRINT_FILE in this directory, written last: once the fingerprint of the integration
    changes (see integration_fingerprint), the integration is done again. Events generated before are kept.

    With WhizardOption.import_grids, the grids and phase space configurations of an existing production are copied
    instead and Whizard only builds the process library; the branch fails if Whizard integrates again or changes them.
    """

    def requires(self):
        return self.steering_files_task.req(self)

    @law.dynamic_workflow_condition
    def workflow_condition(self):
        return self.steering_files_task.req(self).output().exists()

    @workflow_condition.create_branch_map
    def create_branch_map(self) -> dict[int, str]:
        return dict(enumerate(integration_keys(self.manifest())))

    @workflow_condition.output
    def output(self):
        fingerprint = self.manifest()['integrations'][self.integration_key()]['fingerprint']

        return self.local_target(f'{self.outputBasename()}/{FINGERPRINT_FILE.format(fingerprint)}')

    def output_dir(self) -> str:
        """Directory of the integration"""
        return osp.dirname(self.output().path)

    def work_dir(self) -> str:
        # the integration runs here and is moved to the output directory once it succeeded
        return f'{self.output_dir()}.tmp'

    def integration_key(self)->str:
        return self.outputBasename()

    def import_dir(self)->str|None:
        """Directory of the imported integration (environment variables expanded), or None"""
        import_dir = self.manifest()['integrations'][self.integration_key()].get('import_grids')

        return None if import_dir is None else osp.expandvars(import_dir)

    def imported_entries(self)->list[str]:
        """Files of the imported integration copied to the working directory: grids and phase space configurations"""
        import_dir = cast(str, self.import_dir())
        entries = sorted(entry for entry in os.listdir(import_dir) if GRID_FILE.search(entry) or entry.endswith('.phs'))

        if not any(GRID_FILE.search(entry) for entry in entries):
            raise FileNotFoundError(f'No integration grids (*.vg, *.vgx, *.vg2) in {import_dir}, the integration to import')

        return entries

    def output_line_handler(self):
        # without import, Whizard creates new grids
        import_dir = self.import_dir()

        return None if import_dir is None else self.reintegration_handler(import_dir)

    def build_command(self, **kwargs):
        runcard_dir = self.runcard_dir()
        key = self.integration_key()
        entry = self.manifest()['integrations'][key]
        work_dir = self.work_dir()

        copy_entries(osp.join(runcard_dir, SHARED_DIR), work_dir, os.listdir(osp.join(runcard_dir, SHARED_DIR)))
        shutil.copy2(osp.join(runcard_dir, entry['sindarin']), osp.join(work_dir, f'{key}.sin'))

        if (import_dir := self.import_dir()) is not None:
            copy_entries(import_dir, work_dir, self.imported_entries())

        return self.whizard_command(f'{key}.sin')

    def run(self, **kwargs):
        work_dir = self.work_dir()
        if osp.exists(work_dir):
            shutil.rmtree(work_dir)

        ShellTask.run(self, cwd=work_dir, keep_cwd=True, **kwargs)

        if not grid_files(work_dir):
            raise Exception(f'Whizard wrote no integration grids in {work_dir}')

        # backstop for changes the output does not tell about
        if (import_dir := self.import_dir()) is not None:
            entries = self.imported_entries()
            self.check_unchanged(file_digests(import_dir, entries), file_digests(work_dir, entries), work_dir, import_dir)

        with open(osp.join(work_dir, osp.basename(self.output().path)), 'w') as f:
            json.dump(self.manifest()['integrations'][self.integration_key()], f, indent=2, sort_keys=True)

        output_dir = self.output_dir()
        if osp.exists(output_dir):
            shutil.rmtree(output_dir)
        os.rename(work_dir, output_dir)

class WhizardEventGeneration(WhizardBaseTask):
    """One branch per Whizard run of the manifest: generates its events with the integration of its process and
    polarization (integration_task). Fails if Whizard integrates again (WhizardReintegrationError). The copy of the
    integration is removed from the working directory afterwards."""

    # the integrations this task uses; a subclass of WhizardIntegration with another steering_files_task is set here
    integration_task:type[WhizardIntegration] = WhizardIntegration

    @property
    def steering_files_task(self)->type[WhizardSteeringFileConstructor]:  # type: ignore[override]
        """Always that of integration_task: the event generation must use the steering files of its integrations"""
        return self.integration_task.steering_files_task

    def workflow_requires(self):
        reqs = super().workflow_requires()
        # WhizardIntegration has fewer branches: do not pass on branches etc.
        reqs['integration'] = self.integration_task.req_different_branching(self)

        return reqs

    def requires(self):
        return {
            'steering_files': self.steering_files_task.req(self),
            'integration': self.integration_task.req_different_branching(self, branch=self.integration_branch())
        }

    def integration_key(self)->str:
        return self.manifest()['generations'][self.outputBasename()]['integration']

    def integration_branch(self) -> int:
        return integration_keys(self.manifest()).index(self.integration_key())

    def integration_dir(self) -> str:
        # the output of WhizardIntegration is the fingerprint file in the directory of the integration
        return osp.dirname(cast(law.LocalFileTarget, self.input()['integration']).path)

    def integration_entries(self) -> list[str]:
        """Entries of the integration directory which the event generation needs: the process library, phase space
        configuration, grids and the files of the template directory, without the logs, steering and fingerprint file"""
        return sorted(entry for entry in os.listdir(self.integration_dir())
                      if not entry.endswith(('.sin', '.log')) and not FINGERPRINT_FILE_PATTERN.match(entry))

    @law.dynamic_workflow_condition
    def workflow_condition(self):
        return self.steering_files_task.req(self).output().exists()

    @workflow_condition.create_branch_map
    def create_branch_map(self) -> dict[int, str]:
        return dict(enumerate(generation_basenames(self.manifest())))

    @workflow_condition.output
    def output(self):
        return [
            self.local_target(f'{self.outputBasename()}.slcio'),
            self.local_directory_target(self.outputBasename())
        ]

    def build_command(self, **kwargs):
        _, output_dir = self.output()
        basename = self.outputBasename()
        sindarin = self.manifest()['generations'][basename]['sindarin']

        copy_entries(self.integration_dir(), output_dir.path, self.integration_entries())
        shutil.copy2(osp.join(self.runcard_dir(), sindarin), osp.join(output_dir.path, f'{basename}.sin'))

        return self.whizard_command(f'{basename}.sin')

    def output_line_handler(self):
        return self.reintegration_handler(self.integration_dir())

    def run(self, **kwargs):
        output_file, output_dir = self.output()

        # start from a clean working directory, without grids of an earlier attempt
        if output_file.exists():
            output_file.remove()
        if osp.exists(output_dir.path):
            shutil.rmtree(output_dir.path)
        BaseTask.touch_parent(output_file)
        output_dir.touch()

        ShellTask.run(self, cwd=output_dir.path, keep_cwd=True, **kwargs)

        # backstop for integrations the output does not tell about: the grids must be unchanged
        self.check_unchanged(grid_files(self.integration_dir()), grid_files(output_dir.path), output_dir.path, self.integration_dir())

        # the output file is created last: the task is only complete if everything succeeded
        samples = glob.glob(osp.join(glob.escape(output_dir.path), '*.slcio'))
        if len(samples) != 1:
            raise Exception(f'Expected exactly one .slcio file in {output_dir.path}, found {len(samples)} '
                            '(sample_split_* is not supported)')

        for entry in self.integration_entries():
            path = osp.join(output_dir.path, entry)
            if osp.isdir(path):
                shutil.rmtree(path)
            elif osp.exists(path):
                os.remove(path)

        shutil.move(samples[0], output_file.path)
