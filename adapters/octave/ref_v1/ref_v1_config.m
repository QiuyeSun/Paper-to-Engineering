function cfg = ref_v1_config(profile, varargin)
%REF_V1_CONFIG  Configuration struct for the ref-v1 engine (ref_v1_engine.m).
%   cfg = ref_v1_config(profile, 'name', value, ...)
%
%   profile   'asis'      no patch: the arithmetic of legacy MAIN.m (used to verify the refactor)
%             'legacy'    legacy model + classes reporting, assembly, numerical, model_handling
%             'corrected' as 'legacy' + class model (DI-20, DI-21, 1/3.6, CFG topology, Q rule, DI-15/16)
%   options   'classes'   cellstr of enabled patch classes (overrides the profile default)
%             'abc'       row of the Demo time-series matrices (1..4), default 1
%             'data_dir'  directory holding the Demo data files (read-only). Default: environment variable
%                         IES134_DEMO_DIR, else <repository>/legacy/demo_mef
%             'rows'      struct with any of P,Q,H,G,C,WT,PV: replaces row abc in memory
%             'q_rule'    'auto' (default) | 'timeloadQ' | 'static_ratio'
%             'dev'       struct with any of EB (2x2 [H E]), GB (3x2 [H G]), TS (2x1), EC (2x2 [C E]) set points
%             'tight'     true: tolerances 1e-9 (cold, heat, t/h) and 1e-8 (gas, m3/h), larger caps
%             'tol', 'cap' structs with fields C, H, G (and T for tol: heat temperature change, K)
%             'patch'     struct of per-patch logical overrides, e.g. struct('NDC', false)
%             'zg', 'zg_gas' zero-flow guard thresholds (t/h, m3/h); 'pf_tol' MATPOWER pf.tol (patch NPF)
%             'nstop_report' (default true) second half of patch NSTOP: the converged heat state reports the last
%                         hydraulic solve and its thermal step instead of the damped average; false only to
%                         reproduce ref-v1 results from before 2026-10-26 (regression comparison)
%   Unknown field names in rows, dev, tol, cap and patch are errors.
%   Patch IDs and classes are listed in PATCHES.txt; ref_v1_patches() returns the table.
p = inputParser;
p.FunctionName = 'ref_v1_config';
p.addRequired('profile', @(s) ischar(s) && any(strcmp(s, {'asis', 'legacy', 'corrected'})));
p.addParameter('classes', []);
p.addParameter('abc', 1);
p.addParameter('data_dir', '');
p.addParameter('rows', struct());
p.addParameter('q_rule', 'auto', @(s) ischar(s) && any(strcmp(s, {'auto', 'timeloadQ', 'static_ratio'})));
p.addParameter('dev', struct());
p.addParameter('tight', false);
p.addParameter('tol', struct());
p.addParameter('cap', struct());
p.addParameter('patch', struct());
p.addParameter('zg', 1e-3);
p.addParameter('pf_tol', 1e-10);
p.addParameter('zg_gas', 1e-3);
p.addParameter('nstop_report', true);
p.parse(profile, varargin{:});
o = p.Results;
check_fields(o.rows, {'P', 'Q', 'H', 'G', 'C', 'WT', 'PV'}, 'rows');
check_fields(o.dev, {'EB', 'GB', 'TS', 'EC'}, 'dev');
check_fields(o.tol, {'C', 'H', 'G', 'T'}, 'tol');
check_fields(o.cap, {'C', 'H', 'G'}, 'cap');

cfg.engine = 'ref-v1.0';
cfg.profile = profile;
if isempty(o.classes)
  switch profile
    case 'asis',      cfg.classes = {};
    case 'legacy',    cfg.classes = {'reporting', 'assembly', 'numerical', 'model_handling'};
    case 'corrected', cfg.classes = {'reporting', 'assembly', 'numerical', 'model_handling', 'model'};
  end
else
  cfg.classes = cellstr(o.classes);
  cfg.classes = cfg.classes(:)';
end
known = {'reporting', 'assembly', 'numerical', 'model_handling', 'model'};
if ~all(ismember(cfg.classes, known))
  error('ref_v1_config: unknown patch class in {%s}', strjoin(cfg.classes, ', '));
