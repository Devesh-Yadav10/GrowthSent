"""Real HTTP services + actual dashboard JS controller executed in Node's VM DOM shim.

No live data, external APIs, dispatch or browser credentials. Requires Node 18+.
"""
from contextlib import ExitStack
import importlib.util
import os
from pathlib import Path
import subprocess
from urllib.request import urlopen

from growthsent_workspace.catalog import Catalog
from growthsent_workspace.storage import initialize

ROOT = Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("ui_test_tools", ROOT / "tests/run-dashboard-ui.py")
ui=importlib.util.module_from_spec(spec)
spec.loader.exec_module(ui)


def test_dashboard_support_approval_and_triage(tmp_path):
    path=tmp_path/"workspace"
    initialize(path)
    catalog=Catalog(path)
    owner=catalog.add_user("ui-check@example.test","isolated-test-pass-2x")
    # Seed the store directly: the public form allows only 12 requests a minute.
    for total in (45,81):
        store=catalog.thread_store(catalog.create_project(owner["id"],f"Range {total}","https://range.example.test")["id"])
        for n in range(1,total+1):
            store.create_thread("apps",f"Synthetic question {n}",f"Visitor {n}","Made-up text.",None,f"synthetic-{n}")
    with ExitStack() as stack:
        port=ui.free_port()
        origin=f"http://127.0.0.1:{port}"
        process=ui.service(stack,"growthsent_workspace.main","--data",path,"serve","--port",port)
        ui.ready(process,lambda:urlopen(origin+"/",timeout=2))
        subprocess.run(["node",str(ROOT/"tests/dashboard-support-flow.cjs")],cwd=ROOT,check=True,
                       env={**os.environ,"GROWTHSENT_TEST_ORIGIN":origin},timeout=60)
