from __future__ import annotations

from sqlalchemy import func, select

from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel

from backend.core import tools
from backend.database.models import AcquisitionJob, Case, EvidenceItem
from backend.security.auth import visible_cases_query
from desktop.components.widgets import BasePage, DataTable, StatTile, button, card, h2, label
from desktop.ui import theme

WORKFLOW = ["Connect", "Detect", "Authorize", "Assess", "Acquire", "Analyze", "Verify", "Report"]


class DashboardPage(BasePage):
    title = "Dashboard"
    subtitle = "Laboratory overview: active investigation, connected devices and recent acquisitions."

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.header_actions.addWidget(button("New investigation", lambda: ctx.navigate.emit("new"), True, "new"))

        tiles = QHBoxLayout()
        self.t_cases = StatTile("Open cases", "cases")
        self.t_devices = StatTile("Connected devices", "device")
        self.t_items = StatTile("Evidence items (case)", "explorer")
        self.t_jobs = StatTile("Acquisitions (case)", "acquire")
        for t in (self.t_cases, self.t_devices, self.t_items, self.t_jobs):
            tiles.addWidget(t)
        self.body.addLayout(tiles)

        wf, wl = card()
        wl.addWidget(h2("Investigation workflow"))
        steps = QHBoxLayout()
        for i, s in enumerate(WORKFLOW, 1):
            l = QLabel(f"{i}  {s}")
            l.setStyleSheet(f"background:{theme.SURFACE_2}; border:1px solid {theme.BORDER}; border-radius:14px;"
                            "padding:5px 12px;")
            steps.addWidget(l)
            if i < len(WORKFLOW):
                arrow = QLabel("›")
                arrow.setObjectName("muted")
                steps.addWidget(arrow)
        steps.addStretch()
        wl.addLayout(steps)
        actions = QHBoxLayout()
        actions.addWidget(button("Device Manager", lambda: ctx.navigate.emit("devices"), icon="device"))
        actions.addWidget(button("Acquisition Center", lambda: ctx.navigate.emit("acquisition"), icon="acquire"))
        actions.addWidget(button("Evidence Explorer", lambda: ctx.navigate.emit("explorer"), icon="explorer"))
        actions.addWidget(button("Forensic Reports", lambda: ctx.navigate.emit("reports"), icon="reports"))
        actions.addStretch()
        wl.addLayout(actions)
        self.body.addWidget(wf)

        grid = QGridLayout()
        grid.setSpacing(14)
        dc, dl = card()
        dl.addWidget(h2("Connected devices"))
        self.dev_table = DataTable(["Platform", "Device", "OS", "State", "Lock"], status_column=3)
        self.dev_table.activated_payload.connect(lambda _: ctx.navigate.emit("devices"))
        dl.addWidget(self.dev_table)
        self.dev_warn = label("", "muted", wrap=True)
        dl.addWidget(self.dev_warn)
        jc, jl = card()
        jl.addWidget(h2("Recent acquisitions"))
        self.job_table = DataTable(["Case", "Method", "Status", "Started", "Items"], status_column=2)
        self.job_table.activated_payload.connect(lambda _: ctx.navigate.emit("acquisition"))
        jl.addWidget(self.job_table)
        tc, tl = card()
        tl.addWidget(h2("Forensic tool status"))
        self.tool_table = DataTable(["Tool", "Status", "Location"], status_column=1)
        tl.addWidget(self.tool_table)
        grid.addWidget(dc, 0, 0)
        grid.addWidget(jc, 0, 1)
        grid.addWidget(tc, 1, 0, 1, 2)
        grid.setRowStretch(0, 3)
        grid.setRowStretch(1, 2)
        self.body.addLayout(grid, 1)
        ctx.devices_changed.connect(self._devices)

    def _devices(self) -> None:
        self.t_devices.set_value(len(self.ctx.devices))
        self.dev_table.set_rows([[d.platform.upper(), d.display_name, d.os_version, d.state, d.lock_state]
                                 for d in self.ctx.devices])
        warns = [f"{k}: {v}" for k, v in self.ctx.device_warnings.items()]
        self.dev_warn.setText("Detection notes — " + "; ".join(warns) if warns else "")

    def refresh(self) -> None:
        ctx = self.ctx
        ctx.fresh()
        s = ctx.session
        visible = s.scalars(visible_cases_query(ctx.user)).all()
        self.t_cases.set_value(sum(1 for c in visible if c.status == "open"))
        if ctx.case_id:
            self.t_items.set_value(s.scalar(select(func.count(EvidenceItem.id)).where(EvidenceItem.case_id == ctx.case_id)))
            self.t_jobs.set_value(s.scalar(select(func.count(AcquisitionJob.id)).where(AcquisitionJob.case_id == ctx.case_id)))
        else:
            self.t_items.set_value("—")
            self.t_jobs.set_value("—")
        ids = [c.id for c in visible]
        jobs = s.scalars(select(AcquisitionJob).where(AcquisitionJob.case_id.in_(ids))
                         .order_by(AcquisitionJob.id.desc()).limit(12)).all() if ids else []
        cases = {c.id: c.case_number for c in visible}
        rows = []
        for j in jobs:
            n = s.scalar(select(func.count(EvidenceItem.id)).where(EvidenceItem.job_id == j.id))
            rows.append([cases.get(j.case_id, ""), j.method, j.status, ctx.fmt(j.started_at), n])
        self.job_table.set_rows(rows)
        st = tools.tool_status(ctx.settings)
        self.tool_table.set_rows([[k, "available" if v else "missing", v or "Not found — see Settings / README"]
                                  for k, v in st.items()])
        self._devices()
