"""paperflow.app: the web interface (T6) of the paper-reproduction platform.

    ai4r-ui --root DIR [--repo CHECKOUT] [--port 8501]     start the worker and the Streamlit interface
    python -m paperflow.app.worker --root DIR [--once]      the worker alone (runs the queued pipeline steps)

The interface only writes requests (DIR/queue/) and uploads (DIR/uploads/); the worker is the only writer of job
records (DIR/jobs/) and runs the existing resumable command-line steps (python -m paperflow.repro, paperflow.read,
paperflow.plot) from the repository checkout.  Run directories are read, never written, by the interface.
Modules: paths (root layout, settings, secrets), jobqueue (requests and job records), plans (step lists), steps
(how one step runs), worker, views (page logic without Streamlit), ui (the Streamlit pages), launcher (ai4r-ui).
"""
__version__ = "0.1.0"
