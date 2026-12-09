"""Beam configurations for event generation, following the beam setup of the ILC MC productions.

A run's POLARIZATION_KEY (e.g. eL.pR, eL.pB, eW.pW) has the structure XK.YL where X and Y denote either the electron
(e) or the positron beam (p). The letters K/L describe what collides on that side: Either polarized e/p (L/R) or
gammas (W ,B) from the respective beam.

    letter  beam particle   structure function  polarization   circe2 side   colliding particle
    L / R   e1 / E1         isr                 -1 / +1        e             e1 / E1
    U       e1 / E1         isr                 (none)         e             e1 / E1
    W       e1 / E1         epa                 (none)         e             A (virtual photon, EPA)
    B       A               none                (none)         g             A (real beamstrahlung photon)

EPA denotes the equivalent photon approximation. The following processes appear:
- γγ: (A,A => ...): eW.pW, eW.pB, eB.pW, eB.pB
- eγ: (e1,A => ...): eL.pW, eL.pB, eR.pW, eR.pB
- pγ: (A,E1 => ...): eW.pL, eB.pL, eW.pR, eB.pR

beam_properties gives the placeholders of the sindarin template for one key (see BEAM_PROPERTIES). A template valid for
all beam configurations contains:

    beams = $BEAMS => circe2 => $BEAM_SF
    $circe2_file = "$CIRCE2_FILE"
    beams_pol_density = @($BEAMPOL1),@($BEAMPOL2)
    ?isr_handler = $ISR_HANDLER
    ?epa_handler = $EPA_HANDLER
    logical ?bmrem_both = $BMREM_BOTH
    logical ?bmrem_electron = $BMREM_ELECTRON
    logical ?bmrem_positron = $BMREM_POSITRON

Real photons (B) come from the circe2 photon spectrum of the collider. Each spectrum is normalized to one.

In Whizard, cross-section is per luminosity of the colliding pair; LUMI_RATIO = L_pair / L_ee converts it to the e+e- luminosity.
Virtual photons (W) need no correction: their flux is part of the EPA structure function.
"""

import re
from enum import IntEnum
from typing import NotRequired, TypedDict

class BeamSpectrum(TypedDict):
    """circe2 beam spectrum of one collider setup by colliding pair: ee, eg, ge, gg, where
    - e is the lepton beam and
    - g the beamstrahlung photon,

    the electron side first (example: eg: e- and photon from the positron side)"""

    circe2_files: dict[str, str]
    """circe2 file per pair, as the generator reads it in the run directory, i.e. relative to the template directory"""
    
    luminosities: NotRequired[dict[str, float]]
    """Luminosity per pair of the beam spectrum in any common unit, e.g. per bunch crossing from GuineaPig. Required for real photons (B): their cross-sections are rescaled by L_pair / L_ee (LUMI_RATIO)"""

POLARIZATION_KEY_PATTERN = re.compile(r'^e([LRUWB])\.p([LRUWB])$')

BEAM_PROPERTIES = (
    'BEAMS',
    'BEAM_SF',
    'INITIAL_STATE',
    'CIRCE2_FILE',
    'ISR_HANDLER',
    'EPA_HANDLER',
    'BMREM_BOTH',
    'BMREM_ELECTRON',
    'BMREM_POSITRON',
    'LUMI_RATIO'
)
"""placeholders set by beam_properties, besides BEAMPOL1 and BEAMPOL2"""

PHOTON = 'A'
LEPTONS = ('e1', 'E1')  # electron side, positron side

# names of the colliding particles in the SM models of Whizard, for checking the initial state of processes
PARTICLE_NAMES = {
    'e1': { 'e1', 'e-' },
    'E1': { 'E1', 'e+' },
    PHOTON: { 'A', 'gamma', 'photon' }
}

def sindarin_bool(value:bool)->str:
    return 'true' if value else 'false'

def parse_polarization_key(pol_key:str)->tuple[str, str]:
    """The letters of the electron and the positron side, e.g. ('L', 'B') for eL.pB"""
    
    match = POLARIZATION_KEY_PATTERN.match(pol_key)
    if match is None:
        raise ValueError(f'Invalid polarization key <{pol_key}>: expected e<X>.p<Y> with X, Y one of L, R (polarized lepton), '
                         'U (unpolarized lepton), W (virtual photon, EPA) or B (real photon, beamstrahlung)')

    return match.group(1), match.group(2)

def colliding_particles(pol_key:str)->tuple[str, str]:
    """The particles entering the hard process, e.g. ('e1', 'A') for eL.pW and eL.pB"""

    return tuple(PHOTON if letter in 'WB' else lepton
                 for letter, lepton in zip(parse_polarization_key(pol_key), LEPTONS))  # type: ignore[return-value]