end
if strcmp(profile, 'corrected') && ~any(strcmp(cfg.classes, 'model'))
  error('ref_v1_config: profile corrected requires class model');
end
if ~strcmp(profile, 'corrected') && any(strcmp(cfg.classes, 'model'))
  error('ref_v1_config: class model is only allowed in profile corrected');
end
cfg.abc = o.abc;
if isempty(o.data_dir)
  cfg.data_dir = default_data_dir();
else
  cfg.data_dir = o.data_dir;
end
cfg.data_dir = make_absolute_filename(cfg.data_dir);
need = {'Cdata.m', 'EB_GB_TS_EC.m', 'Edata.m', 'Gdata.m', 'Hdata.m', 'WT_PV_ES_P2G.m'};
for k = 1:numel(need)
  if ~exist(fullfile(cfg.data_dir, need{k}), 'file')
    error('ref_v1:nodata', ['ref_v1_config: Demo data file %s not found in %s. The engine reads the original ' ...
          'Demo data read-only from legacy/demo_mef; set IES134_DEMO_DIR or pass data_dir.'], need{k}, cfg.data_dir);
  end
end
cfg.rows = o.rows;
cfg.q_rule = o.q_rule;
cfg.dev = o.dev;
cfg.zg = o.zg;   % zero-flow guard threshold, t/h
cfg.zg_gas = o.zg_gas;   % gas zero-flow guard threshold, m3/h
cfg.pf_tol = o.pf_tol;   % MATPOWER pf.tol (p.u. mismatch) when patch NPF is on
cfg.nstop_report = logical(o.nstop_report);   % NSTOP part (b): report the last solve, not the damped average

T = ref_v1_patches();
cfg.patch = struct();
for k = 1:size(T, 1)
  cfg.patch.(T{k, 1}) = any(strcmp(cfg.classes, T{k, 2}));
end
f = fieldnames(o.patch);
for k = 1:numel(f)
  if ~isfield(cfg.patch, f{k}), error('ref_v1_config: unknown patch %s', f{k}); end
  cfg.patch.(f{k}) = logical(o.patch.(f{k}));
end
if cfg.patch.N17B && ~cfg.patch.N04
  error('ref_v1_config: N17B (re-orientation before the thermal step) requires N04');
end

% legacy tolerances and caps (MAIN.m:55-56, 152-153, 520-522; the gas loop has no cap)
cfg.tol = struct('C', 0.01, 'H', 0.01, 'G', 0.001, 'T', 1e-4);   % T: heat temperature change, K (NSTOP only)
cfg.cap = struct('C', 100, 'H', 100, 'G', Inf);
if cfg.patch.G18
  cfg.cap.H = 1000;     % guarded: an unconverged loop is flagged, never silent
  cfg.cap.G = 10000;
end
if o.tight
  cfg.tol = struct('C', 1e-9, 'H', 1e-9, 'G', 1e-8, 'T', 1e-10);
  cfg.cap = struct('C', 5000, 'H', 1000, 'G', 20000);
end
f = fieldnames(o.tol);
for k = 1:numel(f), cfg.tol.(f{k}) = o.tol.(f{k}); end
f = fieldnames(o.cap);
for k = 1:numel(f), cfg.cap.(f{k}) = o.cap.(f{k}); end
end

function d = default_data_dir()
%DEFAULT_DATA_DIR  $IES134_DEMO_DIR, else <repository>/legacy/demo_mef (this file is adapters/octave/ref_v1/).
d = getenv('IES134_DEMO_DIR');
if isempty(d)
  repo = fileparts(fileparts(fileparts(fileparts(mfilename('fullpath')))));
  d = fullfile(repo, 'legacy', 'demo_mef');
end
end

function check_fields(s, allowed, what)
if ~isstruct(s), error('ref_v1_config: %s must be a struct', what); end
f = fieldnames(s);
bad = f(~ismember(f, allowed));
if ~isempty(bad)
  error('ref_v1_config: unknown %s field(s) %s (allowed: %s)', what, strjoin(bad', ', '), strjoin(allowed, ', '));
end
end
