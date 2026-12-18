"""Excel compliance report: sheets, formula injection, parity with the CSV and /reports/overview, RBAC, rate limit."""
import csv
import io
import json
import re
import uuid
import zipfile
from xml.etree import ElementTree as ET

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def _col(ref: str) -> int:
    n = 0
    for ch in re.match(r"[A-Z]+", ref).group(0):
        n = n * 26 + ord(ch) - 64
    return n - 1


def read_xlsx(content: bytes) -> tuple[dict[str, list[list]], dict[str, str]]:
    """{sheet name: rows of cell values} and {sheet name: raw XML}, without any third-party reader."""
    z = zipfile.ZipFile(io.BytesIO(content))
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        shared = ["".join(t.text or "" for t in si.iter(f"{{{NS['m']}}}t"))
                  for si in ET.fromstring(z.read("xl/sharedStrings.xml"))]
    sheets, raw = {}, {}
    for s in wb.find("m:sheets", NS):
        xml = z.read("xl/" + rels[s.get(REL)]).decode()
        raw[s.get("name")] = xml
        rows = []
        for row in ET.fromstring(xml).iter(f"{{{NS['m']}}}row"):
            cells: dict[int, object] = {}
            for c in row.findall("m:c", NS):
                t, v = c.get("t"), c.find("m:v", NS)
                if t == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter(f"{{{NS['m']}}}t"))
                elif t == "s":
                    val = shared[int(v.text)]
                elif v is not None:
                    val = float(v.text)
                else:
                    val = None
                cells[_col(c.get("r"))] = val
            rows.append([cells.get(i) for i in range(max(cells) + 1)] if cells else [])
        sheets[s.get("name")] = rows
    return sheets, raw


def _seed():
    from app.database import SessionLocal
    from app.models.account import Account
    from datetime import datetime, timedelta, timezone

    from app.models.inventory import Resource, ResourceEvent, ScanRun
    from app.models.remediation import Proposal
    from app.models.taxonomy import TagDimension, TagRule

    db = SessionLocal()
    try:
        for key in ("Env", "Owner"):
            if not db.query(TagDimension).filter_by(key=key).first():
                db.add(TagDimension(id=str(uuid.uuid4()), key=key, label=key))
        acc = Account(id=str(uuid.uuid4()), name=f"xl-{uuid.uuid4().hex[:6]}", aws_account_id="999988887777")
        db.add(acc)
        rows = []
        for i in range(5):
            bad = i < 2
            viol = [{"code": "missing", "key": "Owner", "severity": "high", "message": "Tag 'Owner' is missing."}] if bad else []
            if i == 1:
                viol.append({"code": "invalid_value", "key": "Env", "severity": "medium", "message": "x",
                             "current": "=1+1", "expected": ["prod", "dev"]})
            r = Resource(id=str(uuid.uuid4()), arn=f"arn:aws:s3:::xl-{acc.id[:8]}-{i}", account_id=acc.id,
                         aws_account_id="999988887777", region="eu-west-1", service="s3", resource_type="s3:bucket",
                         resource_id=str(i), name=f"=HYPERLINK(\"http://x\")-{i}",
                         tags_json=json.dumps({"Env": "=1+1" if i == 1 else "prod"}), compliant=not bad,
                         score=40 if bad else 100, violations_json=json.dumps(viol),
                         violation_keys="," + ",".join(v["key"] for v in viol) + "," if viol else "",
                         warnings_json=json.dumps([{"code": "missing", "key": "CostCenter", "message": "m"}] if i == 2 else []),
                         managed_by="iac" if i == 3 else None, waived=i == 4,
                         waiver_reason="token=abcdef123456 accepted" if i == 4 else None, waiver_by="alice",
                         waiver_until=datetime(2020, 1, 1, tzinfo=timezone.utc) if i == 4 else None)
            rows.append(r)
        db.add_all(rows)
        db.add(Proposal(resource_id=rows[0].id, arn=rows[0].arn, source="rule", status="pending",
                        changes_json=json.dumps([{"key": "Owner", "from": None, "to": "team-a"}]), confidence=0.9))
        db.add(ResourceEvent(resource_id=rows[0].id, kind="regression", actor="arn:aws:iam::999988887777:user/bob",
                             actor_source="cloudtrail", tool="console", before_tags_json=json.dumps({"Env": "prod", "Owner": "team-a"}),
                             after_tags_json=json.dumps({"Env": "prod"}), detail_json=json.dumps({"removed_keys": ["Owner"]})))
        fix = ResourceEvent(id=str(uuid.uuid4()), resource_id=rows[1].id, kind="remediated", actor="agent:nightly",
                            actor_source="tagrail", tool="tagrail", at=datetime.now(timezone.utc))
        db.add_all([fix, ResourceEvent(resource_id=rows[1].id, kind="regression", at=fix.at - timedelta(hours=5),
                                       closed_at=fix.at, close_cause="remediated", closed_by_event_id=fix.id,
                                       detail_json=json.dumps({"changed_keys": ["Env"]}))])
        db.add(TagRule(name=f"no-test-{acc.id[:6]}", kind="forbidden_value", is_active=False,
                       config_json=json.dumps({"key": "Env", "values": ["test"]})))
        now = datetime.now(timezone.utc)
        db.add(ScanRun(status="success", started_at=now, finished_at=now, account_ids_json=json.dumps([acc.id]),
                       by_account_json=json.dumps({acc.id: {"total": 4, "compliant": 2, "score": 70.0, "name": acc.name}}),
                       by_slice_json=json.dumps({f"{acc.id}|s3:bucket": [4, 2, 280.0, 1, 1]}),
                       excluded_json=json.dumps({acc.id: {"ec2:snapshot": {"ec2:snapshot": 7}}})))
        db.commit()
        return acc.id, acc.name
    finally:
        db.close()