def beam_properties(pol_key:str, spectrum:BeamSpectrum|None=None)->dict[str, str]:
    """The placeholders of the beam setup of a run with the given POLARIZATION_KEY (see the module documentation).
    CIRCE2_FILE is only set if spectrum has a file for the colliding pair. For the four keys of polarized e+e- beams,
    BEAMPOL1 and BEAMPOL2 are -1 and 1 as before; for unpolarized beams and photons they are empty, as in
    beams_pol_density = @(),@()."""

    letters = parse_polarization_key(pol_key)

    beams, structure_functions, polarizations, sides = [], [], [], []
    for letter, lepton in zip(letters, LEPTONS):
        beams.append(PHOTON if letter == 'B' else lepton)
        structure_functions.append({ 'B': 'none', 'W': 'epa' }.get(letter, 'isr'))
        polarizations.append({ 'L': '-1', 'R': '1' }.get(letter, ''))
        sides.append('g' if letter == 'B' else 'e')

    pair = ''.join(sides)
    real_photon = 'B' in letters
    epa = [letter == 'W' for letter in letters]

    # as in the ILC MC productions: no handlers with a real photon; with EPA on both sides only the EPA handler
    if real_photon:
        isr_handler, epa_handler = False, False
    else:
        isr_handler, epa_handler = not all(epa), any(epa)

    properties = {
        'BEAMS': ', '.join(beams),
        'BEAM_SF': ', '.join(structure_functions),
        'INITIAL_STATE': ', '.join(colliding_particles(pol_key)),
        'BEAMPOL1': polarizations[0],
        'BEAMPOL2': polarizations[1],
        'ISR_HANDLER': sindarin_bool(isr_handler),
        'EPA_HANDLER': sindarin_bool(epa_handler),
        # which side has an EPA beam remnant (the e+/e- that radiated the virtual photon), e.g. to exclude it from cuts
        'BMREM_BOTH': sindarin_bool(all(epa)),
        'BMREM_ELECTRON': sindarin_bool(epa[0] and not epa[1]),
        'BMREM_POSITRON': sindarin_bool(epa[1] and not epa[0]),
        'LUMI_RATIO': '1.0'
    }

    files = (spectrum or {}).get('circe2_files', {})
    if pair in files:
        properties['CIRCE2_FILE'] = files[pair]
    elif real_photon:
        raise ValueError(f'{pol_key} collides real photons, but there is no circe2 spectrum for <{pair}>: set circe2_files of '
                         'the beam spectrum (AnalysisConfiguration.beam_spectrum)')

    if real_photon:
        luminosities = (spectrum or {}).get('luminosities', {})
        if not luminosities.get('ee') or pair not in luminosities:
            raise ValueError(f'{pol_key} collides real photons: the luminosities of <ee> and <{pair}> are needed to '
                             'rescale the cross-section (luminosities of the beam spectrum)')

        properties['LUMI_RATIO'] = repr(suffix_lumi_ratio(beam_key_suffix(pol_key), luminosities))

    return properties

def check_initial_state(sindarin:str, process_name:str, pol_key:str):
    """Fails if process_name is defined in sindarin with an initial state other than the colliding particles of pol_key,
    e.g. a photon-positron process (A, E1 => ...) with eL.pR. A process which is not defined in sindarin or whose initial
    state uses other names (e.g. aliases) is not checked."""

    expected = colliding_particles(pol_key)
    pattern = re.compile(rf'^[ \t]*process\s+{re.escape(process_name)}\s*=\s*("[^"]+"|[^\s,"]+)\s*,\s*("[^"]+"|[^\s,"=]+)\s*=>', re.MULTILINE)

    for match in pattern.finditer(sindarin):
        found = tuple(particle.strip('"') for particle in match.groups())
        known = [next((key for key, names in PARTICLE_NAMES.items() if particle in names), None) for particle in found]

        if None not in known and tuple(known) != expected:
            raise ValueError(f'Process <{process_name}> has the initial state {", ".join(found)}, but {pol_key} collides '
                             f'{", ".join(expected)}; give the process the beam configurations it is made for '
                             '(iters_per_polarization)')

# --- beam keys in the indices -----------------------------------------------------------------------------------------
# The indices (ProcessIndex) identify a sample by process and beam configuration, proc_pol = <process>_<suffix>. The
# suffix has one letter per side, as in the key, except that an unpolarized lepton (U) is N: eL.pR is LR, eW.pB is WB
# and eU.pU stays NN.
SUFFIX_LETTERS = {
    'L': 'L',
    'R': 'R',
    'U': 'N',
    'W': 'W',
    'B': 'B'
}
KEY_LETTERS = { suffix: key for key, suffix in SUFFIX_LETTERS.items() }
SUFFIX_PATTERN = re.compile(r'^[LRNWB]{2}$')

