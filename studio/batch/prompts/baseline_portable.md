The package in `out/` (a validated IES134 class baseline, see `out/README.md`) must become PORTABLE. It will be copied
ALONE to `kit/ies134/baselines/{BID}/` and into each paper's `ies134/kit/baselines/{BID}/`; neither `ref/` nor this
folder's `kit/` will be next to it. At present it fails there with:

{ERROR}

Make it self-contained without changing any numerical method, setting or result:
- copy every piece of `ref/` code it uses into `out/` (e.g. `out/_vendor/`) and import it from there;
- replace imports like `from out.x import y` / `import out.x` with imports that work when `out/`'s directory itself is
  on `sys.path` (every module may assume that; the files already start with a shim that puts the package directory and
  the kit directory on `sys.path`);
- locate the kit only by walking up from `Path(__file__).resolve().parents` to the first directory that holds
  `ies134kit.py`; never use fixed parent depths, absolute paths, the working directory, `kit/ies134/...` joined to
  the package's parent, or `../ref`;
- keep `out/cache/` as is (cached references must stay valid).
Then prove it: copy `out/` to a temporary folder laid out as `<tmp>/ies134/kit/` (copy of `kit/ies134` without its
`baselines/`) + `<tmp>/ies134/kit/baselines/{BID}/`, and from a different working directory run
`import baseline, reference; reference.reference(<one scenario>, cached=True)` and a quick `baseline.run(<scenario>)`
(or the cheapest documented call). Record the commands and results in `out/PORTABILITY.md`. Python {PYTHON}; no network.
Reply with one line: portable yes/no.
