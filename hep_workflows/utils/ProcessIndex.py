import json
import os.path as osp
import numpy as np
from tqdm.auto import tqdm
from multiprocessing import Pool
from .preselection_analysis import get_pol_key
from .beams import (KEY_LETTERS, beam_key_suffix, check_suffix, file_beam_key, lepton_polarization, proc_pol_beam_types,
                    suffix_beam_types)
from .filenames import splitext_mod

def sample_beam_suffix(location:str, pol_em:float, pol_ep:float)->str:
    """Suffix of proc_pol of a sample (see utils.beams), e.g. LR or WB. The LCIO header only has the polarization of the
    lepton beams, which is 0 for photons, whether virtual (W) or real (B), and unpolarized leptons alike. To lift the
    degeneracy, the beam configuration is taken from
    1. the beam key in the file name, e.g. .eW.pB. (ILC productions, WhizardEventGeneration, and the files derived from
       them which keep the name, e.g. of FastSimSGV),
    2. else the proc_pol of the meta.json sidecar of the file (<name>/meta.json, e.g. of RecoFinal),
    3. else the polarization in the header, as get_pol_key.
    1. and 2. must agree with the polarization in the header."""
    
    key = file_beam_key(location)
    source = 'file name'
    suffix = None if key is None else beam_key_suffix(key)

    if suffix is None:
        sidecar = f'{splitext_mod(location)[0]}/meta.json'
        if osp.isfile(sidecar):
            with open(sidecar) as f:
                proc_pol = json.load(f).get('proc_pol', '')
            if '_' in proc_pol:
                suffix = proc_pol.rsplit('_', 1)[1]
                check_suffix(suffix)
                source = sidecar

    if suffix is None:
        return get_pol_key(pol_em, pol_ep)

    expected = tuple(lepton_polarization(KEY_LETTERS[letter]) for letter in suffix)
    if expected != (pol_em, pol_ep):
        raise Exception(f'The beam configuration {suffix} of {location} (from the {source}) needs the beam polarizations '
                        f'{expected}, but its header has ({pol_em}, {pol_ep})')

    return suffix

class SampleMeta():   
    def __init__(self, process:str, n_events:int, run_number:int, \
                beamPol1:float, beamPol2:float, \
                beamPol1Alt:float, beamPol2Alt:float, \
                crossSection:float, crossSection_err:float, \
                process_id:int, mcpColName:str):
        
        self.process = process
        self.nEvtSum = n_events
        self.run = run_number
        self.beamPol1 = beamPol1
        self.beamPol2 = beamPol2
        self.beamPol1Alt = beamPol1Alt
        self.beamPol2Alt = beamPol2Alt
        self.crossSection = crossSection
        self.crossSection_err = crossSection_err
        self.process_id = process_id
        self.mcp_col_name = mcpColName
        
    @classmethod
    def fromevent(cls, event, n_events:int, run_number:int):
        "Initialize SampleMeta from LCIO event data"
        
        params = event.getParameters()
        
        col_names = event.getCollectionNames()
        mcp_col_name = ''
        for name in ['MCParticlesSkimmed', 'MCParticle']:
            if name in col_names:
                mcp_col_name = name
                
        if mcp_col_name == '':
            print('Warning: No collection storing MCParticles found! Empty string will be stored.')
        
        return cls(''+params.getStringVal('processName'), n_events, run_number, \
                   float(params.getFloatVal('Pol0')), float(params.getFloatVal('Pol1')), \
                   float(params.getFloatVal('beamPol1')), float(params.getFloatVal('beamPol2')), \
                   float(params.getFloatVal('crossSection')), float(params.getFloatVal('crossSectionError')), \
                   int(params.getIntVal('ProcessID')), ''+mcp_col_name)

def lcio_event_count(files:list[str]|str)->int:
    if isinstance(files, str):
        files = [files]

    res = 0

    for item in per_chunk((0, files))[1]:
        loc, suc, meta = item
        res += meta.nEvtSum
    
    return res

def per_line(line:str)->SampleMeta:
    """Parses a line from the lcio_get_physics_meta binary
    to a SampleMeta object

    Args:
        line (str): _description_

    Returns:
        SampleMeta: _description_
    """
    vals = line.split(',')

    if len(vals) != 11:
        print(vals)
        raise Exception(f'Critical Error: Expected exactly 11 values in a line, got {len(vals)}')

    processName, nEvt, nRun, Pol0, Pol1, beamPol1, beamPol2, crossSec, crossSecErr, processId, mcpCol = vals

    return SampleMeta(processName, int(nEvt), int(nRun),
                      float(Pol0), float(Pol1),
                      float(beamPol1), float(beamPol2),
                      float(crossSec), float(crossSecErr),
                      int(processId), mcpCol)

