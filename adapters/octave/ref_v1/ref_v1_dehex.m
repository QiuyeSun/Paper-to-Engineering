function v = ref_v1_dehex(v)
%REF_V1_DEHEX  Decode exact float arrays written by ies134/refv1.py.
%   A struct {"f64le": "<hex>", "size": [r c]} becomes an r x c double array: the hex string holds the
%   little-endian IEEE-754 bytes in column-major order. Other structs and cells are decoded recursively;
%   everything else is returned unchanged.
%   Reason: Octave's jsondecode is not correctly rounded (on gpu-host about 1 in 10 random doubles came back
%   1 ulp off), so injected dataset rows sent as JSON numbers would not be bitwise equal to the same rows
%   read from a .mat file or from text.
if isstruct(v)
  if isscalar(v) && isfield(v, 'f64le')
    h = v.f64le;
    if isempty(h)
      x = zeros(0, 1);
    else
      if mod(numel(h), 16) ~= 0, error('ref_v1_dehex: hex length %d is not a multiple of 16', numel(h)); end
      x = typecast(uint8(hex2dec(reshape(h, 2, []).')), 'double');
    end
    sz = double(v.size(:)');
    if numel(sz) == 1, sz = [1 sz]; end
    if prod(sz) ~= numel(x), error('ref_v1_dehex: size [%s] does not match %d values', num2str(sz), numel(x)); end
    v = reshape(x, sz);
    return
  end
  for i = 1:numel(v)
    f = fieldnames(v(i));
    for k = 1:numel(f)
      v(i).(f{k}) = ref_v1_dehex(v(i).(f{k}));
    end
  end
elseif iscell(v)
  for i = 1:numel(v)
    v{i} = ref_v1_dehex(v{i});
  end
end
end
