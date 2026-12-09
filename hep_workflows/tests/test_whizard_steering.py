"""Rendering of the Whizard steering files for integration and event generation (see tasks_generator)"""

import json
import re
from pathlib import Path

import pytest

from hep_workflows.configs.common import E250_ZH_WHIZARD_OPTIONS
from hep_workflows.tasks_generator import (DEFAULT_IMPORTED_GRID_SETTINGS, DEFAULT_INTEGRATION_SEED, DEFAULT_NEVENTS, GENERATION_SEED_STRIDE, MAX_GENERATIONS_PER_INTEGRATION, N_GENERATION_SEEDS,
                                           generation_basenames, generation_seed, integration_fingerprint, integration_keys,
                                           render_generation, render_integration, whizard_runs, whizard_shell,
                                           write_steering_files)

PACKAGE_DIR = Path(__file__).resolve().parents[1]
TEMPLATE_DIR = PACKAGE_DIR / 'resources' / 'whizard_template'
# the example templates, as the configurations name them (with $ANALYSIS_PATH, see the fixture analysis_path)
EXAMPLE_TEMPLATE_DIR = '$ANALYSIS_PATH/resources/whizard_template'

TEMPLATE = '''model = SM
#  seed = 1
$PROCESS_DEFINITION
beams_pol_density = @($BEAMPOL1),@($BEAMPOL2)
$INTEGRATE_ONLY seed = $SEED
$INTEGRATE_ONLY integrate ( $PROCESS_NAME )
$SIMULATE_ONLY n_events = $NEVENTS
$SIMULATE_ONLY $sample = "$OUTPUT_NAME"
$SIMULATE_ONLY simulate ( $PROCESS_NAME ) { ?polarized_events = true }
'''

RUN = { 'PROCESS_NAME': 'e2e2h', 'PROCESS_DEFINITION': '', 'BEAMPOL1': '-1', 'BEAMPOL2': '1',
        'NEVENTS': 100, 'OUTPUT_INDEX': 3, 'SEED': 42 }

SEED = re.compile(r'^\s*seed\s*=\s*(\S+)', re.MULTILINE)

def statements(sindarin:str)->list[str]:
    return [line.strip() for line in sindarin.splitlines() if line.strip() and not re.match(r'\s*[#!]', line)]

def test_render_integration():
    sindarin = render_integration(TEMPLATE, RUN)

    assert statements(sindarin) == ['model = SM', 'beams_pol_density = @(-1),@(1)', 'seed = 42', 'integrate ( e2e2h )']

def test_render_generation():
    sindarin = render_generation(TEMPLATE, RUN, 'sample.3', 7)

    assert statements(sindarin) == ['model = SM', 'beams_pol_density = @(-1),@(1)', 'n_events = 100', '$sample = "sample.3"', 'seed = 7',
                                    'simulate ( e2e2h ) { ?polarized_events = true }']

def test_both_files_share_everything_before_integrate_and_simulate():
    integration = render_integration(TEMPLATE, RUN)
    generation = render_generation(TEMPLATE, RUN, 'sample.3', 7)

    assert integration.split('\nseed = 42\n')[0] == generation.split('\nn_events = 100\n')[0]

def test_default_seed_is_inserted_before_integrate():
    template = TEMPLATE.replace('$INTEGRATE_ONLY seed = $SEED\n', '')
    sindarin = render_integration(template, { k: v for k, v in RUN.items() if k != 'SEED' })

    assert statements(sindarin)[-2:] == [f'seed = {DEFAULT_INTEGRATION_SEED}', 'integrate ( e2e2h )']