def per_chunk(input_entry:tuple[int, list[str]]) -> tuple[int, list[tuple[str, bool, SampleMeta|str]]]:
    chunk_idx, file_paths = input_entry
    
    # Suppress LCIO output
    from os import devnull, path as osp

    result:list[tuple[str, bool, SampleMeta|str]] = []
    lcio_get_physics_meta = osp.expandvars("$REPO_ROOT/source/bin/lcio_get_physics_meta")

    if osp.isfile(lcio_get_physics_meta):
        from subprocess import run

        proc = run([lcio_get_physics_meta, ','.join(file_paths)],
                   capture_output=True, encoding='utf-8')
        
        if proc.returncode == 0:
            try:
                temp = list(map(per_line, proc.stdout.strip().split('\n')))
            except Exception as e:
                print('Failed to parse result of lcio_get_physics_meta ', proc.stdout.strip())
                raise e

            for i, meta in enumerate(temp):
                result.append((file_paths[i], True, meta))
        else:
            print(proc.returncode, proc.stdout, proc.stderr)
            print('Exception occured while handling the following file: ', file_paths[max(0, len(proc.stdout.split('\n')) - 1)])
            raise Exception('lcio_get_physics_meta failed')
    else:
        import sys, gc
        stdout = sys.stdout
        stderr = sys.stderr
        sys.stdout = sys.stderr = open(devnull, 'w')
        
        from pyLCIO import IOIMPL
        sys.stdout, sys.stderr = stdout, stderr
        
        #for location in (pbar := tqdm(file_paths)):
        #    pbar.set_description(f'Processing file {location}')
        
        for location in (file_paths):
            if not osp.isfile(location):
                raise Exception(f'File {location} does not exist!')
            
            reader = IOIMPL.LCFactory.getInstance().createLCReader()
            reader.open(location)
            
            # treat case where number of events = 0; calls to readNextEvent() fails in this case
            # relevant when WhizardEventGeneration produces samples with no contribution
            try:
                if reader.getNumberOfEvents() > 0:
                    event = reader.readNextEvent()
                    
                    file_meta = SampleMeta.fromevent(event, int(reader.getNumberOfEvents()), int(event.getRunNumber()))
                    
                    result.append((location, True, file_meta))
                else:
                    raise Exception(f'File does not appear to contain any events! Cannot index sample.')
            except Exception as e:
                result.append((location, False, e.__str__()))

            reader.close()
            del reader
        
        gc.collect()
    
    return (chunk_idx, result)

# What collides on the electron and positron side (utils.beams.BeamType), derived from the suffix of proc_pol; the
# last columns of both indices, missing in indices written before (see ProcessIndex.with_beam_types)
BEAM_TYPE_FIELDS = [
    ('beam_type_e', 'i'),
    ('beam_type_p', 'i')
]

