"""Event generation with photons at 250 GeV with the ILC SetA beam spectrum: virtual photons (EPA, W) and beamstrahlung
photons (circe2, B) colliding with each other or with a polarized lepton. The seven beam configurations cover all code
paths of utils.beams: both EPA (WW: only the EPA handler, bmrem_both), both beamstrahlung (BB: photon-photon spectrum, no
handlers), mixed photons (WB), ISR with EPA on either side (LW: bmrem_positron, WR: bmrem_electron) and an electron or
a positron colliding with a beamstrahlung photon (LB, BR: electron-photon and photon-positron spectrum).

The processes are tiny 2 -> 2 processes (one per initial state, see whizard.photons250.sin) with 10 events per run: the
configuration tests the setup, not the physics. The chain ends with GeneratorIndex (simulation = None):

    law run GeneratorIndex --tag=250-photons --module hep_workflows.configs.test_e250_photons

setup() downloads the circe2 files of the beam spectrum from the Whizard website to the template directory (see
CIRCE2_URL), unless they are there already.
"""

import os.path as osp

from hep_workflows.framework import AnalysisConfiguration, configurations
from hep_workflows.utils.beams import BeamSpectrum
from hep_workflows.utils.types import WhizardOption

PHOTONS_WHIZARD_TEMPLATE_DIR = '$ANALYSIS_PATH/resources/whizard_template_photons'

CIRCE2_URL = 'https://whizard.hepforge.org/circe_files/ILC/'

# the ILC 250 GeV SetA beam spectrum (ee, electron-photon, photon-positron, photon-photon), with the luminosities per
# bunch crossing (as used by the ILC MC production)
SETA_024:BeamSpectrum = {
    'circe2_files': {
        pair: f'250_SetA_{pair}024.circe' for pair in ('ee', 'eg', 'ge', 'gg')
    },
    'luminosities': {
        'ee': 1.720e34,
        'eg': 0.9043e34,
        'ge': 0.9081e34,
        'gg': 0.7460e34
    }
}

CIRCE2_SHA256 = {
    '250_SetA_ee024.circe': 'bf9f79f3f71e7d62fba646aaa5f7897c0b4b181dedd59cb89463f0417d47371b',
    '250_SetA_eg024.circe': '3912fc466a399cea85bf8d4d0957bf4bfee8480e1e3941977b67db981f08a790',
    '250_SetA_ge024.circe': '5ed6db9710b4106c1857379c1b5643a38a52d4bb3522c73594ac9e2636e109c3',
    '250_SetA_gg024.circe': '10d223970d2be053b605f46c9c070768a4a8950395cfdb08913c0f3af9a0269b'
}

NEVENTS = 10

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
    beam_spectrum = SETA_024

    def setup(self):
        from .provisioning import download_file

        template_dir = osp.expandvars(str(self.whizard_template_dir))
        for name in self.beam_spectrum['circe2_files'].values():  # type: ignore[union-attr]
            download_file(CIRCE2_URL + name, osp.join(template_dir, name), CIRCE2_SHA256[name])

configurations.add(TestE250PhotonsConfig())
