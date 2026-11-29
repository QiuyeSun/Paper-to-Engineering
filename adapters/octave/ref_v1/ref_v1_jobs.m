function ref_v1_jobs(jobs_json, progress_jsonl)
%REF_V1_JOBS  Run a list of ref-v1 jobs in one Octave process (driver: ies134/refv1.py run / batch).
%   ref_v1_jobs(jobs_json, progress_jsonl)
%   jobs_json  {"data_dir": "<Demo dir or empty>", "skip": <n jobs already done>,
%               "jobs": [{"id": "...", "spec": {...} | "<profile or JSON file>", "abc": 1,
%                         "rows": {...}, "dev": {...}, "out_mat": "<path or empty>"}, ...]}
%              rows/dev (and any float array of spec) may be {"f64le": hex, "size": [r c]} (ref_v1_dehex.m)
%   progress_jsonl  one JSON line per job is appended and flushed as soon as the job ends:
%              {"id", "index", "ok", "status", "validity", "fail_reasons", "summary": {ref_v1_summary columns},
%               "flags": ref_flags, "meta": {...}, "cfg_json", "out_mat", "wall_s", "error"}
%   Doubles are written exactly (ref_v1_jsonline.m). The driver enforces a per-job timeout by watching this
%   file and restarts the process with "skip" set past a job that timed out or crashed Octave.
addpath(fileparts(mfilename('fullpath')));
ref_v1_setup();
J = jsondecode(fileread(jobs_json));
jobs = J.jobs;
if isstruct(jobs), jobs = num2cell(jobs); end
data_dir = '';
if isfield(J, 'data_dir') && ~isempty(J.data_dir), data_dir = J.data_dir; end
skip = 0;
if isfield(J, 'skip') && ~isempty(J.skip), skip = J.skip; end
fid = fopen(progress_jsonl, 'a');
if fid < 0, error('ref_v1_jobs: cannot open %s', progress_jsonl); end
for k = skip + 1:numel(jobs)
  job = jobs{k};
  t0 = tic;
  rec = struct('id', '', 'index', k, 'ok', false, 'status', 'ERROR', 'validity', '', 'fail_reasons', '');
  try
    rec.id = job.id;
    abc = 1;
    if isfield(job, 'abc') && ~isempty(job.abc), abc = job.abc; end
    extra = struct();
    for f = {'rows', 'dev'}
      if isfield(job, f{1}) && isstruct(job.(f{1})), extra.(f{1}) = job.(f{1}); end
    end
    [cfg, cfg_json] = ref_v1_cfg_from_spec(job.spec, data_dir, abc, extra);
    S = ref_v1_engine(cfg);
    S.ref_wall_s = toc(t0);
    S.ref_cfg_json = cfg_json;
    S.ref_job_id = job.id;
    [names, vals, info] = ref_v1_summary(S);
    rec.ok = true;
    rec.status = info.status;
    rec.validity = info.validity;
    rec.fail_reasons = info.fail_reasons;
    rec.summary = cell2struct(num2cell(vals(:)), names(:), 1);
    rec.flags = S.ref_flags;
    M = S.ref_meta;
    rec.meta = struct('engine', M.engine, 'engine_sha256', M.engine_sha256, 'profile', M.profile, ...
                      'abc', M.abc, 'data_dir', M.data_dir, 'patches_on', {M.patches_on}, ...
                      'rows_overridden', {M.rows_overridden}, 'q_rule', M.q_rule, 'topology', M.topology, ...
                      'kgs', M.kgs, 'pf_tol', M.pf_tol, 'gas_pressure_basis', M.gas_pressure_basis, ...
                      'tol', M.tol, 'cap', M.cap, 'zg', M.zg, 'nstop_report', M.nstop_report, ...
                      'classes', {M.classes}, 'engine_wall_s', M.wall_s);
    rec.cfg_json = cfg_json;
    rec.out_mat = '';
    if isfield(job, 'out_mat') && ~isempty(job.out_mat)
      ref_v1_save(job.out_mat, S);
      rec.out_mat = job.out_mat;
    end
  catch err
    rec.ok = false;
    rec.status = 'ERROR';
    rec.error = err.message;
    rec.error_id = err.identifier;
  end
  rec.wall_s = toc(t0);
  fprintf(fid, '%s\n', ref_v1_jsonline(rec));
  fflush(fid);
end
fclose(fid);
end