@pytest.mark.parametrize('template, mode, message', [
    # used by the integration, but differs between the runs of one process and polarization
    (TEMPLATE.replace('model = SM', 'model = SM\nint n = $OUTPUT_INDEX'), 'integration', r'\$OUTPUT_INDEX'),
    (TEMPLATE.replace('$SIMULATE_ONLY n_events', 'n_events'), 'integration', r'\$NEVENTS'),
    # all runs would generate the same events
    (TEMPLATE.replace('$INTEGRATE_ONLY seed = $SEED', 'seed = 1'), 'generation', 'sets the seed 1 instead of 7'),
    (TEMPLATE.replace('$SIMULATE_ONLY simulate', 'simulate'), 'integration', 'simulate statement'),
    (TEMPLATE.replace('$INTEGRATE_ONLY integrate', '$SIMULATE_ONLY integrate'), 'integration', 'no integrate statement'),
    (TEMPLATE.replace('$SIMULATE_ONLY', ''), 'generation', r'no line starting with \$SIMULATE_ONLY'),
    (TEMPLATE.replace('$SIMULATE_ONLY n_events', 'n_events = 1 $SIMULATE_ONLY'), 'generation', 'must start a line'),
])
def test_render_rejects(template, mode, message):
    with pytest.raises(ValueError, match=message):
        if mode == 'integration':
            render_integration(template, RUN)
        else:
            render_generation(template, RUN, 'sample.3', 7)

@pytest.mark.parametrize('sindarin_file', sorted(p.name for p in TEMPLATE_DIR.glob('*.sin')))
def test_templates_render(sindarin_file):
    template = (TEMPLATE_DIR / sindarin_file).read_text()

    assert 'integrate' in render_integration(template, RUN)
    assert 'simulate' in render_generation(template, RUN, 'sample.3', 7)

@pytest.fixture
def analysis_path(monkeypatch):
    monkeypatch.setenv('ANALYSIS_PATH', str(PACKAGE_DIR))

def test_runs_share_integrations(tmp_path, analysis_path):
    """3 iterations for each of 2 polarizations: 6 runs of the event generation, but only 2 integrations"""
    options = E250_ZH_WHIZARD_OPTIONS(nevents=10)
    options[0]['iters_per_polarization'] = { 'eL.pR': 3, 'eR.pL': 3 }
    runs = whizard_runs(250., options, '3.1.4')

    manifest = write_steering_files(runs, EXAMPLE_TEMPLATE_DIR, str(tmp_path / 'out'), DEFAULT_IMPORTED_GRID_SETTINGS)
    integrations, generations = manifest['integrations'], manifest['generations']

    assert len(generations) == 6 and len(generation_basenames(manifest)) == 6
    assert integration_keys(manifest) == ['e2e2h-eL.pR-3.1.4', 'e2e2h-eR.pL-3.1.4']
    assert { (i['process_name'], i['polarization_key']) for i in integrations.values() } == { ('e2e2h', 'eL.pR'), ('e2e2h', 'eR.pL') }

    for basename, generation in generations.items():
        integration = integrations[generation['integration']]
        assert f'.{integration["polarization_key"]}.' in basename

    # the manifest on disk and all the files it refers to
    out = tmp_path / 'out'
    assert json.loads((out / 'manifest.json').read_text()) == manifest
    for entry in [*integrations.values(), *generations.values()]:
        assert (out / entry['sindarin']).is_file()
    assert (out / 'shared' / '250_SetA_ee024.circe').is_file()
    assert not list((out / 'shared').glob('*.sin'))

    for entry in integrations.values():
        sindarin = (out / entry['sindarin']).read_text()
        assert f'\nseed = {DEFAULT_INTEGRATION_SEED}' in sindarin and 'simulate' not in sindarin

    for entry in generations.values():
        assert SEED.findall((out / entry['sindarin']).read_text()) == [str(entry['seed'])]

    # unique among the runs sharing an integration
    assert len({ (entry['integration'], entry['seed']) for entry in generations.values() }) == len(generations)