class ProcessIndex:
    """Index of processes (one row per proc_pol, with its cross-section) and samples (one row per file).

    Read the processes.npy and samples.npy of an index with read_processes and read_samples rather than np.load: they
    add the columns beam_type_e and beam_type_p to legacy index npy files. On new files (created after 9th Dec 2026),
    np.load() is save to use.

    cross_sec is the cross-section in the file header, as Whizard computed it. For beamstrahlung photons (B) it is per
    luminosity of the colliding pair, not of e+e- (see utils.beams, LUMI_RATIO). Multiply by LUMI_RATIO for the cross-
    section per e+e- luminosity."""

    process_index: str = 'processes.json'
    samples_index: str = 'samples.json'
    
    dtype_sample = [
        ('sid', 'i'),
        ('run_id', 'i'),
        ('process', '<U60'),
        ('proc_pol', '<U64'),
        ('n_events', 'i'),
        ('pol_e', 'i'),
        ('pol_p', 'i'),
        ('location', '<U512'),
        ('mcp_col_name', '<U24'),
        *BEAM_TYPE_FIELDS
    ]

    dtype_process = [
        ('pid', 'i'),
        ('process', '<U60'),
        ('proc_pol', '<U64'),
        ('pol_e', 'i'),
        ('pol_p', 'i'),
        
        ('cross_sec', 'f'),
        ('cross_sec_err', 'f'),
        ('generator_id', 'i'),
        *BEAM_TYPE_FIELDS
    ]

    @staticmethod
    def with_beam_types(index:np.ndarray)->np.ndarray:
        """takes an index (processes or samples) and makes sure the columns beam_type_e and beam_type_p exist. Primary
        use case is when working with older indices written before these properties were added to ProcessIndex. They
        are appended if not existent, derived from the suffix of proc_pol, e.g. both LEPTON for the e+e- suffixes LR
        and NN; the other columns are kept unchanged. An index which has them is returned as it is.
        """

        names = index.dtype.names or ()
        missing = [ field for field in BEAM_TYPE_FIELDS if field[0] not in names ]
        if not missing:
            return index

        upgraded = np.empty(index.shape, dtype=[ (name, index.dtype.fields[name][0]) for name in names ] + missing)  # type: ignore[index]
        for name in names:
            upgraded[name] = index[name]

        beam_types = np.array([ proc_pol_beam_types(str(proc_pol)) for proc_pol in index['proc_pol'] ], dtype='i').reshape(-1, 2)
        upgraded['beam_type_e'] = beam_types[:, 0]
        upgraded['beam_type_p'] = beam_types[:, 1]

        return upgraded

    @staticmethod
    def read_processes(path:str)->np.ndarray:
        """The processes of an index (processes.npy), with the columns beam_type_e and beam_type_p"""
        return ProcessIndex.with_beam_types(np.load(path))

    @staticmethod
    def read_samples(path:str)->np.ndarray:
        """The samples of an index (samples.npy), with the columns beam_type_e and beam_type_p"""
        return ProcessIndex.with_beam_types(np.load(path))
    
    def __init__(self,
                 PROCESS_INDEX:str,
                 SAMPLE_INDEX:str,
                 RAW_FILE_LIST:list[str]):
        
        self.PROCESS_INDEX = PROCESS_INDEX
        self.SAMPLE_INDEX = SAMPLE_INDEX
        
        self.PROCESS_INDEX_TMP = osp.splitext(PROCESS_INDEX)[0] + '_tmp.npy'
        self.SAMPLE_INDEX_TMP = osp.splitext(SAMPLE_INDEX)[0] + '_tmp.npy'
        
        self.RAW_FILE_LIST = RAW_FILE_LIST
        self.STATE = 0
        
        if osp.isfile(PROCESS_INDEX) and osp.isfile(SAMPLE_INDEX):
            self.processes = self.read_processes(PROCESS_INDEX)
            self.samples = self.read_samples(SAMPLE_INDEX)
            self.STATE = 1
        else:
            self.samples = np.empty(0, dtype=self.dtype_sample)
            self.processes = np.empty(0, dtype=self.dtype_process)
        
    def load(self,
             CHUNK_SIZE:int=128,
             pbar:bool=True):
        
        if self.STATE == 1:
            return
        
        remaining_files:list[str] = list(set(self.RAW_FILE_LIST) - set(self.samples['location']))
        
        chunks = []
        if CHUNK_SIZE == 0:
            chunks.append((0, remaining_files))
        else:
            chunk_idx = 0
            for i in range(0, len(remaining_files), CHUNK_SIZE):
                chunks.append((chunk_idx, remaining_files[i:i+CHUNK_SIZE]))
                chunk_idx += 1
                
        print('Got', len(remaining_files), 'files to process in', len(chunks), 'chunks')
        
        n_process = 0
        n_sample = 0
        
        chunk_outputs = []
        with Pool() as pool:
            progress = tqdm(range(len(remaining_files)), disable=not pbar)
            
            for chunk_output in pool.imap_unordered(per_chunk, chunks):
                chunk_idx, results = chunk_output
                
                progress.set_description(f'Receiving data for chunk {chunk_idx} with {len(results)} files')
                progress.update(len(results))

                for chunk in results:
                    loc, successful, err = chunk
                
                    if not successful:
                        print(loc, err)
                        raise Exception('Critical error')
                
                chunk_outputs += results
                        
                #self.save()
                
        chunk_outputs.sort(key=lambda x: x[0]) # Sort by file location
        
        meta:SampleMeta
        exceptions = []
        
        for location, is_successful, meta in chunk_outputs:
            if not is_successful:
                exceptions.append((location, meta))
                continue
                 
            if meta.beamPol1 != 0 or meta.beamPol2 != 0:
                pol_em, pol_ep = meta.beamPol1, meta.beamPol2
            else:
                pol_em, pol_ep = meta.beamPol1Alt, meta.beamPol2Alt
                
            process = meta.process
            
            suffix = sample_beam_suffix(location, pol_em, pol_ep)
            proc_pol = f'{process}_{suffix}'
            beam_type_e, beam_type_p = suffix_beam_types(suffix)
            
            if not proc_pol in self.processes['proc_pol']:
                cx, cx_err = meta.crossSection, meta.crossSection_err
                self.processes = np.append(self.processes, [np.array([
                    (n_process, process, proc_pol, pol_em, pol_ep, cx, cx_err, meta.process_id, beam_type_e, beam_type_p)
                ], dtype=self.dtype_process)])
                n_process += 1
                
            if not location in self.samples['location']:
                self.samples = np.append(self.samples, [np.array([
                    (n_sample, meta.run, process, proc_pol, meta.nEvtSum, pol_em, pol_ep, location, meta.mcp_col_name,
                     beam_type_e, beam_type_p)
                ], dtype=self.dtype_sample)])
                n_sample += 1
                
        if len(exceptions):
            print(f'Critical error: Exceptions occured while trying to read from {len(exceptions)} files')
            files = []
            for location, exc in exceptions:
                files.append(location)
                print(location, exc)
            
            print('Files that could not be read:', files)
            
            raise Exception('At least one file could not be read. Aborting.')
            
        
        self.STATE = 1
        self.save()
        print('Finished indexing processes and samples')

    def save(self):
        np.save(self.SAMPLE_INDEX if self.STATE == 1 else self.SAMPLE_INDEX_TMP, self.samples)
        np.save(self.PROCESS_INDEX if self.STATE == 1 else self.PROCESS_INDEX_TMP, self.processes)