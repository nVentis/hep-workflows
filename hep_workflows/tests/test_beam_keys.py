"""Beam keys in the indices (proc_pol suffixes such as LR, WB) and the weights of samples with photons"""

import json

import numpy as np
import pytest

from hep_workflows.utils.beams import (BeamType, beam_key_suffix, beam_weight, file_beam_key, proc_pol_beam_types,
                                      suffix_beam_key, suffix_beam_types, suffix_lumi_ratio)
from hep_workflows.utils.ProcessIndex import ProcessIndex, sample_beam_suffix
from hep_workflows.utils.preselection_analysis import (combined_cross_section, file_get_polarization, get_w_beam,
                                                       get_w_pol, sample_weight, w_prefacs)
from hep_workflows.utils.normalization import get_process_normalization

# Named like samples of the ILC production (mc-2020/ild/dst-merged/250-SetA/aa_2f_Z_hadronic); only the name is
# used, the file need not exist
ILC_FILE = ('/nonexistent/ilc/250-SetA/aa_2f_Z_hadronic/'
            'rv02-02.sv02-02.mILD_l5_o1_v02.E250-SetA.I500057.Paa_2f_z_h.{key}.n004.d_dstm_15255_38.slcio')

PHOTON_KEYS = (
    'eW.pW',
    'eW.pB',
    'eB.pW',
    'eB.pB',
    'eL.pW',
    'eL.pB',
    'eR.pW',
    'eR.pB',
    'eW.pL',
    'eB.pL',
    'eW.pR',
    'eB.pR'
)

def processes_of(cross_sections:dict[str, float])->np.ndarray:
    return np.array([(i, proc_pol.rsplit('_', 1)[0], proc_pol, 0, 0, cross_sec, 0., 0, *proc_pol_beam_types(proc_pol))
                      for i, (proc_pol, cross_sec) in enumerate(cross_sections.items())], dtype=ProcessIndex.dtype_process)

def test_suffixes():
    assert [beam_key_suffix(key) for key in ('eL.pR', 'eU.pU', 'eW.pB', 'eL.pB', 'eB.pR')] == ['LR', 'NN', 'WB', 'LB', 'BR']
    assert len({ beam_key_suffix(key) for key in PHOTON_KEYS }) == 12
    assert all(suffix_beam_key(beam_key_suffix(key)) == key for key in PHOTON_KEYS)

def test_file_beam_key():
    assert file_beam_key(ILC_FILE.format(key='eB.pW')) == 'eB.pW'
    assert file_beam_key('/data/E250_TDR.Pe2e2h.Gwhizard-3.1.5.eL.pR.0.slcio') == 'eL.pR'
    # only the name counts, not the directories; RecoFinal's outputs are named by their branch
    assert file_beam_key('/data/x.eL.pR.y/12.slcio') is None

@pytest.mark.parametrize('pol', [(-0.8, 0.3), (0.8, -0.3), (0., 0.), (-1., 1.)])
def test_beam_weight(pol):
    # the e+e- suffixes as before
    assert [beam_weight(s, *pol) for s in ('LL', 'LR', 'RL', 'RR')] == pytest.approx(w_prefacs(*pol))
    # photons are unpolarized: only the lepton side counts
    assert beam_weight('LB', *pol) == beam_weight('LW', *pol) == pytest.approx((1 - pol[0])/2)
    assert beam_weight('WR', *pol) == pytest.approx((1 + pol[1])/2)
    assert beam_weight('WW', *pol) == beam_weight('BB', *pol) == beam_weight('NN', *pol) == 1.

def test_sample_weight_by_suffix():
    # the same as by the polarization for the e+e- suffixes
    for pol, suffix in (((-1, -1), 'LL'), ((-1, 1), 'LR'), ((1, -1), 'RL'), ((1, 1), 'RR'), ((0, 0), 'NN')):
        assert get_w_beam(suffix) == get_w_pol(*pol)
        assert sample_weight(2., suffix, n_gen=4) == sample_weight(2., pol, n_gen=4)

    # default polarization -0.8, +0.3
    assert get_w_beam('LB') == pytest.approx(0.9) and get_w_beam('BR') == pytest.approx(0.65) and get_w_beam('WB') == 1.
    with pytest.raises(ValueError, match='Invalid beam key suffix'):
        get_w_beam('XY')