def test_runs_of_a_process_share_its_integration(tmp_path, analysis_path):
    base = E250_ZH_WHIZARD_OPTIONS(nevents=10)[0]
    # differs only in the event generation: shares the integrations of base
    other = { **base, 'nevents': 20, 'kwargs': { 'LABEL': 'x' }, 'first_output_index': 1,
              'output_name': 'other.{LABEL}.{POLARIZATION_KEY}.{OUTPUT_INDEX}' }

    manifest = write_steering_files(whizard_runs(250., [base, other], '3.1.4'), EXAMPLE_TEMPLATE_DIR, str(tmp_path / 'out'),
                                    DEFAULT_IMPORTED_GRID_SETTINGS)
    generations = manifest['generations']

    assert len(generations) == 4 and len(manifest['integrations']) == 2
    assert generations['other.x.eL.pR.1']['integration'] == generations['E250_TDR.Pe2e2h.Gwhizard-3.1.4.eL.pR.0']['integration']

    # another seed of the integration, but the same process, polarization and Whizard version
    seed1 = { **base, 'integration_seed': 1, 'output_name': 'seed1.{POLARIZATION_KEY}.{OUTPUT_INDEX}' }
    with pytest.raises(ValueError, match='integration files differ'):
        write_steering_files(whizard_runs(250., [base, seed1], '3.1.4'), EXAMPLE_TEMPLATE_DIR, str(tmp_path / 'seed1'),
                             DEFAULT_IMPORTED_GRID_SETTINGS)

    # comments do not matter: the integration file of the first run is used
    commented = write_steering_files(whizard_runs(250., [base, other], '3.1.4'), EXAMPLE_TEMPLATE_DIR, str(tmp_path / 'commented'),
                                     DEFAULT_IMPORTED_GRID_SETTINGS, post_hook=lambda sindarin: f'! a comment\n\n{sindarin}')
    assert commented['integrations'] == manifest['integrations']

def test_integration_fingerprint():
    sindarin = 'model = SM\nprocess p = e1, E1 => e2, E2\nintegrate ( p )\n'
    fingerprint = integration_fingerprint(sindarin, 'files', '3.1.5', None)

    # blank lines, comment lines and trailing whitespace do not count
    assert integration_fingerprint(f'# header\n\n  ! indented comment\n{sindarin.replace("SM", "SM  ")}\n', 'files', '3.1.5', None) == fingerprint

    # everything else does: statements, comments at the end of a statement, template files, Whizard version, imported integration
    assert len({ fingerprint,
                 integration_fingerprint(sindarin.replace('e2, E2', 'e3, E3'), 'files', '3.1.5', None),
                 integration_fingerprint(sindarin.replace('SM', 'SM ! comment'), 'files', '3.1.5', None),
                 integration_fingerprint(sindarin, 'other files', '3.1.5', None),
                 integration_fingerprint(sindarin, 'files', '3.1.4', None),
                 integration_fingerprint(sindarin, 'files', '3.1.5', '/grids') }) == 6

def test_template_dir_of_whizard_option_is_rejected():
    with pytest.raises(ValueError, match='whizard_template_dir'):
        whizard_runs(250., [{ **E250_ZH_WHIZARD_OPTIONS()[0], 'template_dir': '/somewhere' }], '3.1.4')  # type: ignore[typeddict-unknown-key]

def test_optional_keys_of_whizard_option():
    """Without iters_per_polarization one run per polarized e+e- key; without nevents DEFAULT_NEVENTS events per run;
    nevents=None is rejected"""
    runs = whizard_runs(250., [{ 'process_name': 'e2e2h', 'sindarin_file': 'whizard.base250.sin' }], '3.1.4')

    assert [r['POLARIZATION_KEY'] for r in runs] == ['eL.pL', 'eL.pR', 'eR.pL', 'eR.pR']
    assert all(r['NEVENTS'] == DEFAULT_NEVENTS and r['PROCESS_DEFINITION'] == '' for r in runs)

    with pytest.raises(ValueError, match='nevents is None'):
        whizard_runs(250., [{ **E250_ZH_WHIZARD_OPTIONS()[0], 'nevents': None }], '3.1.4')  # type: ignore[typeddict-item]

def test_integration_seed_and_kwargs():
    """integration_seed sets $SEED; kwargs adds properties, but may not overwrite those of the Whizard tasks"""
    base = E250_ZH_WHIZARD_OPTIONS()[0]

    assert all(r['SEED'] == DEFAULT_INTEGRATION_SEED for r in whizard_runs(250., [base], '3.1.4'))
    runs = whizard_runs(250., [{ **base, 'integration_seed': 1, 'kwargs': { 'LABEL': 'x', 'NUM_ID': 7 } }], '3.1.4')
    assert all(r['SEED'] == 1 and r['LABEL'] == 'x' and r['NUM_ID'] == '7' for r in runs)
    assert f'\nseed = 1\n' in render_integration((TEMPLATE_DIR / 'whizard.base250.sin').read_text(), runs[0])

    with pytest.raises(ValueError, match='sets SEED, .*integration_seed'):
        whizard_runs(250., [{ **base, 'kwargs': { 'SEED': 1 } }], '3.1.4')
    for key in ('PROCESS_NAME', 'POLARIZATION_KEY', 'NEVENTS', 'BEAMS', 'CIRCE2_FILE', 'OUTPUT_NAME', 'WHIZARD_VERSION_TAG'):
        with pytest.raises(ValueError, match=f'kwargs may only add properties, but sets {key},'):
            whizard_runs(250., [{ **base, 'kwargs': { key: 'x' } }], '3.1.4')

