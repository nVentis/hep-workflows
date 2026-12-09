"""Beam configurations with photons (see utils.beams): electron-photon and photon-photon processes"""

import pytest

from hep_workflows.configs.common import E250_ZH_WHIZARD_OPTIONS
from hep_workflows.tasks_generator import DEFAULT_IMPORTED_GRID_SETTINGS, whizard_runs, write_steering_files
from hep_workflows.utils.beams import beam_properties, check_initial_state, colliding_particles

SPECTRUM = {
    'circe2_files': {
        pair: f'250_SetA_{pair}024.circe' for pair in ('ee', 'eg', 'ge', 'gg')
    },
    
    # per bunch crossing, ILC 250 GeV SetA (as used by the ILC MC production)
    'luminosities': {
        'ee': 1.720e34,
        'eg': 0.9043e34,
        'ge': 0.9081e34,
        'gg': 0.7460e34
    }
}

PHOTON_TEMPLATE = '''model = SM_CKM
alias quark = u:d:s:c:b:U:D:S:C:B
$PROCESS_DEFINITION
beams = $BEAMS => circe2 => $BEAM_SF
$circe2_file = "$CIRCE2_FILE"
beams_pol_density = @($BEAMPOL1),@($BEAMPOL2)
?isr_handler = $ISR_HANDLER
?epa_handler = $EPA_HANDLER
logical ?bmrem_both = $BMREM_BOTH
logical ?bmrem_electron = $BMREM_ELECTRON
logical ?bmrem_positron = $BMREM_POSITRON
$INTEGRATE_ONLY integrate ( $PROCESS_NAME )
$SIMULATE_ONLY n_events = $NEVENTS
$SIMULATE_ONLY $sample = "$OUTPUT_NAME"
$SIMULATE_ONLY simulate ( $PROCESS_NAME )
'''

def option(process_name:str, definition:str, keys:tuple[str, ...])->dict:
    return { 'process_name': process_name, 'process_definition': definition, 'sindarin_file': 'photons.sin',
             'iters_per_polarization': { key: 1 for key in keys }, 'nevents': 10 }

AA = option('aa1z_h0', 'process aa1z_h0 = A, A => quark, quark', ('eW.pW', 'eW.pB', 'eB.pW', 'eB.pB'))
EA = option('ea1z_l0', 'process ea1z_l0 = e1, A => e1, e2, E2', ('eL.pW', 'eL.pB', 'eR.pW', 'eR.pB'))
AE = option('ae1z_l0', 'process ae1z_l0 = A, E1 => E1, e2, E2', ('eW.pL', 'eB.pL', 'eW.pR', 'eB.pR'))

@pytest.fixture
def template_dir(tmp_path):
    directory = tmp_path / 'template'
    directory.mkdir()
    (directory / 'photons.sin').write_text(PHOTON_TEMPLATE)
    for name in SPECTRUM['circe2_files'].values():
        (directory / name).write_text('spectrum')

    return str(directory)

def test_polarized_leptons_are_unchanged():
    """The four default keys keep their BEAMPOL1/2; the runs of options without photons are the same as before"""
    # None is still accepted for a missing iters_per_polarization
    runs = whizard_runs(250., [{ **E250_ZH_WHIZARD_OPTIONS(nevents=10)[0], 'iters_per_polarization': None }], '3.1.4')  # type: ignore[typeddict-item]

    assert [(r['POLARIZATION_KEY'], r['BEAMPOL1'], r['BEAMPOL2']) for r in runs] == [
        ('eL.pL', '-1', '-1'), ('eL.pR', '-1', '1'), ('eR.pL', '1', '-1'), ('eR.pR', '1', '1')]
    assert all(r['BEAMS'] == 'e1, E1' and r['BEAM_SF'] == 'isr, isr' and r['ISR_HANDLER'] == 'true' and
               r['EPA_HANDLER'] == 'false' and r['LUMI_RATIO'] == '1.0' and 'CIRCE2_FILE' not in r for r in runs)

@pytest.mark.parametrize('key, beams, sf, pols, handlers, bmrem, initial', [
    ('eL.pR', 'e1, E1', 'isr, isr', ('-1', '1'), ('true', 'false'), ('false', 'false', 'false'), ('e1', 'E1')),
    ('eU.pU', 'e1, E1', 'isr, isr', ('', ''), ('true', 'false'), ('false', 'false', 'false'), ('e1', 'E1')),
    ('eL.pW', 'e1, E1', 'isr, epa', ('-1', ''), ('true', 'true'), ('false', 'false', 'true'), ('e1', 'A')),
    ('eW.pR', 'e1, E1', 'epa, isr', ('', '1'), ('true', 'true'), ('false', 'true', 'false'), ('A', 'E1')),
    ('eW.pW', 'e1, E1', 'epa, epa', ('', ''), ('false', 'true'), ('true', 'false', 'false'), ('A', 'A')),
    ('eR.pB', 'e1, A', 'isr, none', ('1', ''), ('false', 'false'), ('false', 'false', 'false'), ('e1', 'A')),
    ('eW.pB', 'e1, A', 'epa, none', ('', ''), ('false', 'false'), ('false', 'true', 'false'), ('A', 'A')),
    ('eB.pB', 'A, A', 'none, none', ('', ''), ('false', 'false'), ('false', 'false', 'false'), ('A', 'A')),
])
def test_beam_properties(key, beams, sf, pols, handlers, bmrem, initial):
    """Beams, structure functions, polarizations, handlers, bmrem flags and initial state of each key"""
    p = beam_properties(key, SPECTRUM)

    assert (p['BEAMS'], p['BEAM_SF'], (p['BEAMPOL1'], p['BEAMPOL2'])) == (beams, sf, pols)
    assert (p['ISR_HANDLER'], p['EPA_HANDLER']) == handlers
    assert (p['BMREM_BOTH'], p['BMREM_ELECTRON'], p['BMREM_POSITRON']) == bmrem
    assert colliding_particles(key) == initial and p['INITIAL_STATE'] == ', '.join(initial)

