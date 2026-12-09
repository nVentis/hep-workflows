"""Helpers for AnalysisConfiguration.setup() to provision dependencies beyond
CVMFS/key4hep. Both functions do nothing if the respective environment variable
(ILD_CONFIG_DIR, SGV_DIR) already points to an existing directory; otherwise the
dependency is installed to <basename>/<name> and the variable is set for this process.
basename defaults to $PROVISION_DIR, or $HOME if it is not set. They must be called after the key4hep
stack was sourced; SGV is compiled against it and must be reinstalled when the stack changes."""

import hashlib, os, os.path as osp
import subprocess, time, urllib.request

SGV_INSTALL_SCRIPT = 'https://raw.githubusercontent.com/ILDAnaSoft/ZHH/898c8c302f8bfd2cf597d2ed434c43816ac7bafc/shell/sgv_install.sh'

def default_basename()->str:
    return os.environ.get('PROVISION_DIR') or osp.expanduser('~')

def provision_ild_config(basename:str|None=None):
    """Makes sure $ILD_CONFIG_DIR is an ILDConfig checkout, required by ddsim/k4run based
    simulation and reconstruction"""
    if osp.isdir(os.environ.get('ILD_CONFIG_DIR', '')):
        return

    ild_config_dir = osp.join(basename or default_basename(), 'ILDConfig')

    if not osp.isdir(ild_config_dir):
        subprocess.run(['git', 'clone', '--depth', '1', 'https://github.com/iLCSoft/ILDConfig.git', ild_config_dir], check=True)

    os.environ['ILD_CONFIG_DIR'] = ild_config_dir

def provision_sgv(basename:str|None=None):
    """Makes sure $SGV_DIR is an SGV installation (see sgv_install.sh) with the usesgvlcio executable,
    required by FastSimSGV"""
    if osp.isdir(os.environ.get('SGV_DIR', '')):
        return

    basename = basename or default_basename()
    sgv_dir = osp.join(basename, 'sgv')
    os.makedirs(basename, exist_ok=True)
    executable = osp.join(sgv_dir, 'tests', 'usesgvlcio.exe')

    if not osp.isfile(executable):
        # the install script is a sourced bash function, which requires a key4hep stack (LCIO)
        # Important: It prints errors that can be safely ignored (e.g. linking the optional
        # ROOT interface of pythia6). Success is defined by the executable existing.
        install = 'curl -fsSL --retry 3 --retry-all-errors --retry-delay 5 "$1" -o "$2" && source "$2" "$3"'
        subprocess.run(['bash', '-c', install, 'sgv_install', SGV_INSTALL_SCRIPT, osp.join(basename, 'sgv_install.sh'), sgv_dir],
                       check=True, stdin=subprocess.DEVNULL)

        if not osp.isfile(executable):
            raise RuntimeError(f'Installing SGV to {sgv_dir} failed: {executable} was not built. Note that the install needs a key4hep stack, and downloads pythia6 from pythia.org and root.cern.ch')

    os.environ['SGV_DIR'] = sgv_dir

def download_file(url:str, path:str, sha256:str|None=None, attempts:int=5, delay_s:float=10., timeout_s:float=120.):
    """Downloads url to path, unless path exists (with the sha256 checksum, if given). Each failed attempt (an error of
    the request, or a wrong checksum) is retried after a pause growing by delay_s, up to attempts in total. The file is
    written to <path>.part first and only renamed to path when complete, so that an interrupted download or a
    concurrent one does not leave a partial file."""

    def digest(file:str)->str:
        with open(file, 'rb') as f:
            return hashlib.sha256(f.read()).hexdigest()

    if osp.isfile(path) and (sha256 is None or digest(path) == sha256):
        return

    os.makedirs(osp.dirname(osp.abspath(path)), exist_ok=True)
    partial = f'{path}.part.{os.getpid()}'
    error:Exception|None = None

    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(url, timeout=timeout_s) as response, open(partial, 'wb') as f:
                while chunk := response.read(1 << 20):
                    f.write(chunk)

            if sha256 is not None and (found := digest(partial)) != sha256:
                raise ValueError(f'sha256 of the download is {found}, expected {sha256}')

            os.replace(partial, path)
            return
        except Exception as e:
            error = e
            if osp.exists(partial):
                os.remove(partial)
            if attempt < attempts:
                print(f'Downloading {url} failed (attempt {attempt} of {attempts}): {e}; retrying in {delay_s * attempt:.0f} s')
                time.sleep(delay_s * attempt)

    raise RuntimeError(f'Could not download {url} to {path} after {attempts} attempts: {error}')
