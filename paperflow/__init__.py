"""paperflow: the AI4R paper pipeline (read a paper -> reproduce its method -> verify on IES-134 -> plot).

Subpackages: read (step 1, paper -> parameter table with provenance); plot (step 4, a paper's figure style + IES-Results
packages -> figures with provenance; no paper numbers).  literature/manifest_public.json is the
public list of the private literature pack (citations, DOIs, hashes; no PDFs or full text).
"""
