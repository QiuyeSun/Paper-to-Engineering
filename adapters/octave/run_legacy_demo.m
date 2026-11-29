function run_legacy_demo(demo_dir, out_mat, abc_override)
% Run the unmodified legacy MAIN.m in a scratch copy and save its workspace.
% MAIN.m calls `clear all`, so all state is passed through a file.
mp = getenv('MATPOWER_ROOT');
addpath(fullfile(mp,'lib'), fullfile(mp,'mips','lib'), fullfile(mp,'mp-opt-model','lib'), fullfile(mp,'mptest','lib'));
set(0, 'DefaultFigureVisible', 'off');
ctx.demo_dir = demo_dir; ctx.out_mat = out_mat;
if nargin < 3, abc_override = []; end
ctx.abc_override = abc_override;
% Per-run context file next to the output, so parallel runs never share state.
ctx_file = [out_mat '.ctx.mat'];
save('-v7', ctx_file, 'ctx');
cd(demo_dir);
src = fileread('MAIN.m');
if ~isempty(abc_override)
  src = regexprep(src, '(?m)^abc=1;', sprintf('abc=%d;', abc_override), 'once');
end
src = regexprep(src, '(?m)^clear all', '%clear all (disabled by runner; state reset by fresh process)', 'once');
% Octave lacks yyaxis; numerical section ends at the plotting block, figures are redrawn downstream.
cut = strfind(src, '%% plot and bar');
if ~isempty(cut), src = src(1:cut(1)-1); end
t0 = tic;
eval(src);
legacy_wall_s = toc(t0);
load(ctx_file, 'ctx');
delete(ctx_file);
legacy_env.octave = OCTAVE_VERSION; legacy_env.matpower = mpver;
figs = findall(0, 'type', 'figure');
for k = 1:numel(figs)
  try
    print(figs(k), fullfile(fileparts(ctx.out_mat), sprintf('legacy_fig%02d.png', double(figs(k)))), '-dpng', '-r110');
  catch err
    fprintf(2, 'fig print failed: %s\n', err.message);
  end
end
close all;
clear figs k src err cut;
% Keep plain numeric/char/struct data; MATPOWER option objects and function handles are not portable.
names = who; S = struct();
for k = 1:numel(names)
  if any(strcmp(names{k}, {'shut', 'ctx'})), continue; end
  v = sanitize_value(eval(names{k}));
  if ~isempty(v) || isnumeric(v), S.(names{k}) = v; end
end
S.ctx_out_mat = ctx.out_mat;
save('-v7', ctx.out_mat, '-struct', 'S');
end

function out = sanitize_value(v)
if isobject(v) || isa(v, 'function_handle')
  out = [];
elseif isstruct(v)
  out = struct();
  if numel(v) ~= 1, out = []; return; end
  f = fieldnames(v);
  for i = 1:numel(f)
    x = sanitize_value(v.(f{i}));
    if ~(isempty(x) && ~isnumeric(x)), out.(f{i}) = x; end
  end
elseif iscell(v)
  if iscellstr(v), out = v; else, out = []; end
elseif isnumeric(v) || islogical(v) || ischar(v)
  out = v;
else
  out = [];
end
end
