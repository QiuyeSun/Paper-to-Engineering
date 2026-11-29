function [cfg, cfg_json] = ref_v1_cfg_from_spec(spec, data_dir, abc, extra)
%REF_V1_CFG_FROM_SPEC  Build a ref_v1_config struct from a spec.
%   [cfg, cfg_json] = ref_v1_cfg_from_spec(spec, data_dir, abc, extra)
%   spec      profile name ('asis' | 'legacy' | 'corrected'), a JSON file, JSON text ('{...}') or a struct
%   data_dir  Demo data directory ('' = default: $IES134_DEMO_DIR, else <repository>/legacy/demo_mef)
%   abc       row of the Demo time series (default 1)
%   extra     optional struct whose fields replace those of spec (the driver passes rows/dev this way)
%   Top-level keys: profile (required), classes, q_rule, tight, zg, zg_gas, pf_tol, nstop_report, patch, tol,
%   cap, dev, rows, note (ignored). Any other key is an error, so a misspelt key never runs silently with defaults.
%   Float arrays may be {"f64le": hex, "size": [r c]} objects (exact transport, ref_v1_dehex.m).
if nargin < 2, data_dir = ''; end
if nargin < 3 || isempty(abc), abc = 1; end
if nargin < 4, extra = struct(); end
if isstruct(spec)
  J = spec;
elseif any(strcmp(spec, {'asis', 'legacy', 'corrected'}))
  J = struct('profile', spec);
elseif ~isempty(spec) && spec(1) == '{'
  J = jsondecode(spec);
else
  J = jsondecode(fileread(spec));
end
f = fieldnames(extra);
for k = 1:numel(f), J.(f{k}) = extra.(f{k}); end
J = ref_v1_dehex(J);
known = {'profile', 'classes', 'q_rule', 'tight', 'zg', 'zg_gas', 'pf_tol', 'nstop_report', 'patch', 'tol', 'cap', ...
         'dev', 'rows', 'note'};
f = fieldnames(J);
bad = f(~ismember(f, known));
if ~isempty(bad)
  error('ref_v1_cfg_from_spec: unknown key(s) %s (known: %s)', strjoin(bad', ', '), strjoin(known, ', '));
end
if ~isfield(J, 'profile'), error('ref_v1_cfg_from_spec: key "profile" is required'); end
args = {'abc', abc, 'data_dir', data_dir};
keys = {'classes', 'q_rule', 'tight', 'zg', 'zg_gas', 'pf_tol', 'nstop_report'};
for k = 1:numel(keys)
  if isfield(J, keys{k}), args(end+1:end+2) = {keys{k}, J.(keys{k})}; end
end
if isfield(J, 'classes') && ~iscell(J.classes)        % jsondecode turns ["a","b"] into a cellstr already
  args{find(strcmp(args, 'classes')) + 1} = cellstr(J.classes);
end
structs = {'patch', 'tol', 'cap', 'dev', 'rows'};
for k = 1:numel(structs)
  if isfield(J, structs{k})
    v = J.(structs{k});
    if isempty(v) && ~isstruct(v), v = struct(); end  % JSON {} or [] -> no override
    args(end+1:end+2) = {structs{k}, v};
  end
end
cfg = ref_v1_config(J.profile, args{:});
if isfield(J, 'dev')                                 % jsondecode returns [[a,b],[c,d]] as a 2x2 matrix
  f = fieldnames(cfg.dev);
  for k = 1:numel(f), cfg.dev.(f{k}) = double(cfg.dev.(f{k})); end
end
cfg_json = jsonencode(rmfield(cfg, 'rows'));
end
