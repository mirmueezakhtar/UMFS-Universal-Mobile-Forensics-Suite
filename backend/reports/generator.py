"""Forensic report generation (PDF via ReportLab, plus CSV and JSON exports)."""
from __future__ import annotations

import csv
import json
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.core.config import APP_FULL_NAME, APP_VERSION
from backend.core.timeutil import display, utcnow
from backend.database.models import (AcquisitionJob, AcquisitionSource, Authorization, CallLog, Case, Contact,
                                     CustodyEvent, Device, EvidenceItem, IntegrityCheck, Message, Report, User)
from backend.evidence.store import sha256_file


def _case_data(session: Session, case: Case) -> dict:
    jobs = session.scalars(select(AcquisitionJob).where(AcquisitionJob.case_id == case.id)
                           .order_by(AcquisitionJob.id)).all()
    auths = session.scalars(select(Authorization).where(Authorization.case_id == case.id)).all()
    device_ids = {j.device_id for j in jobs if j.device_id} | {a.device_id for a in auths}
    devices = [session.get(Device, d) for d in device_ids]
    items = session.scalars(select(EvidenceItem).where(EvidenceItem.case_id == case.id)
                            .order_by(EvidenceItem.id)).all()
    by_class = dict(session.execute(select(EvidenceItem.classification, func.count())
                                    .where(EvidenceItem.case_id == case.id)
                                    .group_by(EvidenceItem.classification)).all())
    by_cat = dict(session.execute(select(EvidenceItem.category, func.count())
                                  .where(EvidenceItem.case_id == case.id).group_by(EvidenceItem.category)).all())
    checks = session.scalars(select(IntegrityCheck).join(EvidenceItem, IntegrityCheck.item_id == EvidenceItem.id)
                             .where(EvidenceItem.case_id == case.id)).all()
    custody = session.scalars(select(CustodyEvent).where(CustodyEvent.case_id == case.id, CustodyEvent.item_id.is_(None))
                              .order_by(CustodyEvent.timestamp)).all()
    return {"jobs": jobs, "auths": auths, "devices": devices, "items": items, "by_class": by_class,
            "by_cat": by_cat, "checks": checks, "custody": custody,
            "counts": {"contacts": session.scalar(select(func.count(Contact.id)).where(Contact.case_id == case.id)),
                       "messages": session.scalar(select(func.count(Message.id)).where(Message.case_id == case.id)),
                       "calls": session.scalar(select(func.count(CallLog.id)).where(CallLog.case_id == case.id))}}


def _record(session: Session, case: Case, user: User, fmt: str, path: Path) -> Report:
    rep = Report(case_id=case.id, report_format=fmt, path=str(path), sha256=sha256_file(path), generated_by_id=user.id)
    session.add(rep)
    session.add(CustodyEvent(case_id=case.id, event_type="reported", actor_id=user.id,
                             description=f"{fmt.upper()} report generated: {path.name} sha256={rep.sha256}"))
    session.commit()
    return rep


def export_json(session: Session, case: Case, user: User, path: Path) -> Report:
    d = _case_data(session, case)
    out = {
        "generator": f"{APP_FULL_NAME} {APP_VERSION}", "generated_at": utcnow().isoformat() + "Z",
        "generated_by": user.username,
        "case": {"number": case.case_number, "title": case.title, "description": case.description,
                 "agency": case.agency, "status": case.status, "lead": case.lead_investigator.full_name},
        "devices": [{"platform": dv.platform, "serial": dv.serial, "manufacturer": dv.manufacturer, "model": dv.model,
                     "os_version": dv.os_version, "details": json.loads(dv.details_json or "{}")} for dv in d["devices"]],
        "authorizations": [{"type": a.authority_type, "reference": a.reference, "granted_by": a.granted_by,
                            "scope": a.scope, "recorded_at": a.recorded_at.isoformat() + "Z"} for a in d["auths"]],
        "acquisitions": [{"uid": j.uid, "method": j.method, "category": j.category, "status": j.status,
                          "started_at": j.started_at.isoformat() + "Z" if j.started_at else None,
                          "completed_at": j.completed_at.isoformat() + "Z" if j.completed_at else None,
                          "coverage": json.loads(j.coverage_json or "{}")} for j in d["jobs"]],
        "evidence": [{"uid": i.uid, "name": i.name, "category": i.category, "classification": i.classification,
                      "device_path": i.device_path, "size": i.size, "sha256": i.sha256,
                      "source_modified": i.source_modified.isoformat() + "Z" if i.source_modified else None}
                     for i in d["items"]],
    }
    path.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    return _record(session, case, user, "json", path)


