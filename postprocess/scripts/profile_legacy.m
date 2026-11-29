% Profile one unmodified legacy abc=1 run (Octave function-level profiler).
% Usage: octave --eval "addpath(LEGACY); addpath(THIS_DIR); profile_legacy(DEMO_SCRATCH, OUT_DIR)"
function profile_legacy(demo_dir, out_dir)
  if ~exist(out_dir, 'dir'), mkdir(out_dir); end
  profile clear; profile on;
  run_legacy_demo(demo_dir, fullfile(out_dir, 'legacy_ws_profiled.mat'));
  profile off;
  p = profile('info');
  T = p.FunctionTable;
  [~, order] = sort([T.TotalTime], 'descend');
  fid = fopen(fullfile(out_dir, 'profile_top.csv'), 'w');
  fprintf(fid, 'function,total_time_s,num_calls,is_recursive\n');
  for k = order(1:min(40, numel(order)))
    fprintf(fid, '"%s",%.6f,%d,%d\n', T(k).FunctionName, T(k).TotalTime, T(k).NumCalls, T(k).IsRecursive);
  end
  fclose(fid);
end