def test_generation_seeds_are_unique():
    seeds = [generation_seed('e2e2h-eL.pR-3.1.4', i) for i in range(MAX_GENERATIONS_PER_INTEGRATION)]

    assert len(set(seeds)) == len(seeds) and min(seeds) >= 1 and max(seeds) <= N_GENERATION_SEEDS < 2**15
    # reproducible, but different between integrations
    assert seeds[3] == generation_seed('e2e2h-eL.pR-3.1.4', 3) != generation_seed('e2e2h-eR.pL-3.1.4', 3)

    with pytest.raises(ValueError, match='no more independent seeds'):
        generation_seed('e2e2h-eL.pR-3.1.4', MAX_GENERATIONS_PER_INTEGRATION)

def test_generation_seed_offsets(tmp_path, analysis_path):
    """The seeds of an integration can start at another offset, e.g. that of events generated before"""
    options = E250_ZH_WHIZARD_OPTIONS(nevents=10)
    options[0]['iters_per_polarization'] = { 'eL.pR': 3, 'eR.pL': 1 }
    manifest = write_steering_files(whizard_runs(250., options, '3.1.4'), EXAMPLE_TEMPLATE_DIR, str(tmp_path / 'out'),
                                    DEFAULT_IMPORTED_GRID_SETTINGS, seed_offsets={ 'e2e2h-eL.pR-3.1.4': N_GENERATION_SEEDS + 100 })
    integrations, generations = manifest['integrations'], manifest['generations']

    assert integrations['e2e2h-eL.pR-3.1.4']['seed_offset'] == 100
    assert [generations[f'E250_TDR.Pe2e2h.Gwhizard-3.1.4.eL.pR.{i}']['seed'] for i in range(3)] == \
        [1 + 100 + i*GENERATION_SEED_STRIDE for i in range(3)]
    assert generations['E250_TDR.Pe2e2h.Gwhizard-3.1.4.eR.pL.0']['seed'] == generation_seed('e2e2h-eR.pL-3.1.4', 0) == \
        1 + integrations['e2e2h-eR.pL-3.1.4']['seed_offset']

def test_same_seed_is_rejected(tmp_path, analysis_path):
    base = E250_ZH_WHIZARD_OPTIONS(nevents=10)[0]
    options = [base, { **base, 'output_name': 'other.{POLARIZATION_KEY}.{OUTPUT_INDEX}' }]

    with pytest.raises(ValueError, match='first_output_index'):
        write_steering_files(whizard_runs(250., options, '3.1.4'), EXAMPLE_TEMPLATE_DIR, str(tmp_path / 'out'), DEFAULT_IMPORTED_GRID_SETTINGS)

def test_placeholders_sharing_a_prefix():
    template = TEMPLATE.replace('model = SM', 'model = SM\n$SEED_LABEL $sample')

    assert '\nA $sample\n' in render_integration(template, { **RUN, 'SEED_LABEL': 'A' })

def test_whizard_shell_runs_setup_in_clean_environment(monkeypatch):
    import subprocess

    assert whizard_shell('whizard --version', None) == 'whizard --version'

    monkeypatch.setenv('HOME', '/home/someone')
    monkeypatch.setenv('KEY4HEP_STACK', 'already set up')
    monkeypatch.delenv('TMPDIR', raising=False)
    command = whizard_shell('echo "$HOME|$KEY4HEP_STACK|${TMPDIR-unset}|$SETUP"', 'export SETUP=\'done\'; echo hidden')

    # the setup runs first, its output is discarded; variables of the calling environment are dropped except for a few
    assert subprocess.check_output(['/bin/bash', '-c', command], text=True) == '/home/someone||unset|done\n'
    assert subprocess.run(['/bin/bash', '-c', whizard_shell('echo not run', 'false')], capture_output=True, text=True).stdout == ''