def export_csv(session: Session, case: Case, user: User, path: Path) -> Report:
    d = _case_data(session, case)
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["uid", "name", "category", "classification", "device_path", "size", "sha256",
                    "source_modified_utc", "acquired_at_utc", "acquisition_job"])
        for i in d["items"]:
            w.writerow([i.uid, i.name, i.category, i.classification, i.device_path, i.size, i.sha256,
                        i.source_modified.isoformat() if i.source_modified else "", i.acquired_at.isoformat(),
                        i.job.uid])
    return _record(session, case, user, "csv", path)


def generate_pdf(session: Session, case: Case, user: User, path: Path, max_inventory: int = 500) -> Report:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    d = _case_data(session, case)
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Heading1"], textColor=colors.HexColor("#0B1F3A"))
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=colors.HexColor("#1E5EFF"))
    body = ParagraphStyle("b", parent=ss["BodyText"], fontSize=9, leading=12)
    small = ParagraphStyle("s", parent=body, fontSize=7.5, leading=9.5)

    def P(t, st=body):
        return Paragraph(str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"), st)

    def table(rows, widths=None, st=small):
        t = Table([[P(c, st) for c in r] for r in rows], colWidths=widths, repeatRows=1)
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0B1F3A")),
                               ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                               ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#9AA5B1")),
                               ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F1F4F8")])]))
        return t

    tz = "utc"
    s = []
    s += [P(APP_FULL_NAME, ss["Title"]), P("Forensic Examination Report", h1), Spacer(1, 4 * mm)]
    s.append(table([["Field", "Value"], ["Case number", case.case_number], ["Title", case.title],
                    ["Agency", case.agency], ["Status", case.status],
                    ["Lead investigator", case.lead_investigator.full_name],
                    ["Report generated by", f"{user.full_name} ({user.username}) {user.badge_id}"],
                    ["Generated at", display(utcnow(), tz)], ["Software", f"{APP_FULL_NAME} {APP_VERSION}"]],
                   [45 * mm, 125 * mm], body))
    s += [Spacer(1, 3 * mm), P("Description", h2), P(case.description or "—")]

    s.append(P("Devices", h2))
    rows = [["Platform", "Manufacturer / model", "OS", "Serial / UDID", "Details"]]
    for dv in d["devices"]:
        det = "; ".join(f"{k}: {v}" for k, v in json.loads(dv.details_json or "{}").items())
        rows.append([dv.platform, f"{dv.manufacturer} {dv.model}", dv.os_version, dv.serial, det])
    s.append(table(rows, [18 * mm, 35 * mm, 22 * mm, 35 * mm, 60 * mm]) if len(rows) > 1 else P("No device acquisitions."))

    s.append(P("Authorization", h2))
    rows = [["Type", "Reference", "Granted by", "Scope", "Recorded"]]
    for a in d["auths"]:
        rows.append([a.authority_type, a.reference, a.granted_by, a.scope, display(a.recorded_at, tz)])
    s.append(table(rows) if len(rows) > 1 else P("No authorization records."))

    s.append(P("Acquisition methodology and coverage", h2))
    for j in d["jobs"]:
        cov = json.loads(j.coverage_json or "{}")
        s.append(P(f"Job {j.uid} — {j.method} ({j.category}) — status: {j.status.upper()}", body))
        s.append(P(f"Started {display(j.started_at, tz)} · Completed {display(j.completed_at, tz)}", small))
        src_rows = [["Source", "Status", "Items", "Records", "Detail"]]
        for x in cov.get("sources", []):
            src_rows.append([x["name"], x["status"], x["items"], x["records"], x["detail"]])
        if len(src_rows) > 1:
            s.append(table(src_rows, [45 * mm, 16 * mm, 12 * mm, 14 * mm, 83 * mm]))
        for lim in cov.get("limitations", []):
            s.append(P("• Limitation: " + lim, small))
        if cov.get("manifest"):
            s.append(P(f"Evidence manifest SHA-256: {cov['manifest']['sha256']}", small))
        s.append(Spacer(1, 3 * mm))

    s.append(P("Evidence summary", h2))
    rows = [["Measure", "Count"]] + [[f"Category: {k}", v] for k, v in sorted(d["by_cat"].items())]
    rows += [[f"Classification: {k}", v] for k, v in sorted(d["by_class"].items())]
    rows += [["Parsed contacts", d["counts"]["contacts"]], ["Parsed messages", d["counts"]["messages"]],
             ["Parsed call records", d["counts"]["calls"]]]
    s.append(table(rows, [100 * mm, 30 * mm]))
    s.append(P("Classification meanings: existing = present in the acquired source; historical = only in an older "
               "backup; deleted_remnant = actual recoverable remnant; inferred = derived from other evidence; "
               "unverified = requires further examination.", small))

    s.append(P("Integrity verification", h2))
    if d["checks"]:
        res = {}
        for c in d["checks"]:
            res[c.result] = res.get(c.result, 0) + 1
        s.append(P("; ".join(f"{k}: {v}" for k, v in res.items())))
    else:
        s.append(P("No re-verification has been run yet. Acquisition hashes are listed in the inventory."))

    s.append(P("Chain of custody (case-level events)", h2))
    rows = [["Time", "Event", "Actor", "Description"]]
    for c in d["custody"]:
        rows.append([display(c.timestamp, tz), c.event_type, c.actor.username, c.description])
    s.append(table(rows, [32 * mm, 26 * mm, 20 * mm, 92 * mm]) if len(rows) > 1 else P("—"))

    s.append(PageBreak())
    s.append(P("Evidence inventory", h2))
    rows = [["#", "Name", "Category", "Class", "Device path", "Size", "SHA-256"]]
    for n, i in enumerate(d["items"][:max_inventory], 1):
        rows.append([n, i.name, i.category, i.classification, i.device_path, i.size, i.sha256])
    s.append(table(rows, [8 * mm, 28 * mm, 16 * mm, 14 * mm, 40 * mm, 14 * mm, 50 * mm]))
    if len(d["items"]) > max_inventory:
        s.append(P(f"Inventory truncated to {max_inventory} of {len(d['items'])} items; the full inventory is in the "
                   "CSV / JSON export and the evidence manifests.", small))

    s.append(P("General limitations", h2))
    s.append(P("This report covers only data obtained through the acquisition methods listed above. Absence of an "
               "artifact in this report does not prove it never existed on the device. Modern Android and iOS "
               "encryption, application sandboxing and flash-storage TRIM limit logical and backup acquisitions; no "
               "security bypass or exploit was used."))

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.drawString(15 * mm, 10 * mm, f"{case.case_number} · {APP_FULL_NAME} {APP_VERSION}")
        canvas.drawRightString(195 * mm, 10 * mm, f"Page {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=15 * mm,
                            bottomMargin=18 * mm, title=f"UMFS report {case.case_number}", author=user.full_name)
    doc.build(s, onFirstPage=footer, onLaterPages=footer)
    return _record(session, case, user, "pdf", path)
