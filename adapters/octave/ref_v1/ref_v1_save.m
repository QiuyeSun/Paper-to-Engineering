function ref_v1_save(out_mat, S)
%REF_V1_SAVE  Save a ref-v1 result S as a v7 .mat file under the legacy workspace names.
%   MATPOWER option objects, function handles and non-cellstr cells are not portable and are dropped; the
%   saved file is readable by ies134eval, scan/ref_*.py and scipy.io.loadmat.
f = fieldnames(S);
for k = 1:numel(f)
  v = sanitize_value(S.(f{k}));
  if isempty(v) && ~isnumeric(v) && ~ischar(v), S = rmfield(S, f{k}); else, S.(f{k}) = v; end
end
out_dir = fileparts(out_mat);
if ~isempty(out_dir) && ~exist(out_dir, 'dir'), mkdir(out_dir); end
save('-v7', out_mat, '-struct', 'S');
end

function out = sanitize_value(v)
% Keep plain numeric/char/struct data; MATPOWER option objects and function handles are not portable.
if isobject(v) || isa(v, 'function_handle')
  out = [];
elseif isstruct(v)
  out = struct();
  if numel(v) ~= 1, out = []; return; end
  f = fieldnames(v);
  for i = 1:numel(f)
    x = sanitize_value(v.(f{i}));
    if ~(isempty(x) && ~isnumeric(x) && ~ischar(x)), out.(f{i}) = x; end
  end
elseif iscell(v)
  if iscellstr(v), out = v; else, out = []; end
elseif isnumeric(v) || islogical(v) || ischar(v)
  out = v;
else
  out = [];
end
end