def test_compliance_xlsx(client, auth_headers):
    from app.routers import _common

    _common._WINDOWS.clear()
    acc_id, acc_name = _seed()
    r = client.get(f"/api/reports/compliance.xlsx?account_id={acc_id}", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/vnd.openxmlformats")
    sheets, raw = read_xlsx(r.content)
    assert list(sheets) == ["Lisez-moi", "Synthèse", "Comptes", "Types", "Causes", "Tags manquants", "Détail ressources",
                            "Exemptions et exclusions", "Régressions", "Tendances", "Référentiel"]
    assert all("<f>" not in x for x in raw.values())  # no formula anywhere: '=1+1' stays text

    # Detail = CSV rows for the same filter; the injected values are plain strings.
    detail = sheets["Détail ressources"]
    csv_rows = list(csv.reader(io.StringIO(
        client.get(f"/api/inventory/export.csv?account_id={acc_id}", headers=auth_headers).text.lstrip("﻿"))))
    assert len(detail) == len(csv_rows) == 6
    head = detail[0]
    by_arn = {row[0]: dict(zip(head, row)) for row in detail[1:]}
    one = by_arn[f"arn:aws:s3:::xl-{acc_id[:8]}-1"]
    assert one["Env"] == "=1+1" and one["Conforme"] == "Non"
    assert "Owner absent" in one["Causes"] and "Env = « =1+1 » non autorisé" in one["Causes"]
    assert by_arn[f"arn:aws:s3:::xl-{acc_id[:8]}-0"]["Correction proposée"] == "Owner: ∅ → team-a"
    assert by_arn[f"arn:aws:s3:::xl-{acc_id[:8]}-2"]["Conforme"] == "Toléré"
    waived = by_arn[f"arn:aws:s3:::xl-{acc_id[:8]}-4"]
    assert waived["Conforme"] == "Exempté" and "abcdef123456" not in (waived["Exemption"] or "")

    # Summary = /reports/overview for the same scope.
    k = client.get(f"/api/reports/overview?account_id={acc_id}", headers=auth_headers).json()["kpis"]
    tiles = dict(zip(sheets["Synthèse"][0], sheets["Synthèse"][1]))
    assert round(tiles["Taux de conformité"] * 100, 1) == k["compliance_rate"] == 50.0
    assert round(tiles["Score moyen"], 1) == k["score"]
    assert tiles["Ressources"] == k["total"] and tiles["Non conformes"] == k["non_compliant"]
    assert tiles["Exemptées"] == k["waived"] == 1 and tiles["Tolérées"] == 1

    accounts = sheets["Comptes"]
    row = dict(zip(accounts[0], accounts[1]))
    assert row["Compte"] == acc_name and row["ID AWS"] == "999988887777" and row["Part IaC"] == 0.25

    causes = {(c[0], c[1]): dict(zip(sheets["Causes"][0], c)) for c in sheets["Causes"][1:]}
    owner = causes[("Owner", "missing")]
    assert owner["Ressources"] == 2 and owner["% du parc"] == 0.5 and owner["Corrections proposées"] == 1
    assert owner["Comment corriger"]
    env = causes[("Env", "invalid_value")]
    assert env["Valeurs fautives (5 premières)"] == "Env==1+1 (1)" and env["Valeur attendue"] == "prod, dev"
    missing = {m[0]: m for m in sheets["Tags manquants"][1:]}
    assert missing["Owner"][1:4] == [2, 0, 0]

    # Waivers and exclusions: the configured exclusion with its skipped count; the waiver, reason masked, expiry kept.
    wsheet = sheets["Exemptions et exclusions"]
    excl = next(r for r in wsheet if r and r[0] == "ec2:snapshot")
    assert excl[3] == 7 and excl[4] == 1
    head = next(r for r in wsheet if r and r[0] == "ARN")
    w = dict(zip(head, next(r for r in wsheet if r and r[0] == f"arn:aws:s3:::xl-{acc_id[:8]}-4")))
    assert w["Origine"] == "humaine" and "abcdef123456" not in w["Raison"] and w["Par"] == "alice" and w["Échéance"]

    reg = sheets["Régressions"]
    g = dict(zip(reg[0], next(r for r in reg if r[4] == f"arn:aws:s3:::xl-{acc_id[:8]}-0")))
    assert g["Compte"] == acc_name and g["Auteur"].endswith("user/bob") and g["Tags supprimés"] == "Owner"
    assert g["Restaurable"] == "Oui" and g["État"].startswith("Restaurable")  # Owner may be an enum in other tests
    assert g["Statut"] == "Ouverte" and not g.get("Fermée le")
    c = dict(zip(reg[0], next(r for r in reg if r[4] == f"arn:aws:s3:::xl-{acc_id[:8]}-1")))
    assert c["Statut"] == "Fermée" and c["Cause"] == "Corrigée par Tagrail" and c["Fermée par"].startswith("Agent Tagrail")
    assert c["Acteur de fermeture"] == "agent:nightly" and round(c["Durée (j)"], 1) == 0.2
    summary = sheets["Synthèse"]
    at = next(i for i, r in enumerate(summary) if r and r[0] == "Ouvertes")
    block = dict(zip(summary[at], summary[at + 1]))
    assert block["Ouvertes"] == 1 and block["Fermées"] == 1 and block["Corrigée par Tagrail"] == 1
    assert block["Corrigées par Tagrail"] == 1.0

    # Trends: 3 lines per account; the summary sparklines read the rate line of this sheet.
    from datetime import datetime, timezone

    day = sheets["Tendances"][0].index(datetime.now(timezone.utc).date().isoformat())
    tr = [r + [None] * (day + 1 - len(r)) for r in sheets["Tendances"][1:] if r[0] == acc_name]
    assert [r[2] for r in tr] == ["Taux", "Score", "Part IaC"] and [r[day] for r in tr] == [0.5, 70, 0.25]
    assert "<x14:sparkline>" in raw["Synthèse"] and "Tendances!D" in raw["Synthèse"]

    taxo = sheets["Référentiel"]
    rule = next(r for r in taxo if r and r[0] == f"no-test-{acc_id[:6]}")
    assert rule[3] == "Env ne doit pas valoir : test" and rule[6] == "Non"
    assert any(r and r[0] == "Owner" for r in taxo)

    # English labels; optional sheets can be left out.
    en = client.get(f"/api/reports/compliance.xlsx?account_id={acc_id}&lang=en&sheets=causes", headers=auth_headers)
    assert list(read_xlsx(en.content)[0]) == ["Read me", "Summary", "Causes"]

    # Rate limit: 2 per minute per user.
    assert client.get(f"/api/reports/compliance.xlsx?account_id={acc_id}&sheets=types", headers=auth_headers).status_code == 429
    _common._WINDOWS.clear()
    none = client.get(f"/api/reports/compliance.xlsx?account_id={acc_id}&sheets=none", headers=auth_headers)
    assert list(read_xlsx(none.content)[0]) == ["Lisez-moi", "Synthèse"]


def test_compliance_xlsx_requires_export(client, auth_headers):
    from app.database import SessionLocal
    from app.models.user import Permission, Role

    db = SessionLocal()
    try:
        perm = db.query(Permission).filter_by(resource="reports", action="read").one()
        db.add(Role(id=str(uuid.uuid4()), name="reports-ro", label="Reports read-only", permissions=[perm]))
        db.commit()
    finally:
        db.close()
    email = f"xlsx-{uuid.uuid4().hex[:6]}@example.com"
    r = client.post("/api/users", headers=auth_headers, json={"email": email, "username": email.split("@")[0],
                                                              "password": "ReportsRo-Test-123", "role": "reports-ro"})
    assert r.status_code == 201, r.text
    tok = client.post("/api/auth/login", json={"username": email, "password": "ReportsRo-Test-123"}).json()["access_token"]
    assert client.get("/api/reports/compliance.xlsx", headers={"Authorization": f"Bearer {tok}"}).status_code == 403