def test_combined_cross_section_with_photons():
    processes = processes_of({ 'aa_WW': 1., 'aa_WB': 2., 'aa_BW': 3., 'aa_BB': 4.,
                               'ea_LW': 10., 'ea_LB': 20., 'ea_RW': 30., 'ea_RB': 40. })

    # all four photon-photon samples add up, independent of the polarization
    assert combined_cross_section(processes, 'aa', -0.8, 0.3) == pytest.approx(10.)
    assert combined_cross_section(processes, 'aa', 0, 0) == pytest.approx(10.)
    # only the polarization of the electron counts for an electron-photon process
    assert combined_cross_section(processes, 'ea', -0.8, 0.3) == pytest.approx(0.9 * 30. + 0.1 * 70.)
    assert combined_cross_section(processes, ['aa', 'ea'], 0, 0) == pytest.approx(10. + 50.)

@pytest.mark.parametrize('key, pol', [('eL.pR', (-1, 1)), ('eL.pB', (-1, 0)), ('eB.pR', (0, 1)), ('eW.pB', (0, 0)),
                                      ('eB.pB', (0, 0)), ('eU.pU', (0, 0)), ('eU.pB', (0, 0))])
def test_file_get_polarization(key, pol):
    assert file_get_polarization(ILC_FILE.format(key=key)) == pol

def test_file_get_polarization_rejects_one_unpolarized_lepton():
    with pytest.raises(Exception, match='Unpolarized beams'):
        file_get_polarization(ILC_FILE.format(key='eU.pR'))

def test_sample_beam_suffix_from_file_name():
    """The four photon-photon samples of the ILC production have the same process and header polarization (0, 0)"""
    assert [sample_beam_suffix(ILC_FILE.format(key=key), 0., 0.) for key in ('eW.pW', 'eW.pB', 'eB.pW', 'eB.pB')] == \
        ['WW', 'WB', 'BW', 'BB']
    assert sample_beam_suffix(ILC_FILE.format(key='eL.pB'), -1., 0.) == 'LB'
    assert sample_beam_suffix(ILC_FILE.format(key='eB.pR'), 0., 1.) == 'BR'

    # name and header must agree
    with pytest.raises(Exception, match='needs the beam polarizations'):
        sample_beam_suffix(ILC_FILE.format(key='eL.pB'), 1., 0.)
    with pytest.raises(Exception, match='needs the beam polarizations'):
        sample_beam_suffix(ILC_FILE.format(key='eW.pB'), -1., 0.)

def test_sample_beam_suffix_from_sidecar_and_header(tmp_path):
    # e.g. an output of RecoFinal: <branch>.slcio and <branch>/meta.json
    (tmp_path / '7').mkdir()
    (tmp_path / '7' / 'meta.json').write_text(json.dumps({ 'process': 'aa1z_h0', 'proc_pol': 'aa1z_h0_WB' }))

    assert sample_beam_suffix(str(tmp_path / '7.slcio'), 0., 0.) == 'WB'
    # neither name nor sidecar: the header, as before
    assert sample_beam_suffix(str(tmp_path / '8.slcio'), -1., 1.) == 'LR'
    assert sample_beam_suffix(str(tmp_path / '8.slcio'), 0., 0.) == 'NN'
    with pytest.raises(Exception, match='Invalid polarization'):
        sample_beam_suffix(str(tmp_path / '8.slcio'), -1., 0.)