def test_spectra_and_lumi_ratio():
    # virtual photons: the lepton spectrum, no rescaling
    assert beam_properties('eW.pW', SPECTRUM)['CIRCE2_FILE'] == '250_SetA_ee024.circe'
    assert beam_properties('eW.pW', SPECTRUM)['LUMI_RATIO'] == '1.0'

    for key, pair in (('eL.pB', 'eg'), ('eB.pR', 'ge'), ('eB.pB', 'gg'), ('eW.pB', 'eg')):
        p = beam_properties(key, SPECTRUM)
        assert p['CIRCE2_FILE'] == f'250_SetA_{pair}024.circe'
        assert float(p['LUMI_RATIO']) == pytest.approx(SPECTRUM['luminosities'][pair] / SPECTRUM['luminosities']['ee'])

    # without spectra, only real photons fail
    assert 'CIRCE2_FILE' not in beam_properties('eW.pW')
    with pytest.raises(ValueError, match='no circe2 spectrum'):
        beam_properties('eB.pB')
    with pytest.raises(ValueError, match='luminosities'):
        beam_properties('eB.pB', { 'circe2_files': SPECTRUM['circe2_files'] })

@pytest.mark.parametrize('key', ['eL.pX', 'eLpR', 'pR.eL', 'eL_pR', 'eL.pR.0'])
def test_invalid_keys(key):
    with pytest.raises(ValueError, match='Invalid polarization key'):
        whizard_runs(250., [{ **E250_ZH_WHIZARD_OPTIONS()[0], 'iters_per_polarization': { key: 1 } }], '3.1.4')

def test_check_initial_state():
    sindarin = 'process ea = e1, A => e1, e2, E2\nprocess aa = "gamma", A => e2, E2\nprocess al = ele, A => e2, E2\n'

    check_initial_state(sindarin, 'ea', 'eL.pB')
    check_initial_state(sindarin, 'ea', 'eR.pW')
    check_initial_state(sindarin, 'aa', 'eB.pW')
    # aliases are not resolved, and processes which are not defined not checked
    check_initial_state(sindarin, 'al', 'eL.pR')
    check_initial_state(sindarin, 'other', 'eL.pR')

    for name, key in (('ea', 'eL.pR'), ('ea', 'eW.pL'), ('aa', 'eL.pB'), ('ea', 'eB.pB')):
        with pytest.raises(ValueError, match='initial state'):
            check_initial_state(sindarin, name, key)

def test_photon_processes(tmp_path, template_dir):
    """aa, ea and ae processes with virtual and real photons from one template: one integration per process and beam
    configuration; the cross-section factor of real photons is in the manifest"""
    runs = whizard_runs(250., [AA, EA, AE], '3.1.5', SPECTRUM)  # type: ignore[list-item]
    manifest = write_steering_files(runs, template_dir, str(tmp_path / 'out'), DEFAULT_IMPORTED_GRID_SETTINGS)
    integrations = manifest['integrations']

    assert len(integrations) == len(manifest['generations']) == 12

    entry = integrations['aa1z_h0-eW.pB-3.1.5']
    sindarin = (tmp_path / 'out' / entry['sindarin']).read_text()
    assert 'beams = e1, A => circe2 => epa, none\n' in sindarin
    assert '$circe2_file = "250_SetA_eg024.circe"\n' in sindarin
    assert 'beams_pol_density = @(),@()\n' in sindarin
    assert 'logical ?bmrem_electron = true\n' in sindarin
    assert entry['lumi_ratio'] == pytest.approx(0.9043 / 1.720)

    assert integrations['aa1z_h0-eW.pW-3.1.5']['lumi_ratio'] == 1.
    assert integrations['ea1z_l0-eL.pB-3.1.5']['lumi_ratio'] == pytest.approx(0.9043 / 1.720)
    assert integrations['ae1z_l0-eB.pR-3.1.5']['lumi_ratio'] == pytest.approx(0.9081 / 1.720)

    sindarin = (tmp_path / 'out' / integrations['ae1z_l0-eW.pR-3.1.5']['sindarin']).read_text()
    assert 'beams = e1, E1 => circe2 => epa, isr\n' in sindarin and 'beams_pol_density = @(),@(1)\n' in sindarin

    # ILC naming: the beam configuration is the polarization part of the file name
    assert 'E250_TDR.Paa1z_h0.Gwhizard-3.1.5.eB.pB.0' in manifest['generations']

def test_wrong_initial_state_is_rejected(tmp_path, template_dir):
    """A photon-positron process may not run with an electron beam"""
    runs = whizard_runs(250., [{ **AE, 'iters_per_polarization': { 'eL.pR': 1 } }], '3.1.5', SPECTRUM)  # type: ignore[typeddict-item]

    with pytest.raises(ValueError, match='initial state A, E1'):
        write_steering_files(runs, template_dir, str(tmp_path / 'out'), DEFAULT_IMPORTED_GRID_SETTINGS)
