function s = ref_v1_jsonline(v)
%REF_V1_JSONLINE  One-line JSON text of v with every double written exactly (%.17g).
%   Octave's jsonencode does not always round-trip doubles, so the results returned to ies134/refv1.py are
%   written here. Structs -> objects, cellstr/cells -> arrays, char -> string (escaped by jsonencode),
%   logical -> true/false, numeric scalars/vectors -> numbers/arrays, matrices -> arrays of rows.
%   NaN, Inf and -Inf are written as NaN, Infinity, -Infinity (accepted by Python's json module).
%   Complex values with a non-zero imaginary part become {"re": ..., "im": ...}.
if isstruct(v)
  if numel(v) ~= 1
    c = arrayfun(@ref_v1_jsonline, v, 'UniformOutput', false);
    s = ['[' strjoin(c(:)', ',') ']'];
    return
  end
  f = fieldnames(v);
  parts = cell(1, numel(f));
  for k = 1:numel(f)
    parts{k} = [jsonencode(f{k}) ':' ref_v1_jsonline(v.(f{k}))];
  end
  s = ['{' strjoin(parts, ',') '}'];
elseif ischar(v)
  if size(v, 1) > 1, v = strjoin(cellstr(v)', '\n'); end
  s = jsonencode(v(:)');
elseif iscell(v)
  c = cellfun(@ref_v1_jsonline, v, 'UniformOutput', false);
  s = ['[' strjoin(c(:)', ',') ']'];
elseif islogical(v)
  if isscalar(v)
    if v, s = 'true'; else, s = 'false'; end
  else
    c = arrayfun(@(x) ref_v1_jsonline(x), v(:)', 'UniformOutput', false);
    s = ['[' strjoin(c, ',') ']'];
  end
elseif isnumeric(v)
  if ~isreal(v) && any(imag(v(:)) ~= 0)
    s = ['{"re":' ref_v1_jsonline(real(v)) ',"im":' ref_v1_jsonline(imag(v)) '}'];
    return
  end
  x = double(real(v));
  if isempty(x)
    s = '[]';
  elseif isscalar(x)
    s = num(x);
  elseif isvector(x)
    s = ['[' strjoin(arrayfun(@num, x(:)', 'UniformOutput', false), ',') ']'];
  else
    rows = cell(1, size(x, 1));
    for i = 1:size(x, 1)
      rows{i} = ['[' strjoin(arrayfun(@num, x(i, :), 'UniformOutput', false), ',') ']'];
    end
    s = ['[' strjoin(rows, ',') ']'];
  end
else
  s = 'null';
end
end

function t = num(x)
if isnan(x)
  t = 'NaN';
elseif isinf(x)
  if x > 0, t = 'Infinity'; else, t = '-Infinity'; end
elseif x == fix(x) && abs(x) < 1e15 && ~(x == 0 && 1/x < 0)
  t = sprintf('%d', x);
else
  t = sprintf('%.17g', x);
end
end