def test_process_normalization_with_photons():
    processes = processes_of({ 'ea_LB': 100., 'ea_RB': 100., 'p_LR': 100. })
    samples = np.array([(i, 0, proc_pol.rsplit('_', 1)[0], proc_pol, 1000, 0, 0, f'/f{i}.slcio', 'MCParticle', *proc_pol_beam_types(proc_pol))
                         for i, proc_pol in enumerate(processes['proc_pol'])], dtype=ProcessIndex.dtype_sample)

    result = get_process_normalization(processes, samples)
    expected = { proc_pol: e for proc_pol, e in zip(result['proc_pol'], result['n_events_expected']) }

    # 2 ab^-1 at -0.8, +0.3
    assert expected['ea_LB'] == pytest.approx(100. * 1000 * 2 * 0.9)
    assert expected['ea_RB'] == pytest.approx(100. * 1000 * 2 * 0.1)
    assert expected['p_LR'] == pytest.approx(100. * 1000 * 2 * 0.585)

def test_beam_types():
    assert suffix_beam_types('LR') == suffix_beam_types('NN') == (BeamType.LEPTON, BeamType.LEPTON)
    assert suffix_beam_types('WB') == (BeamType.VIRTUAL_PHOTON, BeamType.BEAMSTRAHLUNG)
    assert proc_pol_beam_types('ea1z_l0_LB') == (BeamType.LEPTON, BeamType.BEAMSTRAHLUNG)
    assert proc_pol_beam_types('aa_2f_z_h_BW') == (BeamType.BEAMSTRAHLUNG, BeamType.VIRTUAL_PHOTON)
    assert [int(t) for t in BeamType] == [0, 1, 2]
    with pytest.raises(ValueError, match='Invalid beam key suffix'):
        proc_pol_beam_types('e2e2h_XY')

# the dtypes before the columns beam_type_e and beam_type_p
OLD_DTYPE_SAMPLE = [field for field in ProcessIndex.dtype_sample if not field[0].startswith('beam_type_')]
OLD_DTYPE_PROCESS = [field for field in ProcessIndex.dtype_process if not field[0].startswith('beam_type_')]

def test_old_indices_get_beam_types(tmp_path):
    """Indices written before the beam type columns are read with them, derived from proc_pol; the rest is unchanged"""
    old_processes = np.array([(0, 'e2e2h', 'e2e2h_LR', -1, 1, 10., 1., 7), (1, 'aa', 'aa_NN', 0, 0, 5., 0.5, 8)],
                             dtype=OLD_DTYPE_PROCESS)
    old_samples = np.array([(0, 3, 'e2e2h', 'e2e2h_LR', 100, -1, 1, '/a.slcio', 'MCParticle'),
                            (1, 4, 'aa', 'aa_NN', 50, 0, 0, '/b.slcio', 'MCParticle')], dtype=OLD_DTYPE_SAMPLE)
    np.save(tmp_path / 'processes.npy', old_processes)
    np.save(tmp_path / 'samples.npy', old_samples)

    processes = ProcessIndex.read_processes(str(tmp_path / 'processes.npy'))
    samples = ProcessIndex.read_samples(str(tmp_path / 'samples.npy'))

    assert processes.dtype.names == tuple(name for name, _ in ProcessIndex.dtype_process)
    assert samples.dtype.names == tuple(name for name, _ in ProcessIndex.dtype_sample)
    for old, new in ((old_processes, processes), (old_samples, samples)):
        assert all(np.array_equal(old[name], new[name]) for name in old.dtype.names)
        assert list(new['beam_type_e']) == list(new['beam_type_p']) == [BeamType.LEPTON] * 2

    # the index of ProcessIndex reads them the same way, and new rows can be appended
    index = ProcessIndex(str(tmp_path / 'processes.npy'), str(tmp_path / 'samples.npy'), [])
    assert index.samples.dtype == samples.dtype and index.processes.dtype == processes.dtype
    row = np.array([(2, 5, 'ea', 'ea_LB', 10, -1, 0, '/c.slcio', 'MCParticle', *proc_pol_beam_types('ea_LB'))],
                   dtype=ProcessIndex.dtype_sample)
    assert list(np.append(index.samples, row)['beam_type_p']) == [0, 0, BeamType.BEAMSTRAHLUNG]

