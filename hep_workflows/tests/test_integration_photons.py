"""Integration test of the event generation with photons (configs/test_e250_photons.py): law is run in the software
environment of setup.sh (see conftest.py) up to and including GeneratorIndex, for seven beam configurations with
virtual (EPA, W) and beamstrahlung photons (circe2, B), 10 events each. setup() of the configuration builds the
synthetic circe2 files of its beam spectrum with circe2_tool.

Run with `pytest -m integration hep_workflows/tests/test_integration_photons.py`.
"""

import json
import shlex

import numpy as np
import pytest

from hep_workflows.utils.beams import BeamType, beam_key_suffix, lepton_polarization, parse_polarization_key
from hep_workflows.configs.test_e250_photons import NEVENTS, PHOTON_WHIZARD_OPTIONS, SYNTHETIC_SPECTRUM

from .conftest import SoftwareEnvironment

pytestmark = pytest.mark.integration

TAG = '250-photons'
MODULE = 'hep_workflows.configs.test_e250_photons'

# (process, beam key) of all runs
RUNS = [(option['process_name'], key) for option in PHOTON_WHIZARD_OPTIONS for key in option['iters_per_polarization']]

# cross-sections and their errors in fb of a local run (Whizard 3.1.4) with the synthetic beam spectrum of the
# configuration (see write_synthetic_circe2_files), to catch gross errors such as a missing or
# doubled photon flux (e.g. the weight = 2/4 of the ILC productions for Whizard < 3.0.3). A run may deviate by TOLERANCE
# or N_SIGMA combined standard deviations, whichever is larger: other Whizard versions draw other random numbers, and
# photon-photon collisions from the circe2 spectrum (eB.pB) converge slowly
REFERENCE_CROSS_SECTIONS_FB:dict[tuple[str, str], tuple[float, float]] = {
    ('aa_mumu', 'eW.pW'): (4.8441101E+02, 2.57E+00),
    ('aa_mumu', 'eB.pB'): (8.0680602E+04, 7.03E+02),
    ('aa_mumu', 'eW.pB'): (6.6308701E+03, 5.40E+01),
    ('ea_compton', 'eL.pW'): (1.0538500E+04, 3.77E+01),
    ('ea_compton', 'eL.pB'): (1.0508900E+05, 7.85E+02),
    ('ae_compton', 'eW.pR'): (1.0528700E+04, 3.74E+01),
    ('ae_compton', 'eB.pR'): (1.0370000E+05, 7.78E+02)
}
TOLERANCE = 0.15
N_SIGMA = 5

@pytest.fixture(scope='module')
def completed_run(software_environment:SoftwareEnvironment):
    # a single worker: with more, luigi runs the tasks in child processes. On Python >= 3.14 this uses forkserver, which
    # does not import MODULE, so the configuration is not registered there
    result = software_environment.law('GeneratorIndex', TAG, MODULE, timeout=3600)

    return software_environment, result

@pytest.fixture(scope='module')
def successful_run(completed_run):
    env, result = completed_run
    if result.returncode != 0:
        pytest.skip('the chain failed, see test_chain_succeeds')

    return env

@pytest.fixture(scope='module')
def index(successful_run):
    from hep_workflows.utils.ProcessIndex import ProcessIndex

    index_dir = successful_run.data_dir('GeneratorIndex', TAG)

    return ProcessIndex.read_processes(str(index_dir / 'processes.npy')), ProcessIndex.read_samples(str(index_dir / 'samples.npy'))

def test_chain_succeeds(completed_run):
    env, result = completed_run
    output = result.stdout + result.stderr

    assert result.returncode == 0 and 'This progress looks :)' in output, f'law run GeneratorIndex failed for <{TAG}>:\n{output[-6000:]}'

def test_one_lcio_file_per_run(successful_run):
    files = sorted(successful_run.data_dir('WhizardEventGeneration', TAG).glob('*.slcio'))
    assert len(files) == len(RUNS), [f.name for f in files]

    for file in files:
        count = successful_run.run(f'lcio_event_counter {shlex.quote(str(file))}', timeout=300)

        assert count.returncode == 0, count.stderr
        assert int(count.stdout.strip().splitlines()[-1]) == NEVENTS, f'{file} does not contain {NEVENTS} events'

def test_index_has_the_beam_configurations(index):
    """Each run is a process of the index, named by its beam key (from the file name), with the header polarization of
    its lepton beams and the beam types of both sides"""
    processes, samples = index

    assert sorted(samples['proc_pol'].tolist()) == sorted(f'{process}_{beam_key_suffix(key)}' for process, key in RUNS)
    assert sorted(processes['proc_pol'].tolist()) == sorted(samples['proc_pol'].tolist())
    assert (samples['n_events'] == NEVENTS).all()

    for process, key in RUNS:
        sample = samples[samples['proc_pol'] == f'{process}_{beam_key_suffix(key)}'][0]
        letters = parse_polarization_key(key)
        types = { 'W': BeamType.VIRTUAL_PHOTON, 'B': BeamType.BEAMSTRAHLUNG }

        assert (sample['pol_e'], sample['pol_p']) == tuple(lepton_polarization(letter) for letter in letters), key
        assert (sample['beam_type_e'], sample['beam_type_p']) == tuple(types.get(letter, BeamType.LEPTON) for letter in letters), key

def test_manifest_has_the_lumi_ratios(successful_run):
    """The factor converting the cross-section of real photons to the e+e- luminosity"""
    manifest = json.loads((successful_run.data_dir('WhizardSteeringFileConstructor', TAG) / 'manifest.json').read_text())
    luminosities = SYNTHETIC_SPECTRUM['luminosities']  # type: ignore[typeddict-item]
    expected = { 'eB.pB': luminosities['gg'] / luminosities['ee'], 'eW.pB': luminosities['eg'] / luminosities['ee'],
                 'eL.pB': luminosities['eg'] / luminosities['ee'], 'eB.pR': luminosities['ge'] / luminosities['ee'] }

    lumi_ratios = { (entry['process_name'], entry['polarization_key']): entry['lumi_ratio'] for entry in manifest['integrations'].values() }

    assert sorted(lumi_ratios) == sorted(RUNS)
    for process, key in RUNS:
        assert lumi_ratios[(process, key)] == pytest.approx(expected.get(key, 1.)), key

@pytest.mark.parametrize('process, key', RUNS, ids=[f'{process}-{key}' for process, key in RUNS])
def test_cross_sections(index, process, key):
    """The cross-sections in the files (the index takes them from the header) agree with the reference values"""
    processes, _ = index
    entry = processes[processes['proc_pol'] == f'{process}_{beam_key_suffix(key)}'][0]
    cross_sec, error = float(entry['cross_sec']), float(entry['cross_sec_err'])
    reference, reference_error = REFERENCE_CROSS_SECTIONS_FB[(process, key)]

    allowed = max(TOLERANCE * reference, N_SIGMA * float(np.hypot(error, reference_error)))
    assert abs(cross_sec - reference) <= allowed, f'{cross_sec:.4e} +- {error:.2e} fb, expected {reference:.4e} +- {reference_error:.2e} fb'
