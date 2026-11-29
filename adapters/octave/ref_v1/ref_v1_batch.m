function ref_v1_batch(inputs_mat, rows_file, spec, out_csv, ws_dir, save_file)
%REF_V1_BATCH  Run the ref-v1 engine on many dataset timestamps in one Octave process (census runs).
%   ref_v1_batch(inputs_mat, rows_file, spec, out_csv, ws_dir, save_file)
%   inputs_mat  v7 .mat from scan/ref_year_inputs.py: P,Q (n x 58), H (n x 52), G (n x 50), C (n x 4),
%               WT (n x 5), PV (n x 15), ts (n x 16 char), tag (char, e.g. 'Y25')
%   rows_file   text file, one 1-based row index per line (the chunk to run)
%   spec        profile name or cfg JSON (see run_ref_v1.m); the rows replace row abc = 1 in memory
%   out_csv     census table, one line per row (columns: row, ts, status, validity, fail_reasons, the
%               numeric columns of ref_v1_summary.m, wall_s, error)
%   ws_dir      directory for full workspaces of the rows listed in save_file ('' = none)
%   save_file   text file of row indices whose full workspace is saved as ws_dir/<tag>_<ts>/ref_ws.mat
% status: 0 CONVERGED, 1 FAILED, 2 CRASH (message in `error`); validity: 0 VALID, 1 DISPATCH_INVALID,
% 2 DERIVED_INPUT, -1 not converged. Every row runs inside try/catch; loop caps bound the time per row.
% Drivers: ies134/refv1.py `census` (portable, Python timeout) or scan/ref_batch_launch.sh (Linux servers).
addpath(fileparts(mfilename('fullpath')));
ref_v1_setup();
if nargin < 5, ws_dir = ''; end
I = load(inputs_mat);
rows = read_rows(rows_file, 'rows_file');
save_rows = [];
if nargin >= 6 && ~isempty(save_file), save_rows = read_rows(save_file, 'save_file'); end
[cfg0, cfg_json] = ref_v1_cfg_from_spec(spec, '', 1);
cols = [{'row', 'ts', 'status', 'validity', 'fail_reasons'}, ref_v1_summary(), {'wall_s', 'error'}];
fid = fopen(out_csv, 'w');
fprintf(fid, '%s\n', strjoin(cols, ','));
fprintf(fid, '# cfg %s\n', cfg_json);
for r = rows
  t0 = tic;
  ts = strtrim(I.ts(r, :));
  cfg = cfg0;
  cfg.rows = struct('P', I.P(r, :), 'Q', I.Q(r, :), 'H', I.H(r, :), 'G', I.G(r, :), 'C', I.C(r, :), ...
                    'WT', I.WT(r, :), 'PV', I.PV(r, :));
  try
    S = ref_v1_engine(cfg);
    [~, num, info] = ref_v1_summary(S);
    st = double(~strcmp(info.status, 'CONVERGED'));
    fprintf(fid, '%d,%s,%d,%d,%s', r, ts, st, info.validity_code, strrep(info.fail_reasons, ',', ';'));
    fprintf(fid, ',%.17g', num);
    fprintf(fid, ',%.4f,\n', toc(t0));
    if any(save_rows == r) && ~isempty(ws_dir)
      d = fullfile(ws_dir, sprintf('%s_%s', I.tag, regexprep(ts, '[-: ]', '')));
      S.ref_cfg_json = cfg_json; S.ref_wall_s = toc(t0);
      S.ref_row = r; S.ref_ts = ts; S.ref_inputs_tag = I.tag;
      ref_v1_save(fullfile(d, 'ref_ws.mat'), S);
    end
  catch err
    msg = regexprep(err.message, '[,\n\r]', ' ');
    fprintf(fid, '%d,%s,2,-1,CRASH%s,%.4f,%s\n', r, ts, repmat(',', 1, numel(cols) - 7), toc(t0), msg(1:min(end, 200)));
  end
  fflush(fid);
end
fclose(fid);
end

function r = read_rows(path, what)
%READ_ROWS  1-based row indices from a text file (one per line); anything else is an error, never a silent
% misread (a .mat file passed here loads as a struct).
r = load('-ascii', path);
if ~isnumeric(r) || any(r(:) < 1) || any(r(:) ~= fix(r(:)))
  error('ref_v1_batch: %s %s is not a text file of positive row indices', what, path);
end
r = r(:)';
end