def test_imported_grids(tmp_path, analysis_path):
    base =E250_ZH_WHIZARD_OPTIONS(nevents=10)[0]
    imported = { **base, 'import_grids': '$GRIDS/E{COM_ENERGY}.{PROCESS_NAME}.{POLARIZATION_KEY}' }
    own = write_steering_files(whizard_runs(250., [base], '3.1.4'), EXAMPLE_TEMPLATE_DIR, str(tmp_path / 'own'), DEFAULT_IMPORTED_GRID_SETTINGS)
    manifest = write_steering_files(whizard_runs(250., [imported], '3.1.4'), EXAMPLE_TEMPLATE_DIR, str(tmp_path / 'imported'),
                                    DEFAULT_IMPORTED_GRID_SETTINGS)

    assert all(entry['import_grids'] is None for entry in own['integrations'].values())
    assert sorted(entry['import_grids'] for entry in manifest['integrations'].values()) == \
        ['$GRIDS/E250.e2e2h.eL.pR', '$GRIDS/E250.e2e2h.eR.pL']
    # the same names, but other integrations than without import
    assert set(own['integrations']) == set(manifest['integrations'])
    assert all(own['integrations'][key]['fingerprint'] != entry['fingerprint'] for key, entry in manifest['integrations'].items())

    # the settings are part of both files, so that the generation uses the integration
    for entry in [*manifest['integrations'].values(), *manifest['generations'].values()]:
        sindarin = (tmp_path / 'imported' / entry['sindarin']).read_text()
        assert DEFAULT_IMPORTED_GRID_SETTINGS in sindarin and sindarin.index('?check_grid_file') < sindarin.index('process ')
        assert sindarin.index('?omega_openmp = false') < sindarin.index('process ')

def test_imported_grid_settings_are_configurable(tmp_path, analysis_path):
    imported = { **E250_ZH_WHIZARD_OPTIONS(nevents=10)[0], 'import_grids': '/grids/{POLARIZATION_KEY}' }
    runs = whizard_runs(250., [imported], '3.1.4')
    default = write_steering_files(runs, EXAMPLE_TEMPLATE_DIR, str(tmp_path / 'default'), DEFAULT_IMPORTED_GRID_SETTINGS)
    # e.g. for a production made with an OpenMP build; without trailing newline: the settings must still be lines of their own
    manifest = write_steering_files(runs, EXAMPLE_TEMPLATE_DIR, str(tmp_path / 'openmp'), '?check_grid_file = false')

    for entry in [*manifest['integrations'].values(), *manifest['generations'].values()]:
        sindarin = (tmp_path / 'openmp' / entry['sindarin']).read_text()
        assert '\n?check_grid_file = false\n' in sindarin and '?omega_openmp' not in sindarin
    # the settings are part of the integration
    assert all(default['integrations'][key]['fingerprint'] != entry['fingerprint'] for key, entry in manifest['integrations'].items())

def test_template_dir_is_required():
    """The example templates of hep_workflows are no default: without whizard_template_dir, the steering files are not written"""
    from hep_workflows.tasks_generator import WhizardSteeringFileConstructor

    with pytest.raises(ValueError, match='whizard_template_dir'):
        WhizardSteeringFileConstructor(tag='no-configuration-registered').whizard_template_dir()

def test_check_unchanged():
    from hep_workflows.tasks_generator import WhizardBaseTask, WhizardReintegrationError

    WhizardBaseTask.check_unchanged({ 'a.vg2': '1' }, { 'a.vg2': '1' }, 'dir', 'source')

    # changed, removed, added
    for used in ({ 'a.vg2': '2' }, {}, { 'a.vg2': '1', 'b.vg2': '3' }):
        with pytest.raises(WhizardReintegrationError):
            WhizardBaseTask.check_unchanged({ 'a.vg2': '1' }, used, 'dir', 'source')

def test_task_setting_without_configuration():
    """The AnalysisConfiguration is optional: without one for the tag (or without a tag), the attribute applies"""
    from hep_workflows.framework import task_setting

    class Task:
        tag = 'no-configuration-registered'
        request_memory_mb = 1234

    class Untagged:
        request_memory_mb = 1234

    assert task_setting(Task(), 'request_memory_mb') == task_setting(Untagged(), 'request_memory_mb') == 1234
