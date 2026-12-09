"""Event generation with photons at 250 GeV: virtual photons (EPA, W) and beamstrahlung photons (circe2, B) colliding
with each other or with a polarized lepton. The seven beam configurations cover all code paths of utils.beams: both EPA
(WW: only the EPA handler, bmrem_both), both beamstrahlung (BB: photon-photon spectrum, no handlers), mixed photons (WB),
ISR with EPA on either side (LW: bmrem_positron, WR: bmrem_electron) and an electron or a positron colliding with a
beamstrahlung photon (LB, BR: electron-photon and photon-positron spectrum).

The processes are tiny 2 -> 2 processes (one per initial state, see whizard.photons250.sin) with 10 events per run: the
configuration tests the setup, not the physics. The chain ends with GeneratorIndex (simulation = None):

    law run GeneratorIndex --tag=250-photons --module hep_workflows.configs.test_e250_photons

The beam spectrum is synthetic: setup() builds small circe2 files (10 x 10 bins) for the four colliding pairs with
circe2_tool from Whizard, from random energy fractions of simple shapes (see synthetic_energy_fraction), in the
template directory. They are not a realistic beam spectrum, but need neither a download nor files in the repository.
"""

import os, os.path as osp
import random, shutil, subprocess, tempfile

from hep_workflows.framework import AnalysisConfiguration, configurations
from hep_workflows.utils.beams import BeamSpectrum
from hep_workflows.utils.types import WhizardOption

PHOTONS_WHIZARD_TEMPLATE_DIR = '$ANALYSIS_PATH/resources/whizard_template_photons'

# synthetic beam spectrum of the four colliding pairs (ee, electron-photon, photon-positron, photon-photon); the
# luminosities are those per bunch crossing of the ILC 250 GeV SetA spectrum (as used by the ILC MC production), so that
# the factors of the real photons (LUMI_RATIO) are realistic
SYNTHETIC_SPECTRUM:BeamSpectrum = {
    'circe2_files': {
        pair: f'synthetic_250_{pair}.circe' for pair in ('ee', 'eg', 'ge', 'gg')
    },
    'luminosities': {
        'ee': 1.720e34,
        'eg': 0.9043e34,
        'ge': 0.9081e34,
        'gg': 0.7460e34
    }
}

NEVENTS = 10

# circe2_tool input of one colliding pair: one file per pair, as utils.beams expects (CIRCE2_FILE)
CIRCE2_PIDS = { 'e': ('electron', 'positron'), 'g': ('gamma', 'gamma') }
CIRCE2_TOOL_INPUT = """{{ file = "{file}"
  {{ design = "ILC" roots = {roots:g} bins = 10
    {{ pid/1 = {pid1} pid/2 = {pid2} pol = 0
      events = "{events}" ascii columns = 2 lumi = {lumi}
      min = 0 max = 1 fix = * iterations = 4 }} }} }}
"""
CIRCE2_HEADER = '! synthetic beam spectrum for tests, see hep_workflows/configs/test_e250_photons.py\n'

def synthetic_energy_fraction(rng:random.Random, particle:str)->float:
    """Energy fraction of a lepton (e: 40% at the nominal energy, the rest slightly below) or a beamstrahlung photon
    (g: falling towards high fractions)"""
    if particle == 'e':
        return 1. if rng.random() < 0.4 else 1. - 0.3 * rng.random()**3

    return min(1., max(1e-4, rng.random()**4))

def write_synthetic_circe2_files(spectrum:BeamSpectrum, directory:str, roots:float, n_events:int=20_000, seed:int=1):
    """Builds the circe2 files of spectrum in directory with circe2_tool. The files are reproducible (seeded events, the
    header of circe2_tool with user and time is replaced by CIRCE2_HEADER) and only replaced if they change, so that the
    fingerprint of the integrations, which includes the files of the template directory, stays the same"""
    tool = shutil.which('circe2_tool.opt') or shutil.which('circe2_tool')
    if tool is None:
        raise RuntimeError('circe2_tool.opt of Whizard is not found; source the software stack before')

    os.makedirs(directory, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp_dir:
        for pair, name in spectrum['circe2_files'].items():
            rng = random.Random(f'{seed}-{pair}')
            with open(osp.join(tmp_dir, f'{pair}.events'), 'w') as f:
                for _ in range(n_events):
                    f.write(f'{synthetic_energy_fraction(rng, pair[0]):.6f} {synthetic_energy_fraction(rng, pair[1]):.6f}\n')

            with open(osp.join(tmp_dir, f'{pair}.input'), 'w') as f:
                f.write(CIRCE2_TOOL_INPUT.format(file=name, roots=roots, pid1=CIRCE2_PIDS[pair[0]][0],
                                                 pid2=CIRCE2_PIDS[pair[1]][1], events=f'{pair}.events',
                                                 # the lexer of circe2_tool does not accept 1e+34
                                                 lumi=f"{spectrum['luminosities'][pair]:.6e}".replace('e+', 'e')))  # type: ignore[typeddict-item]

            result = subprocess.run([tool, '-f', f'{pair}.input'], cwd=tmp_dir, capture_output=True, text=True)
            if result.returncode != 0 or not osp.isfile(osp.join(tmp_dir, name)):
                raise RuntimeError(f'circe2_tool failed for {name}:\n{result.stdout}\n{result.stderr}')

            with open(osp.join(tmp_dir, name)) as f:
                lines = f.readlines()
            content = CIRCE2_HEADER + ''.join(line for line in lines if not line.startswith('! generated with'))

            path = osp.join(directory, name)
            if osp.isfile(path):
                with open(path) as f:
                    if f.read() == content:
                        continue

            # atomic, for concurrent processes reading the template directory
            partial = f'{path}.part.{os.getpid()}'
            with open(partial, 'w') as f:
                f.write(content)
            os.replace(partial, path)

def photon_option(process_name:str, initial_state:str, final_state:str, keys:list[str])->WhizardOption:
    """One run per beam configuration in keys; the process is defined by process_definition"""
    return {
        'process_name': process_name,
        'sindarin_file': 'whizard.photons250.sin',
        'process_definition': f'process {process_name} = {initial_state} => {final_state}',
        'iters_per_polarization': { key: 1 for key in keys },
        'nevents': NEVENTS
    }

PHOTON_WHIZARD_OPTIONS = [
    # photon-photon: virtual and beamstrahlung photons, and both mixed
    photon_option('aa_mumu', 'A, A', 'e2, E2', ['eW.pW', 'eB.pB', 'eW.pB']),
    # electron-photon and photon-positron Compton scattering, with each type of photon
    photon_option('ea_compton', 'e1, A', 'e1, A', ['eL.pW', 'eL.pB']),
    photon_option('ae_compton', 'A, E1', 'E1, A', ['eW.pR', 'eB.pR'])
]

class TestE250PhotonsConfig(AnalysisConfiguration):
    tag = '250-photons'
    sqrt_s = 250.

    # event generation only, up to and including GeneratorIndex
    simulation = None

    whizard_options = PHOTON_WHIZARD_OPTIONS
    whizard_template_dir = PHOTONS_WHIZARD_TEMPLATE_DIR
    beam_spectrum = SYNTHETIC_SPECTRUM

    def setup(self):
        write_synthetic_circe2_files(self.beam_spectrum, osp.expandvars(str(self.whizard_template_dir)), self.sqrt_s)  # type: ignore[arg-type]

configurations.add(TestE250PhotonsConfig())
