from glob import glob
from typing import Literal
import json
import numpy as np
from .beams import (SUFFIX_LETTERS, beam_weight, check_suffix, file_beam_key, lepton_polarization, parse_polarization_key,
                    suffix_lumi_ratio)

DEFAULTS = {
    'BEAM_POLARIZATION': (-0.8, +0.3),
    'w_em_ep': {
        'LL': 0.315,
        'LR': 0.585,
        'RL': 0.035,
        'RR': 0.065,
        'NN': 1. # unpolarized weight factor
    }
}

def set_polarization(beamPolarization:tuple[float, float]):
    Peminus, Peplus = beamPolarization
    w_em_ep = w_prefacs(Peminus, Peplus)

    DEFAULTS['BEAM_POLARIZATION'] = (Peminus, Peplus)
    
    for i, key in enumerate(['LL', 'LR', 'RL', 'RR']):
        DEFAULTS['w_em_ep'][key] = w_em_ep[i]        

def get_polarization()->tuple[float, float]:
    return DEFAULTS['BEAM_POLARIZATION']

def get_polarization_weights()->dict[str, float]:
    return DEFAULTS['w_em_ep']

def get_preselection_meta(DATA_ROOT:str)->dict:
    metafile = glob(f'{DATA_ROOT}/htcondor_jobs*.json')[0]
    with open(metafile) as file:
        meta = json.load(file)
        
    return meta

def file_get_polarization(src_path:str)->tuple[int, int]:
    """Polarization of the lepton beams of a sample from the beam key in its file name (see utils.beams): -1 (L), +1 (R),
    0 for photons (W, B) and unpolarized leptons (U, e.g. .eU.pU.)"""
    key = file_beam_key(src_path)
    letters = parse_polarization_key(key) if key is not None else ('U', 'U')

    # an unpolarized lepton is only supported if the other side is unpolarized, too, or a photon
    if 'U' in letters and any(letter in 'LR' for letter in letters):
        raise Exception(f'Error: Unpolarized beams are only supported if both are unpolarized')

    return lepton_polarization(letters[0]), lepton_polarization(letters[1])

def parse_json(json_path:str):
    with open(json_path, 'r') as file:
        content = json.load(file)
        
    return content

# all proc_pol suffixes (see utils.beams): two of L, R, N, W, B
ALL_SUFFIXES = [ e + p for e in SUFFIX_LETTERS.values() for p in SUFFIX_LETTERS.values() ]

# https://doi.org/10.1016/j.physrep.2007.12.003
def w_prefacs(Pem, Pep):
    return (
        (1-Pem)*(1-Pep)/4, # LL
        (1-Pem)*(1+Pep)/4, # LR
        (1+Pem)*(1-Pep)/4, # RL
        (1+Pem)*(1+Pep)/4 # RR
    )

def combined_cross_section(processes:np.ndarray, process:str|list[str],
                           pol_em:float=-0.8, pol_ep:float=0.3, luminosities:dict[str, float]|None=None)->float:
    """Cross-section of process (or the sum of several) at the beam polarizations pol_em, pol_ep: the cross_sec of its
    beam configurations in processes, each weighted by beam_weight. cross_sec is taken as it is in the index, i.e. as
    in the files. For beamstrahlung photons (B) it is per luminosity of the colliding pair, not of e+e- (see
    utils.beams, LUMI_RATIO): with the luminosities of the beam spectrum (e.g.
    AnalysisConfiguration.beam_spectrum['luminosities']), it is rescaled to the e+e- luminosity (suffix_lumi_ratio);
    without, it is used as it is."""

    if isinstance(process, list):
        return np.sum([combined_cross_section(processes, p, pol_em, pol_ep, luminosities) for p in process])

    # unpolarized datasets have a single entry, whereas all others are polarized; missing entries do not contribute
    if pol_em == 0 or pol_ep == 0:
        assert(pol_em == 0 and pol_ep == 0)
        
        entry = processes[processes['proc_pol'] == f'{process}_NN']
        if len(entry) == 1:
            return entry['cross_sec'][0]

    # all beam configurations of the process (e.g. LR, or LW and LB for an electron-photon process) add up, each
    # weighted by the fraction of the luminosity it stands for (see utils.beams.beam_weight)
    result = 0.
    for suffix in ALL_SUFFIXES:
        if suffix == 'NN':
            continue

        entry = processes[processes['proc_pol'] == f'{process}_{suffix}']
        if len(entry) == 1:
            result += beam_weight(suffix, pol_em, pol_ep) * suffix_lumi_ratio(suffix, luminosities) * entry['cross_sec'][0]

    return result

def get_pol_key(pol_em:float, pol_ep:float)->Literal['LL', 'LR', 'RL', 'RR', 'NN']:
    """Maps a polarization base (e.g. eL.pR given by (-1, 1)) for event reweighting
    to the key of the `w_em_ep` dict to find the correct weight factor.

    0 is only supported for unpolarized datasets, i.e. `pol_em = pol_ep = 0`.

    Args:
        pol_em (float): either -1, 1 or 0
        pol_ep (float): either -1, 1 or 0

    Raises:
        Exception: if a value is not -1, 1 or 0, or only one beam is unpolarized

    Returns:
        Literal['LL', 'LR', 'RL', 'RR', 'NN']: _description_
    """
    keys = { -1.: 'L', 1.: 'R', 0.: 'N' }

    if pol_em not in keys or pol_ep not in keys:
        raise Exception(f'Invalid polarization encountered: Expected -1, 1 or 0, got ({pol_em}, {pol_ep})')

    result = keys[pol_em] + keys[pol_ep]

    if result in ['LN', 'NL', 'RN', 'NR']:
        raise Exception('Invalid polarization encountered: If one beam is unpolarized, the other must be as well. Only one unpolarized beam is not supported yet.')

    return result

def get_w_beam(suffix:str)->float:
    """Weight of a sample by the suffix of its proc_pol (see utils.beams), e.g. LR, LB, WW, at the beam polarization of
    set_polarization. The same as get_w_pol for LL, LR, RL, RR and NN."""
    check_suffix(suffix)
    w_em_ep = get_polarization_weights()

    if suffix in w_em_ep:
        return w_em_ep[suffix]

    return beam_weight(suffix, *get_polarization())

def get_w_pol(pol_em:int, pol_ep:int)->float:
    key = get_pol_key(pol_em, pol_ep)
    w_em_ep = get_polarization_weights()
    
    if not (key in w_em_ep):
        raise Exception(f'Unhandled polarization {key}')
    
    return w_em_ep[key]

def sample_weight(process_sigma_fb:float,
                  pol:tuple[int, int]|str,
                  n_gen:int=1,
                  lum_inv_ab:float=2.,
                  lumi_ratio:float=1.)->float:
    """Expected number of events of a sample per generated event. pol is either the polarization of the lepton beams
    (pol_e, pol_p; only for polarized or fully unpolarized e+e- beams) or the suffix of the proc_pol of the sample
    (e.g. LR, WB; see get_w_beam), which also covers photons. process_sigma_fb is multiplied by lumi_ratio: the
    cross-section of beamstrahlung photons (B) in the index is per luminosity of the colliding pair, not of e+e-, and
    lumi_ratio = L_pair / L_ee (see utils.beams.suffix_lumi_ratio) converts it; 1 for all other samples."""
    w_pol = get_w_beam(pol) if isinstance(pol, str) else get_w_pol(*pol)
    return process_sigma_fb * lumi_ratio * 1000 * lum_inv_ab * w_pol / n_gen