function run_ref_v1(data_dir, out_mat, abc_override, spec)
%RUN_REF_V1  Run the ref-v1 engine once and save its workspace (mirrors adapters/octave/run_legacy_demo.m).
%   run_ref_v1(data_dir, out_mat)                  profile 'legacy', abc = 1
%   run_ref_v1(data_dir, out_mat, abc, profile)    profile 'asis' | 'legacy' | 'corrected'
%   run_ref_v1(data_dir, out_mat, abc, 'cfg.json') JSON object with ref_v1_config options:
%       {"profile": "corrected", "classes": [...], "tight": true, "q_rule": "static_ratio",
%        "patch": {"NDC": false}, "tol": {"H": 1e-9}, "cap": {"H": 1000}, "zg": 1e-3, "zg_gas": 1e-3,
%        "dev": {"EB": [[0.1,0.1],[0,0]], ...}, "rows": {"H": [...], ...}, "note": "..."}
%   data_dir '' reads the original Demo data: $IES134_DEMO_DIR, else <repository>/legacy/demo_mef.
%   MATPOWER_ROOT must be set. The cross-platform Python driver is ies134/refv1.py (python -m ies134.refv1).
%   The saved file holds the legacy workspace names (readable by ies134eval and scan/summarize_one.py)
%   plus ref_flags, ref_meta, ref_cfg_json and ref_wall_s.
addpath(fileparts(mfilename('fullpath')));
ref_v1_setup();
if nargin < 3 || isempty(abc_override), abc_override = 1; end
if nargin < 4 || isempty(spec), spec = 'legacy'; end
[cfg, cfg_json] = ref_v1_cfg_from_spec(spec, data_dir, abc_override);
t0 = tic;
S = ref_v1_engine(cfg);
S.ref_wall_s = toc(t0);
S.ref_cfg_json = cfg_json;
S.ctx_out_mat = out_mat;
ref_v1_save(out_mat, S);
fprintf('ref-v1 %s abc=%d status=%s validity=%s Iter C/H/G=%d/%d/%d wall=%.2fs -> %s\n', cfg.profile, cfg.abc, ...
        S.ref_flags.status, S.ref_flags.validity, S.Iter_C, S.Iter_H, S.Iter_G, S.ref_wall_s, out_mat);
end
