function ref_v1_setup()
%REF_V1_SETUP  Process setup shared by the ref-v1 entry points (run_ref_v1, ref_v1_batch, ref_v1_jobs).
%   - adds MATPOWER (environment variable MATPOWER_ROOT) and this directory to the path;
%   - switches off Octave's core dumps: the engine reads the Demo data with the current directory set to
%     cfg.data_dir (legacy/demo_mef, read-only), and an Octave process killed by a timeout would otherwise
%     write 'octave-workspace' into that directory;
%   - checks that the host is little-endian (exact float transport of ref_v1_dehex.m).
%   GNU Octave >= 7 (jsondecode, hash); MATLAB is not supported.
persistent done
for f = {'crash_dumps_octave_core', 'sighup_dumps_octave_core', 'sigquit_dumps_octave_core', ...
         'sigterm_dumps_octave_core'}
  try
    feval(f{1}, false);
  catch
  end
end
if ~isempty(done), return; end
mp = getenv('MATPOWER_ROOT');
if isempty(mp)
  error('ref_v1:setup', ['ref-v1: MATPOWER_ROOT is not set (python -c "import matpower; ' ...
        'print(matpower.path_matpower)")']);
end
if ~exist(fullfile(mp, 'lib', 'runpf.m'), 'file')
  error('ref_v1:setup', 'ref-v1: MATPOWER_ROOT=%s has no lib/runpf.m', mp);
end
addpath(fullfile(mp, 'lib'), fullfile(mp, 'mips', 'lib'), fullfile(mp, 'mp-opt-model', 'lib'), ...
        fullfile(mp, 'mptest', 'lib'));
addpath(fileparts(mfilename('fullpath')));
[~, ~, endian] = computer();
if endian ~= 'L'
  error('ref_v1:setup', 'ref-v1: big-endian hosts are not supported (exact float transport)');
end
done = true;
end