# beam key in a file name, as in the ILC productions and the default output names of the Whizard tasks, e.g.
# ...E250-SetA.I500057.Paa_2f_z_h.eB.pB.n004.d_dstm_15255_38.slcio
FILE_BEAM_KEY = re.compile(r'\.(e[LRUWB]\.p[LRUWB])\.')

def beam_key_suffix(pol_key:str)->str:
    """Suffix of proc_pol of a beam key, e.g. WB for eW.pB"""

    return ''.join(SUFFIX_LETTERS[letter] for letter in parse_polarization_key(pol_key))

def suffix_beam_key(suffix:str)->str:
    """Beam key of a proc_pol suffix, e.g. eW.pB for WB"""

    check_suffix(suffix)

    return f'e{KEY_LETTERS[suffix[0]]}.p{KEY_LETTERS[suffix[1]]}'

def check_suffix(suffix:str):
    if not SUFFIX_PATTERN.match(suffix):
        raise ValueError(f'Invalid beam key suffix <{suffix}>: expected two of L, R, N, W, B')

class BeamType(IntEnum):
    """What collides on one side, as stored in the columns beam_type_e and beam_type_p of the indices (ProcessIndex). The
    polarization of a lepton is in pol_e and pol_p: L, R and U (N) are LEPTON with -1, +1 and 0."""
    LEPTON = 0
    VIRTUAL_PHOTON = 1  # EPA
    BEAMSTRAHLUNG = 2

SUFFIX_BEAM_TYPES = {
    'L': BeamType.LEPTON,
    'R': BeamType.LEPTON,
    'N': BeamType.LEPTON,
    'W': BeamType.VIRTUAL_PHOTON,
    'B': BeamType.BEAMSTRAHLUNG
}

def suffix_beam_types(suffix:str)->tuple[BeamType, BeamType]:
    """Beam types of the electron and positron side of a proc_pol suffix, e.g. (LEPTON, BEAMSTRAHLUNG) for LB"""

    check_suffix(suffix)

    return SUFFIX_BEAM_TYPES[suffix[0]], SUFFIX_BEAM_TYPES[suffix[1]]

def suffix_lumi_ratio(suffix:str, luminosities:dict[str, float]|None)->float:
    """LUMI_RATIO = L_pair / L_ee of a proc_pol suffix, the factor converting the cross-section of a sample with real
    photons (B; per luminosity of its colliding pair) to the e+e- luminosity. luminosities is that of the BeamSpectrum
    (e.g. AnalysisConfiguration.beam_spectrum['luminosities']). 1 for suffixes without B, and for all if luminosities is
    None (no rescaling)."""

    check_suffix(suffix)
    if 'B' not in suffix or luminosities is None:
        return 1.

    pair = ''.join('g' if letter == 'B' else 'e' for letter in suffix)
    if not luminosities.get('ee') or pair not in luminosities:
        raise ValueError(f'The suffix {suffix} has real photons: the luminosities of <ee> and <{pair}> are needed to '
                         'rescale the cross-section (luminosities of the beam spectrum)')

    return float(luminosities[pair]) / float(luminosities['ee'])

def proc_pol_beam_types(proc_pol:str)->tuple[BeamType, BeamType]:
    """Beam types of the electron and positron side of a proc_pol (<process>_<suffix>), e.g. of aa1z_h0_WB"""

    return suffix_beam_types(proc_pol.rsplit('_', 1)[-1])

def file_beam_key(path:str)->str|None:
    """Beam key in the name of the file, e.g. eB.pB, or None"""

    match = FILE_BEAM_KEY.search(path.rsplit('/', 1)[-1])

    return None if match is None else match.group(1)

def lepton_polarization(letter:str)->int:
    """Polarization of the lepton beam of a side as Whizard writes it into the LCIO header (beamPol1/2):
    - for L: -1,
    - for R: +1,
    - for everything else 0 (unpolarized lepton, photons)"""
    
    return {
        'L': -1,
        'R': 1
    }.get(letter, 0)

def beam_weight(suffix:str, Pem:float, Pep:float)->float:
    """Fraction of the luminosity at beam polarizations Pem, Pep which a sample with the given suffix stands for. Each
    side contributes (1 - P)/2 if L, (1 + P)/2 if R and 1 otherwise: unpolarized samples are averages over the
    helicities, and the photons (W, B) are unpolarized. For the polarized e+e- suffixes, this is w_prefacs of
    preselection_analysis (e.g. LR: (1 - Pem)(1 + Pep)/4)."""

    check_suffix(suffix)

    def side(letter:str, P:float)->float:
        return {
            'L': (1 - P)/2,
            'R': (1 + P)/2
        }.get(letter, 1.)

    return side(suffix[0], Pem) * side(suffix[1], Pep)
