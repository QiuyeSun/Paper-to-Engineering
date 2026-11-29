function d = eigs(A, k, sigma, opts)
% Shim used ONLY by vsi_cpf.m: Octave's ARPACK eigs fails ("DNAUPD did not find any eigenvalues")
% on the 218x218 IES134 power-flow Jacobian when MATPOWER runcpf asks for eigs(J,1,'sr',opts)
% to choose the continuation direction.  For this matrix size a dense eig gives the same quantity.
if nargin < 2, k = 6; end
if nargin < 3, sigma = 'lm'; end
e = eig(full(A));
switch lower(sigma)
  case 'sr', [~, i] = sort(real(e), 'ascend');
  case 'lr', [~, i] = sort(real(e), 'descend');
  case 'sm', [~, i] = sort(abs(e), 'ascend');
  otherwise, [~, i] = sort(abs(e), 'descend');
end
d = e(i(1:k));
end