def test_current_indices_are_unchanged(tmp_path):
    processes = processes_of({ 'aa_WB': 1., 'ea_LB': 2. })
    np.save(tmp_path / 'processes.npy', processes)

    read = ProcessIndex.read_processes(str(tmp_path / 'processes.npy'))
    assert read.dtype == processes.dtype and np.array_equal(read, processes)
    assert [(int(e), int(p)) for e, p in zip(read['beam_type_e'], read['beam_type_p'])] == [(1, 2), (0, 2)]
    assert ProcessIndex.with_beam_types(processes) is processes

# luminosities of the ILC 250 SetA beam spectrum (per bunch crossing, as used by the ILC MC production)
SETA_LUMINOSITIES = { 'ee': 1.720e34, 'eg': 0.9043e34, 'ge': 0.9081e34, 'gg': 0.7460e34 }

def test_suffix_lumi_ratio():
    assert suffix_lumi_ratio('LB', SETA_LUMINOSITIES) == pytest.approx(0.9043 / 1.720)
    assert suffix_lumi_ratio('BR', SETA_LUMINOSITIES) == pytest.approx(0.9081 / 1.720)
    assert suffix_lumi_ratio('BB', SETA_LUMINOSITIES) == pytest.approx(0.7460 / 1.720)
    # the side of a virtual photon is that of its lepton: eW.pB collides e and g
    assert suffix_lumi_ratio('WB', SETA_LUMINOSITIES) == suffix_lumi_ratio('LB', SETA_LUMINOSITIES)
    assert [suffix_lumi_ratio(s, SETA_LUMINOSITIES) for s in ('LR', 'NN', 'WW', 'LW', 'WR')] == [1.] * 5
    # without luminosities, nothing is rescaled
    assert suffix_lumi_ratio('BB', None) == 1.
    with pytest.raises(ValueError, match='luminosities of <ee> and <gg>'):
        suffix_lumi_ratio('BB', { 'ee': 1., 'eg': 1. })

def test_rescaling_by_luminosities():
    processes = processes_of({ 'ea_LW': 10., 'ea_LB': 20., 'aa_BB': 4., 'p_LR': 1. })
    ratio_eg, ratio_gg = 0.9043 / 1.720, 0.7460 / 1.720

    # as before without luminosities
    assert combined_cross_section(processes, 'ea', -0.8, 0.3) == pytest.approx(0.9 * 30.)
    assert combined_cross_section(processes, 'ea', -0.8, 0.3, SETA_LUMINOSITIES) == pytest.approx(0.9 * (10. + ratio_eg * 20.))
    assert combined_cross_section(processes, ['aa', 'p'], -0.8, 0.3, SETA_LUMINOSITIES) == \
        pytest.approx(ratio_gg * 4. + 0.585 * 1.)

    assert sample_weight(20., 'LB', n_gen=10, lumi_ratio=ratio_eg) == pytest.approx(ratio_eg * sample_weight(20., 'LB', n_gen=10))

    samples = np.array([(i, 0, proc_pol.rsplit('_', 1)[0], proc_pol, 1000, 0, 0, f'/f{i}.slcio', 'MCParticle', *proc_pol_beam_types(proc_pol))
                         for i, proc_pol in enumerate(processes['proc_pol'])], dtype=ProcessIndex.dtype_sample)
    plain = get_process_normalization(processes, samples)
    rescaled = get_process_normalization(processes, samples, luminosities=SETA_LUMINOSITIES)
    ratios = { p: r / e for p, r, e in zip(plain['proc_pol'], rescaled['n_events_expected'], plain['n_events_expected']) }

    assert ratios == pytest.approx({ 'aa_BB': ratio_gg, 'ea_LB': ratio_eg, 'ea_LW': 1., 'p_LR': 1. })
    # the cross-section stays the one of the index
    assert np.array_equal(plain['cross_sec'], rescaled['cross_sec'])
