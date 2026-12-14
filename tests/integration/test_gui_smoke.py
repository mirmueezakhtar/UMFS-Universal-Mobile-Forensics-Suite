"""Opens the main window offscreen and refreshes every page with and without case data."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from backend.acquisition.manager import AcquisitionManager
from tests.conftest import make_case
from tests.fixtures.synthetic_ios_backup import build_backup


def test_all_pages_render(qtbot, env, tmp_path):
    from desktop.ui import theme
    from desktop.ui.context import AppContext
    from desktop.ui.main_window import NAV, MainWindow

    qtbot_app = qtbot  # noqa: F841
    ctx = AppContext(env["settings"], env["db"], env["user"])
    win = MainWindow(ctx)
    qtbot.addWidget(win)
    win.show()
    for _s, key, *_ in NAV:          # empty state, no case
        win.go(key)

    s, user = env["session"], env["user"]
    case = make_case(s, user)
    mgr = AcquisitionManager(env["db"], env["store"], env["settings"])
    job = mgr.create_job(s, case=case, user=user, method="ios_backup_import", device_id=None, authorization_id=None,
                         options={"path": str(build_backup(tmp_path / "src"))})
    mgr.run(job.id, user.id, lambda p, m: None, lambda: False)
    ctx.cases_changed.emit()
    ctx.set_case(case.id)
    for _s, key, *_ in NAV:          # populated state
        win.go(key)
    assert win.pages["messages"].table.model_.rowCount() == 2
    assert win.pages["contacts"].table.model_.rowCount() == 1
    assert win.pages["calls"].table.model_.rowCount() == 2
    assert win.pages["timeline"].table.model_.rowCount() >= 5
    explorer = win.pages["explorer"]
    win.go("explorer")
    assert explorer.table.model_.rowCount() >= 8
    first = explorer.table.model_.payloads[0]
    win._show_item(first)
    assert explorer.table.current_payload() == first
    win.pages["search"].q.setText("SYNTHETIC")
    win.pages["search"]._search()
    assert win.pages["search"].table.model_.rowCount() >= 2
    from backend.recovery.engine import run_recovery
    summary = run_recovery(s, env["store"], case.id, user)
    assert summary["databases_examined"] >= 4
    win.go("deleted")
    assert win.pages["deleted"].counts.model_.rowCount() == 5
    win.monitor.stop()
    win.monitor.wait(5000)
    ctx.busy = False
    win.close()
