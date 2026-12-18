"""Excel compliance report (XlsxWriter, constant_memory): read-me, summary, accounts, types, causes, missing tags, detail,
waivers and exclusions, regressions, trends, taxonomy.

One pass over the resources: the detail sheet is streamed row by row while the other sheets' aggregates are built,
then those sheets are written. Every tag value goes through write_string (no formula, URL or number conversion)."""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime

import xlsxwriter
from xlsxwriter.utility import quote_sheetname, xl_rowcol_to_cell
from sqlalchemy.orm import Query, Session

from ..ai.redact import secrets
from ..models.account import Account
from ..models.inventory import Resource, ScanRun
from ..models.remediation import Proposal
from ..models.taxonomy import TagDimension, TagRule
from . import out_of_scope, regression_report, regression_revert, report_service, waivers
from .rules_engine import SEVERITY_WEIGHT
from .taxonomy_service import load_taxonomy

MAX_DETAIL_ROWS = 100_000
SHEETS = ("readme", "summary", "accounts", "types", "causes", "missing", "resources", "waivers", "regressions", "trends",
          "taxonomy")
OPTIONAL_SHEETS = SHEETS[2:]
MAX_REGRESSIONS = 10_000
VALUE_CODES = ("empty_value",)  # the rest of the per-tag codes count as invalid in "Missing tags"

L = {
    "fr": {
        "sheets": {"readme": "Lisez-moi", "summary": "Synthèse", "accounts": "Comptes", "types": "Types",
                   "causes": "Causes", "missing": "Tags manquants", "resources": "Détail ressources",
                   "waivers": "Exemptions et exclusions", "regressions": "Régressions", "trends": "Tendances",
                   "taxonomy": "Référentiel"},
        "title": "Rapport de conformité des tags AWS",
        "generated": "Généré le", "author": "Auteur", "scope": "Périmètre", "all": "Tous", "accounts": "Comptes",
        "types": "Types de ressources", "period": "Période des tendances", "days": "jours",
        "taxonomy": "Version du référentiel", "last_scan": "Dernier scan", "coverage": "Couverture",
        "scan_cov": "{status}, {accounts} compte(s), {errors} erreur(s)", "none": "aucun",
        "truncated": "Détail limité aux {n} premières lignes (filtrez pour réduire le périmètre).",
        "contents": "Sommaire", "method": "Méthodologie",
        "method_rows": [
            ("Conforme", "La ressource porte tous les tags obligatoires avec une valeur autorisée et respecte les règles croisées."),
            ("Toléré", "Conforme, avec des écarts sur des dimensions en mode « présence » ou « info » (avertissements)."),
            ("Exempté", "Exclue des indicateurs par une exemption (humaine, ou automatique après un échec d'écriture sur AWS)."),
            ("Exclu", "Type de ressource hors périmètre par configuration : absent de l'inventaire et de ce rapport."),
            ("Taux de conformité", "Ressources conformes / ressources non exemptées."),
            ("Score", "100 × (1 − poids des contrôles en échec / poids des contrôles évalués). Poids par sévérité : "
                      + ", ".join(f"{k} {v}" for k, v in SEVERITY_WEIGHT.items()) + ". Moyenne sur les ressources."),
            ("IaC", "Ressource gérée par un outil d'infrastructure as code, détecté par les règles IaC (Paramètres)."),
            ("Couleurs", "Taux < 60 % rouge, 60 à 90 % ambre, ≥ 90 % vert. Dans le détail, tag rouge = en écart, ambre = toléré."),
            ("Régression", "Ressource conforme dont les tags ont changé et qui ne l'est plus (ou correction Tagrail défaite). "
                           "Ouverte tant que la ressource n'est pas redevenue conforme ; fermée quand elle l'est (corrigée hors "
                           "Tagrail, par Tagrail, ou par un changement du référentiel) ou quand elle est supprimée. L'onglet "
                           "Régressions liste toutes les ouvertes, quel que soit leur âge, et les fermées pendant la période."),
        ],
        "kpi": {"rate": "Taux de conformité", "score": "Score moyen", "total": "Ressources", "non_compliant": "Non conformes",
                "tolerated": "Tolérées", "waived": "Exemptées", "accounts": "Comptes"},
        "h": {
            "account": "Compte", "aws_id": "ID AWS", "scan": "Dernier scan", "scan_status": "Statut du scan",
            "total": "Ressources", "compliant": "Conformes", "tolerated": "Tolérées", "non_compliant": "Non conformes",
            "waived": "Exemptées", "rate": "Taux", "score": "Score", "iac": "Part IaC", "delta": "Δ J-7 (points)",
            "trend": "Tendance", "top_tags": "Principaux tags en écart", "type": "Type", "service": "Service",
            "iac_n": "IaC", "manual": "Manuel", "unknown": "Indéterminé", "top_cause": "Cause principale",
            "tag": "Tag", "code": "Code", "resources": "Ressources", "share": "% du parc", "explain": "Explication",
            "values": "Valeurs fautives (5 premières)", "expected": "Valeur attendue", "howto": "Comment corriger",
            "rule": "Règle croisée", "proposals": "Corrections proposées", "missing": "Absent", "empty": "Vide",
            "invalid": "Valeur invalide", "impacted": "Ressources en écart", "arn": "ARN", "region": "Région",
            "name": "Nom", "verdict": "Conforme", "managed": "Gestion", "tool": "Outil IaC", "causes": "Causes",
            "warnings": "Avertissements", "fix": "Correction proposée", "fix_source": "Source", "fix_conf": "Confiance",
            "waiver": "Exemption", "waiver_until": "Échéance",
            "origin": "Origine", "cause": "Cause", "reason": "Raison", "by": "Par", "pattern": "Motif d'exclusion",
            "kind": "Nature", "skipped": "Ressources ignorées", "measured": "Comptes mesurés", "top_types": "Principaux types",
            "date": "Date", "actor": "Auteur", "actor_source": "Source de l'auteur", "removed": "Tags supprimés",
            "changed": "Tags modifiés", "new_violations": "Nouvelles violations", "revertable": "Restaurable",
            "revert_status": "État", "restore": "Restauration", "metric": "Métrique", "key": "Clé", "label": "Libellé",
            "description": "Description", "required": "Obligatoire", "severity": "Sévérité", "enforcement": "Mode",
            "value_type": "Type de valeur", "format": "Format", "case": "Casse", "aliases": "Alias",
            "applies_to": "S'applique à", "parent": "Parent", "default": "Valeur par défaut", "derive": "Dérivée de",
            "n_values": "Valeurs", "sensitive": "Sensible", "active": "Active", "dimension": "Dimension",
            "value": "Valeur", "source": "Source", "rule_name": "Règle", "rule_kind": "Type de règle",
            "rule_text": "Règle en clair",
        },
        "sections": {"exclusions": "Exclusions (types et ARN hors périmètre, d'après le dernier scan de chaque compte)",
                     "waivers": "Exemptions (ressources exclues des indicateurs)", "dimensions": "Dimensions",
                     "rules": "Règles croisées", "values": "Valeurs autorisées"},
        "excl_kind": {"type": "type", "arn": "ARN", "not_found": "introuvable", "config_deleted": "supprimée (AWS Config)",
                      "no_type": "type inconnu"},
        "expired": "Échéance dépassée : la ressource revient dans le périmètre au prochain scan.",
        "revert": {"ok": "Restaurable", "invalid_before": "Restaurable (ancienne valeur hors référentiel)",
                   "conflict": "Conflit (tag modifié depuis)", "superseded": "Dépassée (événement plus récent)",
                   "no_change": "Rien à restaurer", "waived": "Ressource exemptée", "deleted": "Ressource supprimée"},
        "restore": {"pending": "en attente", "restored": "restaurée", "rolled_back": "annulée", "conflict": "conflit",
                    "failed": "échec"},
        "metrics": {"rate": "Taux", "score": "Score", "iac": "Part IaC"},
        "reg": {
            "h": ["Ouverte le", "Statut", "Durée (j)", "Compte", "ARN", "Type", "Région", "Auteur", "Source de l'auteur",
                  "Outil", "Tags supprimés", "Tags modifiés", "Nouvelles violations", "Fermée le", "Cause", "Fermée par",
                  "Acteur de fermeture", "Outil de fermeture", "Indicateurs", "Restaurable", "État", "Restauration"],
            "status": {"open": "Ouverte", "closed": "Fermée"},
            "cause": {"fixed": "Corrigée hors Tagrail", "remediated": "Corrigée par Tagrail",
                      "rescored": "Conforme après changement du référentiel", "deleted": "Ressource supprimée"},
            "closer": {"agent": "Agent Tagrail (pilote auto)", "tagrail_user": "Tagrail (manuel)", "iac": "Propriétaire · IaC",
                       "console": "Propriétaire · Console", "script": "Propriétaire · CLI-SDK", "other": "Autre",
                       "pending": "Attribution en attente", "unknown": "Auteur inconnu", "taxonomy": "Référentiel",
                       "deletion": "Suppression"},
            "flags": {"partial": "Correction partielle", "waived": "Exemptée", "reopened": "Réouverte ×{n}",
                      "recurrent": "Récidive ×{n}", "stale": "Plus scannée"},
            "notes": {"status": "Ouverte : la ressource n'est pas redevenue conforme. Fermée : conforme de nouveau, ou supprimée.",
                      "days": "Ouverte : âge de la régression. Fermée : délai entre l'ouverture et la fermeture."},
            "section": "Régressions (ouvertes : toutes ; nouvelles et fermées : sur la période)",
            "kpi": {"open": "Ouvertes", "over_30": "dont > 30 j", "new": "Nouvelles", "closed": "Fermées",
                    "mttr": "MTTR médian (h)", "tagrail": "Corrigées par Tagrail", "owners": "Corrigées par les propriétaires",
                    "unknown": "Correcteur inconnu"},
        },
        "yes": "Oui", "no": "Non",
        "rules": {"exists": "{key} est présent", "in": "{key} ∈ {{{values}}}", "any": "{key} est renseigné",
                  "requires": "Si {cond}, alors obligatoire : {keys}", "equals": "{left} doit être égal à {right}",
                  "forbidden_value": "{key} ne doit pas valoir : {values}",
                  "conditional_values": "Si {cond}, alors {key} ∈ {{{values}}}"},
        "notes": {
            "rate": "Conformes / ressources non exemptées.", "score": "Moyenne des scores (0-100) des ressources non exemptées.",
            "iac": "Part des ressources gérées par IaC.", "delta": "Écart en points avec le dernier scan d'au moins 7 jours plus tôt.",
            "tolerated": "Conformes avec des écarts tolérés (mode présence ou info).",
            "waived": "Ressources exemptées, exclues du taux.", "share": "Part des ressources non exemptées du périmètre.",
            "proposals": "Ressources du groupe avec une correction en attente ou approuvée sur ce tag.",
            "verdict": "Oui / Non / Toléré / Exempté.", "fix_conf": "Confiance de la correction (0 à 1).",
        },
        "verdict": {"yes": "Oui", "no": "Non", "tolerated": "Toléré", "waived": "Exempté"},
        "managed": {"iac": "IaC", "manual": "Manuel", "unknown": "Indéterminé"},
        "origin": {"tagrail": "automatique", "user": "humaine"},
        "codes": {
            "missing": ("Le tag est absent de la ressource.", "Ajouter le tag avec une valeur autorisée."),
            "empty_value": ("Le tag existe mais sa valeur est vide ou de remplissage (NA, TBD…).",
                            "Remplacer la valeur par une valeur réelle du référentiel."),
            "invalid_value": ("La valeur ne fait pas partie des valeurs autorisées ou ne respecte pas le format.",
                              "Choisir une valeur de la liste autorisée (voir « Valeur attendue »)."),
            "key_alias": ("Le tag est présent sous une autre clé (casse ou alias).", "Renommer la clé avec le nom officiel."),
            "hierarchy_mismatch": ("La valeur ne correspond pas à celle de son tag parent.",
                                   "Aligner la valeur sur le parent, ou corriger le parent."),
            "rule_requires": ("Une règle croisée exige ce tag dans ce contexte.", "Ajouter le tag exigé par la règle."),
            "rule_equals": ("Une règle croisée exige que ce tag soit égal à un autre.", "Recopier la valeur du tag de référence."),
            "forbidden_value": ("Une règle croisée interdit cette valeur.", "Remplacer par une valeur autorisée."),
            "rule_conditional": ("Dans ce contexte, une règle n'autorise que certaines valeurs.",
                                 "Choisir une des valeurs autorisées par la règle."),
        },
        "phrases": {
            "missing": "{key} absent", "empty_value": "{key} vide ({current})",
            "invalid_value": "{key} = « {current} » non autorisé", "key_alias": "clé « {current} » à renommer en {key}",
            "hierarchy_mismatch": "{key} = « {current} » incohérent avec son parent",
            "rule_requires": "{key} exigé par la règle « {rule} »",
            "rule_equals": "{key} = « {current} » doit valoir « {fix} » (règle « {rule} »)",
            "forbidden_value": "{key} = « {current} » interdit (règle « {rule} »)",
            "rule_conditional": "{key} = « {current} » hors des valeurs de la règle « {rule} »",
        },
    },
    "en": {
        "sheets": {"readme": "Read me", "summary": "Summary", "accounts": "Accounts", "types": "Types",
                   "causes": "Causes", "missing": "Missing tags", "resources": "Resource detail",
                   "waivers": "Waivers and exclusions", "regressions": "Regressions", "trends": "Trends",
                   "taxonomy": "Taxonomy"},
        "title": "AWS tag compliance report",
        "generated": "Generated on", "author": "Author", "scope": "Scope", "all": "All", "accounts": "Accounts",
        "types": "Resource types", "period": "Trend period", "days": "days",
        "taxonomy": "Taxonomy version", "last_scan": "Last scan", "coverage": "Coverage",
        "scan_cov": "{status}, {accounts} account(s), {errors} error(s)", "none": "none",
        "truncated": "Detail limited to the first {n} rows (filter to narrow the scope).",
        "contents": "Contents", "method": "Methodology",
        "method_rows": [
            ("Compliant", "The resource has every required tag with an allowed value and passes the cross-tag rules."),
            ("Tolerated", "Compliant, with deviations on dimensions in 'presence' or 'info' mode (warnings)."),
            ("Waived", "Left out of the KPIs by a waiver (human, or automatic after a failed write on AWS)."),
            ("Excluded", "Resource type out of scope by configuration: absent from the inventory and from this report."),
            ("Compliance rate", "Compliant resources / non-waived resources."),
            ("Score", "100 × (1 − weight of failed checks / weight of evaluated checks). Weight by severity: "
                      + ", ".join(f"{k} {v}" for k, v in SEVERITY_WEIGHT.items()) + ". Averaged over resources."),
            ("IaC", "Resource managed by an infrastructure-as-code tool, detected by the IaC rules (Settings)."),
            ("Colours", "Rate < 60% red, 60 to 90% amber, ≥ 90% green. In the detail, red tag = deviation, amber = tolerated."),
            ("Regression", "A compliant resource whose tags changed and that is no longer compliant (or a reverted Tagrail fix). "
                           "Open until the resource is compliant again; closed when it is (fixed outside Tagrail, by Tagrail, "
                           "or by a taxonomy change) or when it is deleted. The Regressions sheet lists every open one, "
                           "whatever its age, and the ones closed during the period."),
        ],
        "kpi": {"rate": "Compliance rate", "score": "Average score", "total": "Resources", "non_compliant": "Non-compliant",
                "tolerated": "Tolerated", "waived": "Waived", "accounts": "Accounts"},
        "h": {
            "account": "Account", "aws_id": "AWS ID", "scan": "Last scan", "scan_status": "Scan status",
            "total": "Resources", "compliant": "Compliant", "tolerated": "Tolerated", "non_compliant": "Non-compliant",
            "waived": "Waived", "rate": "Rate", "score": "Score", "iac": "IaC share", "delta": "Δ 7d (points)",
            "trend": "Trend", "top_tags": "Top deviating tags", "type": "Type", "service": "Service",
            "iac_n": "IaC", "manual": "Manual", "unknown": "Undetermined", "top_cause": "Main cause",
            "tag": "Tag", "code": "Code", "resources": "Resources", "share": "% of estate", "explain": "Explanation",
            "values": "Faulty values (top 5)", "expected": "Expected value", "howto": "How to fix",
            "rule": "Cross-tag rule", "proposals": "Proposed fixes", "missing": "Missing", "empty": "Empty",
            "invalid": "Invalid value", "impacted": "Deviating resources", "arn": "ARN", "region": "Region",
            "name": "Name", "verdict": "Compliant", "managed": "Managed by", "tool": "IaC tool", "causes": "Causes",
            "warnings": "Warnings", "fix": "Proposed fix", "fix_source": "Source", "fix_conf": "Confidence",
            "waiver": "Waiver", "waiver_until": "Expires",
            "origin": "Origin", "cause": "Cause", "reason": "Reason", "by": "By", "pattern": "Exclusion pattern",
            "kind": "Kind", "skipped": "Skipped resources", "measured": "Measured accounts", "top_types": "Top types",
            "date": "Date", "actor": "Author", "actor_source": "Author source", "removed": "Removed tags",
            "changed": "Changed tags", "new_violations": "New violations", "revertable": "Restorable",
            "revert_status": "Status", "restore": "Restore", "metric": "Metric", "key": "Key", "label": "Label",
            "description": "Description", "required": "Required", "severity": "Severity", "enforcement": "Mode",
            "value_type": "Value type", "format": "Format", "case": "Case", "aliases": "Aliases",
            "applies_to": "Applies to", "parent": "Parent", "default": "Default value", "derive": "Derived from",
            "n_values": "Values", "sensitive": "Sensitive", "active": "Active", "dimension": "Dimension",
            "value": "Value", "source": "Source", "rule_name": "Rule", "rule_kind": "Rule kind",
            "rule_text": "Rule in plain words",
        },
        "sections": {"exclusions": "Exclusions (types and ARNs out of scope, per the last scan of each account)",
                     "waivers": "Waivers (resources left out of the KPIs)", "dimensions": "Dimensions",
                     "rules": "Cross-tag rules", "values": "Allowed values"},
        "excl_kind": {"type": "type", "arn": "ARN", "not_found": "not found", "config_deleted": "deleted (AWS Config)",
                      "no_type": "unknown type"},
        "expired": "Expired: the resource comes back in scope at the next scan.",
        "revert": {"ok": "Restorable", "invalid_before": "Restorable (old value outside the taxonomy)",
                   "conflict": "Conflict (tag changed since)", "superseded": "Superseded (newer event)",
                   "no_change": "Nothing to restore", "waived": "Resource waived", "deleted": "Resource deleted"},
        "restore": {"pending": "pending", "restored": "restored", "rolled_back": "rolled back", "conflict": "conflict",
                    "failed": "failed"},
        "metrics": {"rate": "Rate", "score": "Score", "iac": "IaC share"},
        "reg": {
            "h": ["Opened on", "Status", "Duration (d)", "Account", "ARN", "Type", "Region", "Author", "Author source", "Tool",
                  "Removed tags", "Changed tags", "New violations", "Closed on", "Cause", "Closed by", "Closing actor",
                  "Closing tool", "Flags", "Restorable", "Status", "Restore"],
            "status": {"open": "Open", "closed": "Closed"},
            "cause": {"fixed": "Fixed outside Tagrail", "remediated": "Fixed by Tagrail",
                      "rescored": "Compliant after taxonomy change", "deleted": "Resource deleted"},
            "closer": {"agent": "Tagrail agent (autopilot)", "tagrail_user": "Tagrail (manual)", "iac": "Owner · IaC",
                       "console": "Owner · Console", "script": "Owner · CLI-SDK", "other": "Other",
                       "pending": "Attribution pending", "unknown": "Unknown author", "taxonomy": "Taxonomy",
                       "deletion": "Deletion"},
            "flags": {"partial": "Partially fixed", "waived": "Waived", "reopened": "Reopened ×{n}",
                      "recurrent": "Recurring ×{n}", "stale": "No longer scanned"},
            "notes": {"status": "Open: the resource is not compliant again. Closed: compliant again, or deleted.",
                      "days": "Open: age of the regression. Closed: time from opening to closing."},
            "section": "Regressions (open: all; new and closed: over the period)",
            "kpi": {"open": "Open", "over_30": "of which > 30 d", "new": "New", "closed": "Closed",
                    "mttr": "Median MTTR (h)", "tagrail": "Fixed by Tagrail", "owners": "Fixed by owners",
                    "unknown": "Unknown fixer"},
        },
        "yes": "Yes", "no": "No",
        "rules": {"exists": "{key} is present", "in": "{key} ∈ {{{values}}}", "any": "{key} is set",
                  "requires": "If {cond}, then required: {keys}", "equals": "{left} must equal {right}",
                  "forbidden_value": "{key} must not be: {values}",
                  "conditional_values": "If {cond}, then {key} ∈ {{{values}}}"},
        "notes": {
            "rate": "Compliant / non-waived resources.", "score": "Average score (0-100) of non-waived resources.",
            "iac": "Share of resources managed by IaC.", "delta": "Difference in points with the last scan at least 7 days earlier.",
            "tolerated": "Compliant with tolerated deviations (presence or info mode).",
            "waived": "Waived resources, left out of the rate.", "share": "Share of the non-waived resources in scope.",
            "proposals": "Resources of the group with a pending or approved fix on this tag.",
            "verdict": "Yes / No / Tolerated / Waived.", "fix_conf": "Confidence of the fix (0 to 1).",
        },
        "verdict": {"yes": "Yes", "no": "No", "tolerated": "Tolerated", "waived": "Waived"},
        "managed": {"iac": "IaC", "manual": "Manual", "unknown": "Undetermined"},
        "origin": {"tagrail": "automatic", "user": "human"},
        "codes": {
            "missing": ("The tag is missing from the resource.", "Add the tag with an allowed value."),
            "empty_value": ("The tag exists but its value is empty or a placeholder (NA, TBD…).",
                            "Replace it with a real value from the taxonomy."),
            "invalid_value": ("The value is not an allowed value or does not match the format.",
                              "Pick a value from the allowed list (see 'Expected value')."),
            "key_alias": ("The tag is present under another key (case or alias).", "Rename the key to the official name."),
            "hierarchy_mismatch": ("The value does not match its parent tag.", "Align the value with the parent, or fix the parent."),
            "rule_requires": ("A cross-tag rule requires this tag in this context.", "Add the tag required by the rule."),
            "rule_equals": ("A cross-tag rule requires this tag to equal another one.", "Copy the value of the reference tag."),
            "forbidden_value": ("A cross-tag rule forbids this value.", "Replace it with an allowed value."),
            "rule_conditional": ("In this context, a rule allows only some values.", "Pick one of the values allowed by the rule."),
        },
        "phrases": {
            "missing": "{key} missing", "empty_value": "{key} empty ({current})",
            "invalid_value": "{key} = '{current}' not allowed", "key_alias": "key '{current}' to rename to {key}",
            "hierarchy_mismatch": "{key} = '{current}' inconsistent with its parent",
            "rule_requires": "{key} required by rule '{rule}'",
            "rule_equals": "{key} = '{current}' must be '{fix}' (rule '{rule}')",
            "forbidden_value": "{key} = '{current}' forbidden (rule '{rule}')",
            "rule_conditional": "{key} = '{current}' outside the values of rule '{rule}'",
        },
    },
}


def phrase(v: dict, lang: str) -> str:
    """A violation (or warning) as a short sentence; unknown codes fall back to the engine message."""
    tpl = L[lang]["phrases"].get(v.get("code") or "")
    if not tpl:
        return v.get("message") or v.get("code") or ""
    return tpl.format(key=v.get("key", ""), current=v.get("current", ""), fix=v.get("fix", ""), rule=v.get("rule", ""))


def _ratio(part: float, total: float) -> float | None:
    return part / total if total else None


def _open_fixes(db: Session) -> dict[str, dict]:
    """Latest pending or approved proposal per resource: {resource_id: {keys, text, source, confidence}}."""
    out: dict[str, dict] = {}
    rows = db.query(Proposal.resource_id, Proposal.changes_json, Proposal.source, Proposal.confidence) \
        .filter(Proposal.status.in_(("pending", "approved"))).order_by(Proposal.created_at.asc())
    for rid, changes_json, source, confidence in rows:
        changes = json.loads(changes_json or "[]")
        out[rid] = {
            "keys": {c.get("key") for c in changes},
            "text": "; ".join(f"{c.get('key')}: {c.get('from') or '∅'} → {c.get('to') or '∅'}" for c in changes),
            "source": source, "confidence": confidence,
        }
    return out


def _last_scans(db: Session, account_ids: set[str]) -> dict[str, tuple[datetime, str]]:
    """Latest finished scan that covered each account: {account_id: (started_at, status)}."""
    out: dict[str, tuple[datetime, str]] = {}
    rows = db.query(ScanRun.started_at, ScanRun.status, ScanRun.account_ids_json, ScanRun.by_account_json) \
        .filter(ScanRun.status != "running").order_by(ScanRun.started_at.desc()).limit(200)
    for started_at, status, ids_json, acc_json in rows:
        for acc in set(json.loads(ids_json or "[]")) | set(json.loads(acc_json or "{}")):
            if acc in account_ids and acc not in out:
                out[acc] = (started_at, status)
        if len(out) == len(account_ids):
            break
    return out


class _Agg:
    def __init__(self):
        self.total = self.compliant = self.tolerated = self.waived = self.iac = 0
        self.score_sum = 0.0
        self.managed: Counter = Counter()
        self.tags: Counter = Counter()
        self.causes: Counter = Counter()

    def add(self, r: Resource, tolerated: bool, keys: list[str], causes: list[tuple[str, str]]) -> None:
        self.total += 1
        self.compliant += int(bool(r.compliant))
        self.tolerated += int(tolerated)
        self.score_sum += r.score or 0
        m = r.managed_by if r.managed_by in ("iac", "manual") else "unknown"
        self.managed[m] += 1
        self.tags.update(set(keys))
        self.causes.update(set(causes))

    @property
    def rate(self):
        return _ratio(self.compliant, self.total)

    @property
    def score(self):
        return self.score_sum / self.total if self.total else None


class _Book:
    """Formats and write helpers shared by the sheets."""

    def __init__(self, path: str, tmpdir: str | None = None):
        self.wb = xlsxwriter.Workbook(path, {
            "constant_memory": True, "tmpdir": tmpdir, "strings_to_formulas": False, "strings_to_urls": False,
            "strings_to_numbers": False, "remove_timezone": True,
        })
        f = self.wb.add_format
        self.header = f({"bold": True, "font_color": "#FFFFFF", "bg_color": "#0F172A", "bottom": 2,
                         "bottom_color": "#06B6D4", "text_wrap": True, "valign": "top"})
        self.title = f({"bold": True, "font_size": 16, "font_color": "#0F172A"})
        self.bold = f({"bold": True})
        self.wrap = f({"text_wrap": True, "valign": "top"})
        self.pct = f({"num_format": "0.0 %"})
        self.num1 = f({"num_format": "0.0"})
        self.delta = f({"num_format": "+0.0;-0.0;0.0"})
        self.date = f({"num_format": "yyyy-mm-dd hh:mm"})
        self.date_red = f({"num_format": "yyyy-mm-dd hh:mm", "bg_color": "#FEE2E2", "font_color": "#991B1B"})
        self.section = f({"bold": True, "font_size": 12, "font_color": "#0E7490"})
        self.link = f({"font_color": "#0E7490", "underline": 1})
        self.kpi_label = f({"font_color": "#475569", "bg_color": "#F1F5F9", "top": 2, "top_color": "#06B6D4"})
        self.kpi_value = f({"bold": True, "font_size": 18, "bg_color": "#F1F5F9"})
        self.kpi_pct = f({"bold": True, "font_size": 18, "bg_color": "#F1F5F9", "num_format": "0.0 %"})
        self.kpi_num1 = f({"bold": True, "font_size": 18, "bg_color": "#F1F5F9", "num_format": "0.0"})
        self.red = f({"bg_color": "#FEE2E2", "font_color": "#991B1B"})
        self.amber = f({"bg_color": "#FEF3C7", "font_color": "#92400E"})
        self.green = f({"bg_color": "#DCFCE7", "font_color": "#166534"})

    def cell(self, ws, row: int, col: int, v, fmt=None) -> None:
        if v is None or v == "":
            ws.write_blank(row, col, None, fmt)
        elif isinstance(v, bool):
            ws.write_string(row, col, str(v), fmt)
        elif isinstance(v, (int, float)):
            ws.write_number(row, col, v, fmt)
        elif isinstance(v, datetime):
            ws.write_datetime(row, col, v, fmt or self.date)
        else:
            ws.write_string(row, col, str(v)[:32767], fmt)

    def headers(self, ws, row: int, labels: list[str], notes: dict[int, str] | None = None, widths: list[int] | None = None,
                freeze: bool = True):
        for c, label in enumerate(labels):
            ws.write_string(row, c, label, self.header)
            if notes and notes.get(c):
                ws.write_comment(row, c, notes[c], {"x_scale": 2})
            if widths:
                ws.set_column(c, c, widths[c] if c < len(widths) else 14)
        if freeze:
            ws.freeze_panes(row + 1, 0)

    def rate_colors(self, ws, first_row: int, last_row: int, col: int, last_col: int | None = None) -> None:
        if last_row < first_row:
            return
        rng = (first_row, col, last_row, col if last_col is None else last_col)
        ws.conditional_format(*rng, {"type": "cell", "criteria": "<", "value": 0.6, "format": self.red})
        ws.conditional_format(*rng, {"type": "cell", "criteria": "between", "minimum": 0.6, "maximum": 0.8999999, "format": self.amber})
        ws.conditional_format(*rng, {"type": "cell", "criteria": ">=", "value": 0.9, "format": self.green})


def build(db: Session, path: str, resources: Query, *, account_ids: list[str], resource_types: list[str],
          days: int = 30, lang: str = "fr", sheets: list[str] | None = None, author: str = "", tmpdir: str | None = None) -> dict:
    """Write the report to `path`; returns {rows, truncated, sheets}. `resources` = the inventory query (CSV filters)."""
    lang = lang if lang in L else "fr"
    t = L[lang]
    wanted = [s for s in SHEETS if s in ("readme", "summary") or sheets is None or s in sheets]
    book = _Book(path, tmpdir)
    ws = {s: book.wb.add_worksheet(t["sheets"][s]) for s in wanted}

    dims = db.query(TagDimension).filter(TagDimension.is_active.is_(True)).order_by(TagDimension.sort_order, TagDimension.key).all()
    keys = [d.key for d in dims]
    inactive = {k for (k,) in db.query(TagDimension.key).filter(TagDimension.is_active.is_(False))}
    accounts = {a.id: a for a in db.query(Account.id, Account.name, Account.aws_account_id)}
    fixes = _open_fixes(db)

    kpi = _Agg()
    by_account: dict[str, _Agg] = defaultdict(_Agg)
    by_type: dict[str, _Agg] = defaultdict(_Agg)
    type_service: dict[str, str] = {}
    waived_by_account: Counter = Counter()
    # (key, code) → [resource count, faulty values, expected, rule, resources with an open fix on the key]
    causes: dict[tuple[str, str], list] = {}
    missing: dict[str, Counter] = defaultdict(Counter)

    detail = ws.get("resources")
    h = t["h"]
    if detail is not None:
        cols = [h["arn"], h["account"], h["region"], h["type"], h["name"], h["verdict"], h["score"], h["managed"], h["tool"],
                h["causes"], h["warnings"], h["fix"], h["fix_source"], h["fix_conf"], h["waiver"], h["waiver_until"], *keys]
        book.headers(detail, 0, cols, {5: t["notes"]["verdict"], 13: t["notes"]["fix_conf"]},
                     [60, 22, 12, 26, 30, 10, 7, 11, 12, 60, 40, 40, 10, 9, 40, 16] + [16] * len(keys))
    waiver_ws = ws.get("waivers")
    waiver_row = _exclusions(book, waiver_ws, t, db, account_ids) if waiver_ws is not None else 0
    waiver_first = waiver_row + 1
    now = report_service.utcnow()
    rows = 0
    truncated = False
    for r in resources.order_by(Resource.account_id, Resource.resource_type, Resource.arn).yield_per(2000):
        viol = [v for v in r.violations if v.get("key") not in inactive]
        warns = r.warnings
        tolerated = bool(r.compliant) and bool(warns)
        if r.waived:
            waived_by_account[r.account_id] += 1
            if waiver_ws is not None and waiver_row - waiver_first < MAX_DETAIL_ROWS:
                waiver_row += 1
                _waiver_line(book, waiver_ws, waiver_row, t, r, accounts, now)
        else:
            vkeys = [v.get("key", "") for v in viol]
            pairs = [(v.get("key", ""), v.get("code", "")) for v in viol]
            kpi.add(r, tolerated, vkeys, pairs)
            by_account[r.account_id].add(r, tolerated, vkeys, pairs)
            by_type[r.resource_type].add(r, tolerated, vkeys, pairs)
            type_service[r.resource_type] = r.service
            fix = fixes.get(r.id)
            for key, code in set(pairs):
                c = causes.setdefault((key, code), [0, Counter(), None, None, 0])
                c[0] += 1
                c[4] += int(bool(fix and key in fix["keys"]))
            for v in viol:
                c = causes[(v.get("key", ""), v.get("code", ""))]
                if v.get("current") not in (None, ""):
                    c[1][v["current"]] += 1
                c[2] = c[2] or (", ".join(v["expected"][:10]) if v.get("expected") else v.get("fix"))
                c[3] = c[3] or v.get("rule")
                code = v.get("code", "")
                missing[v.get("key", "")]["missing" if code in ("missing", "rule_requires") else
                                         "empty" if code in VALUE_CODES else "invalid"] += 1
        if detail is None:
            continue
        if rows >= MAX_DETAIL_ROWS:
            truncated = True
            continue
        rows += 1
        tags = r.tags
        bad = {v.get("key") for v in viol}
        soft = {v.get("key") for v in warns}
        verdict = "waived" if r.waived else "tolerated" if tolerated else "yes" if r.compliant else "no"
        fix = fixes.get(r.id) or {}
        waiver = ""
        if r.waived:
            waiver = f"{t['origin'][waivers.origin(r)]}" + (f" ({waivers.cause(r)})" if waivers.cause(r) else "") + \
                f" : {secrets(r.waiver_reason or '')}"
        line = [r.arn, accounts[r.account_id].name if r.account_id in accounts else "", r.region, r.resource_type, r.name,
                t["verdict"][verdict], r.score, t["managed"][r.managed_by if r.managed_by in ("iac", "manual") else "unknown"],
                r.iac_tool, " ; ".join(phrase(v, lang) for v in viol), " ; ".join(phrase(v, lang) for v in warns),
                fix.get("text"), fix.get("source"), fix.get("confidence"), waiver,
                report_service._aware(r.waiver_until) if r.waived and r.waiver_until else None]
        verdict_fmt = book.red if verdict == "no" else book.amber if verdict == "tolerated" else None
        for c, v in enumerate(line):
            book.cell(detail, rows, c, v, verdict_fmt if c == 5 else None)
        for i, k in enumerate(keys):
            fmt = book.red if k in bad else book.amber if k in soft else None
            val = tags.get(k)
            if val is None:
                detail.write_blank(rows, len(line) + i, None, fmt)
            else:
                detail.write_string(rows, len(line) + i, str(val)[:32767], fmt)
    if detail is not None:
        detail.autofilter(0, 0, max(rows, 1), 15 + len(keys))
    if waiver_ws is not None:
        waiver_ws.autofilter(waiver_first - 1, 0, max(waiver_row, waiver_first), 8)

    trend = report_service.account_trends(db, days, resource_types[0] if len(resource_types) == 1 else None) \
        if len(resource_types) <= 1 else {"dates": [], "accounts": []}
    trends = {a["account_id"]: a for a in trend["accounts"]}
    scope_accounts = [a for a in (set(by_account) | set(waived_by_account)) if a]
    last_scans = _last_scans(db, set(scope_accounts))
    names = {a: (accounts[a].name if a in accounts else a) for a in scope_accounts}

    _readme(book, ws["readme"], t, db, account_ids, resource_types, days, author, accounts, wanted, truncated)
    trend_rows = _trend_rows(trend, names, account_ids) if "trends" in ws else None
    _summary(book, ws["summary"], t, kpi, by_account, waived_by_account, names, trend, trends, trend_rows, t["sheets"]["trends"],
             regression_report.summary(db, days, account_ids, resource_types))
    if "accounts" in ws:
        _accounts(book, ws["accounts"], t, by_account, waived_by_account, names, accounts, last_scans, trends)
    if "types" in ws:
        _types(book, ws["types"], t, by_type, type_service)
    if "causes" in ws:
        _causes(book, ws["causes"], t, causes, kpi.total)
    if "missing" in ws:
        _missing(book, ws["missing"], t, missing, keys)
    if "regressions" in ws:
        _regressions(book, ws["regressions"], t, db, days, account_ids, resource_types, accounts)
    if "trends" in ws:
        _trends(book, ws["trends"], t, trend, trend_rows, accounts)
    if "taxonomy" in ws:
        _taxonomy(book, ws["taxonomy"], t, db)
    book.wb.close()
    return {"rows": rows, "truncated": truncated, "sheets": wanted,
            "kpis": {"total": kpi.total, "compliant": kpi.compliant, "waived": sum(waived_by_account.values())}}


def _exclusions(book, ws, t, db, account_ids) -> int:
    """Exclusions table at the top of the waivers sheet; returns the row of the waivers header that follows it."""
    h = t["h"]
    items: dict[str, dict] = {}
    for acc in account_ids or [""]:
        for it in out_of_scope.exclusions(db, acc)["items"]:
            m = items.setdefault(it["pattern"], {**it, "count": 0, "accounts": 0, "types": Counter()})
            m["count"] += it["count"]
            m["accounts"] += it["accounts"]
            m["types"].update({x["type"]: x["count"] for x in it["types"]})
    ws.write_string(0, 0, t["sections"]["exclusions"], book.section)
    book.headers(ws, 1, [h["pattern"], h["kind"], h["reason"], h["skipped"], h["measured"], h["top_types"]], None,
                 None, freeze=False)
    for c, w in enumerate((60, 22, 30, 50, 18, 18, 60, 22, 18)):
        ws.set_column(c, c, w)
    row = 1
    for it in sorted(items.values(), key=lambda x: (x["kind"] in out_of_scope.SYSTEM_KINDS, -x["count"], x["pattern"])):
        row += 1
        line = [it["pattern"], t["excl_kind"].get(it["kind"], it["kind"]), secrets(it["reason"] or ""), it["count"],
                it["accounts"], ", ".join(f"{k} ({n})" for k, n in it["types"].most_common(6))]
        for c, v in enumerate(line):
            book.cell(ws, row, c, v)
    row += 2
    ws.write_string(row, 0, t["sections"]["waivers"], book.section)
    row += 1
    book.headers(ws, row, [h["arn"], h["account"], h["type"], h["name"], h["origin"], h["cause"], h["reason"], h["by"],
                           h["waiver_until"]], {8: t["expired"]}, freeze=False)
    ws.freeze_panes(row + 1, 0)
    return row


def _waiver_line(book, ws, row, t, r, accounts, now) -> None:
    until = report_service._aware(r.waiver_until) if r.waiver_until else None
    line = [r.arn, accounts[r.account_id].name if r.account_id in accounts else "", r.resource_type, r.name,
            t["origin"][waivers.origin(r)], waivers.cause(r), secrets(r.waiver_reason or ""), r.waiver_by, until]
    for c, v in enumerate(line):
        book.cell(ws, row, c, v, (book.date_red if until < now else book.date) if c == 8 and until else None)


TREND_FIRST_COL = 3


def _trend_rows(trend, names, account_ids) -> dict[str, int]:
    """Row of each account's rate line in the Trends sheet (3 lines per account: rate, score, IaC), by name."""
    order = sorted((a for a in trend["accounts"] if not account_ids or a["account_id"] in account_ids), key=lambda a: (names.get(a["account_id"]) or a.get("name") or "").lower())
    return {a["account_id"]: 1 + 3 * i for i, a in enumerate(order)}


def _trends(book, ws, t, trend, trend_rows, accounts):
    h, m = t["h"], t["metrics"]
    dates = trend["dates"]
    book.headers(ws, 0, [h["account"], h["aws_id"], h["metric"], *dates], {2: t["notes"]["rate"]},
                 [30, 14, 11] + [11] * len(dates))
    ws.freeze_panes(1, TREND_FIRST_COL)
    by_id = {a["account_id"]: a for a in trend["accounts"]}
    last = 0
    for acc, row in sorted(trend_rows.items(), key=lambda x: x[1]):
        a = by_id[acc]
        name = accounts[acc].name if acc in accounts else a.get("name") or acc
        aws_id = accounts[acc].aws_account_id if acc in accounts else a.get("aws_account_id")
        for i, (metric, fmt, scale) in enumerate((("rate", book.pct, 100), ("score", book.num1, 1), ("iac", book.pct, 100))):
            book.cell(ws, row + i, 0, name)
            book.cell(ws, row + i, 1, aws_id)
            book.cell(ws, row + i, 2, m[metric])
            for c, v in enumerate(a.get(metric) or []):
                book.cell(ws, row + i, TREND_FIRST_COL + c, v / scale if v is not None else None, fmt)
        if dates:
            book.rate_colors(ws, row, row, TREND_FIRST_COL, TREND_FIRST_COL + len(dates) - 1)
        last = row + 2
    ws.autofilter(0, 0, max(last, 1), 2)


def _regressions(book, ws, t, db, days, account_ids, resource_types, accounts):
    """Same rule as Analyses › Regressions: every open regression, and the ones closed in the period."""
    r_t = t["reg"]
    rows = regression_report.rows(db, days=days, status="all", account_id=account_ids, resource_type=resource_types,
                                  limit=MAX_REGRESSIONS)
    status: dict[str, dict] = {}
    for i in range(0, len(rows), 500):
        status.update(regression_revert.list_status(db, [r["id"] for r in rows[i:i + 500]]))
    book.headers(ws, 0, r_t["h"], {1: r_t["notes"]["status"], 2: r_t["notes"]["days"]},
                 [17, 10, 10, 22, 60, 26, 12, 50, 14, 14, 30, 30, 30, 17, 30, 26, 40, 14, 30, 11, 34, 14])
    row = 0
    for r in rows:
        row += 1
        d, res, c, b = r.get("detail") or {}, r["resource"], r.get("closure") or {}, r["badges"]
        st = status.get(r["id"]) or {"revertable": False, "revert_status": "deleted", "restore": None}
        restore = (st.get("restore") or {}).get("state")
        flags = [r_t["flags"][k] for k in ("partial", "waived", "stale") if b.get(k)]
        if b.get("reopened"):
            flags.append(r_t["flags"]["reopened"].format(n=b["reopened"]))
        if (b.get("recurrent") or 1) > 1:
            flags.append(r_t["flags"]["recurrent"].format(n=b["recurrent"]))
        line = [datetime.fromisoformat(r["at"]) if r.get("at") else None, r_t["status"][r["status"]], r["days"],
                accounts[res["account_id"]].name if res["account_id"] in accounts else "", res["arn"], res["resource_type"],
                res["region"], r.get("actor"), r.get("actor_source"), r.get("tool"), ", ".join(d.get("removed_keys") or []),
                ", ".join(d.get("changed_keys") or []), ", ".join(d.get("new_violations", d.get("violations")) or []),
                datetime.fromisoformat(c["at"]) if c.get("at") else None, r_t["cause"].get(c.get("cause"), c.get("cause")),
                r_t["closer"].get(c.get("closer"), c.get("closer")), c.get("actor"), c.get("tool"), ", ".join(flags),
                t["yes"] if st["revertable"] else t["no"], t["revert"].get(st["revert_status"], st["revert_status"]),
                t["restore"].get(restore, restore) if restore else None]
        for col, v in enumerate(line):
            book.cell(ws, row, col, v, (book.amber if r["status"] == "open" else book.green) if col == 1 else None)
    ws.autofilter(0, 0, max(row, 1), len(r_t["h"]) - 1)


def _regression_summary(book, ws, t, row: int, s: dict) -> None:
    """KPI block of the Regressions tab, under the accounts table of the Summary sheet (rows written in order)."""
    r_t = t["reg"]
    k = r_t["kpi"]
    ws.write_string(row, 0, r_t["section"], book.section)
    tiles = [(k["open"], s["open"], book.kpi_value), (k["over_30"], s["open_over_30d"], book.kpi_value),
             (k["new"], s["new"], book.kpi_value), (k["closed"], s["closed"], book.kpi_value)]
    tiles += [(r_t["cause"][c], s["closed_by_cause"][c], book.kpi_value) for c in ("fixed", "remediated", "rescored", "deleted")]
    share = s["share"]
    tiles += [(k["mttr"], s["mttr_hours_median"], book.kpi_num1),
              (k["tagrail"], share["tagrail"] / 100 if share["tagrail"] is not None else None, book.kpi_pct),
              (k["owners"], share["owners"] / 100 if share["owners"] is not None else None, book.kpi_pct),
              (k["unknown"], share["unknown"] / 100 if share["unknown"] is not None else None, book.kpi_pct)]
    for c, (label, _, _) in enumerate(tiles):
        ws.write_string(row + 1, c, label, book.kpi_label)
    for c, (_, v, fmt) in enumerate(tiles):
        book.cell(ws, row + 2, c, v, fmt)


def _cond_text(t, cond: dict) -> str:
    r, key = t["rules"], cond.get("key") or "?"
    if cond.get("exists") is True:
        return r["exists"].format(key=key)
    if cond.get("in"):
        return r["in"].format(key=key, values=", ".join(str(v) for v in cond["in"]))
    return r["any"].format(key=key)


def rule_text(t, kind: str, cfg: dict) -> str:
    """A cross-tag rule in plain words (same semantics as rules_engine.evaluate)."""
    r = t["rules"]
    if kind == "requires":
        return r["requires"].format(cond=_cond_text(t, cfg.get("if") or {}), keys=", ".join(cfg.get("then_required") or []))
    if kind == "equals":
        return r["equals"].format(left=cfg.get("left") or "?", right=cfg.get("right") or "?")
    if kind == "forbidden_value":
        return r["forbidden_value"].format(key=cfg.get("key") or "?", values=", ".join(str(v) for v in cfg.get("values") or []))
    if kind == "conditional_values":
        return r["conditional_values"].format(cond=_cond_text(t, cfg.get("if") or {}), key=cfg.get("key") or "?",
                                              values=", ".join(str(v) for v in cfg.get("allowed") or []))
    return json.dumps(cfg, ensure_ascii=False)


def _taxonomy(book, ws, t, db):
    """Dimensions, cross-tag rules, then allowed values (the long table, with the filter)."""
    h = t["h"]

    def yn(b):
        return t["yes"] if b else t["no"]

    dims = db.query(TagDimension).order_by(TagDimension.sort_order, TagDimension.key).all()
    ws.write_string(0, 0, t["sections"]["dimensions"], book.section)
    book.headers(ws, 1, [h["key"], h["label"], h["description"], h["required"], h["severity"], h["enforcement"],
                         h["value_type"], h["format"], h["case"], h["aliases"], h["applies_to"], h["parent"], h["default"],
                         h["derive"], h["n_values"], h["sensitive"], h["active"]], None,
                 [28, 28, 50, 11, 10, 10, 12, 24, 10, 24, 30, 18, 18, 18, 9, 9, 9], freeze=False)
    row = 1
    for d in dims:
        row += 1
        line = [d.key, d.label, d.description, yn(d.required), d.severity, d.enforcement, d.value_type, d.pattern,
                d.case_policy, ", ".join(d.aliases), ", ".join(d.applies_to), d.parent_key, d.default_value, d.derive_from,
                sum(1 for v in d.values if v.is_active), yn(d.sensitive), yn(d.is_active)]
        for c, v in enumerate(line):
            book.cell(ws, row, c, v, book.wrap if c == 2 else None)
    row += 2
    ws.write_string(row, 0, t["sections"]["rules"], book.section)
    row += 1
    book.headers(ws, row, [h["rule_name"], h["rule_kind"], h["severity"], h["rule_text"], h["description"], h["applies_to"],
                           h["active"]], None, freeze=False)
    for rule in db.query(TagRule).order_by(TagRule.name).all():
        row += 1
        line = [rule.name, rule.kind, rule.severity, rule_text(t, rule.kind, rule.config), rule.description,
                ", ".join(rule.applies_to), yn(rule.is_active)]
        for c, v in enumerate(line):
            book.cell(ws, row, c, v, book.wrap if c in (3, 4) else None)
    row += 2
    ws.write_string(row, 0, t["sections"]["values"], book.section)
    row += 1
    head = row
    book.headers(ws, row, [h["dimension"], h["value"], h["label"], h["parent"], h["aliases"], h["description"], h["active"],
                           h["source"]], None, freeze=False)
    for d in dims:
        for v in d.values:
            row += 1
            line = [d.key, v.value, v.label, v.parent_value, ", ".join(v.aliases), v.description, yn(v.is_active),
                    "connector" if (v.source or "").startswith("connector:") else v.source]
            for c, x in enumerate(line):
                book.cell(ws, row, c, x)
    ws.autofilter(head, 0, max(row, head + 1), 7)


def _readme(book, ws, t, db, account_ids, resource_types, days, author, accounts, wanted, truncated):
    ws.set_column(0, 0, 28)
    ws.set_column(1, 1, 110)
    ws.write_string(0, 0, t["title"], book.title)
    last = db.query(ScanRun).filter(ScanRun.status != "running").order_by(ScanRun.started_at.desc()).first()
    scope_acc = ", ".join(accounts[a].name if a in accounts else a for a in account_ids) or t["all"]
    info = [
        (t["generated"], report_service.utcnow().strftime("%Y-%m-%d %H:%M UTC")),
        (t["author"], author),
        (f"{t['scope']} · {t['accounts']}", scope_acc),
        (f"{t['scope']} · {t['types']}", ", ".join(resource_types) or t["all"]),
        (t["period"], f"{days} {t['days']}"),
        (t["taxonomy"], load_taxonomy(db).version),
        (t["last_scan"], report_service._aware(last.started_at).strftime("%Y-%m-%d %H:%M UTC") if last else t["none"]),
        (t["coverage"], t["scan_cov"].format(status=last.status, accounts=len(json.loads(last.account_ids_json or "[]")),
                                             errors=len(last.errors)) if last else t["none"]),
    ]
    row = 2
    for label, value in info:
        ws.write_string(row, 0, label, book.bold)
        ws.write_string(row, 1, str(value or ""))
        row += 1
    if truncated:
        ws.write_string(row, 1, t["truncated"].format(n=MAX_DETAIL_ROWS), book.red)
        row += 1
    row += 1
    ws.write_string(row, 0, t["contents"], book.header)
    ws.write_string(row, 1, "", book.header)
    row += 1
    for s in wanted[1:]:
        name = t["sheets"][s]
        ws.write_url(row, 0, f"internal:{quote_sheetname(name)}!A1", book.link, name)
        row += 1
    row += 1
    ws.write_string(row, 0, t["method"], book.header)
    ws.write_string(row, 1, "", book.header)
    row += 1
    for label, text in t["method_rows"]:
        ws.write_string(row, 0, label, book.bold)
        ws.write_string(row, 1, text, book.wrap)
        row += 1
    row += 1
    ws.write_string(row, 0, t["h"]["code"], book.header)
    ws.write_string(row, 1, t["h"]["explain"], book.header)
    row += 1
    for code, (explain, howto) in t["codes"].items():
        ws.write_string(row, 0, code, book.bold)
        ws.write_string(row, 1, f"{explain} {howto}", book.wrap)
        row += 1


def _summary(book, ws, t, kpi, by_account, waived_by_account, names, trend, trends, trend_rows, trend_sheet, reg_summary=None):
    """Sparklines read the rate rows of the Trends sheet when it is in the file, else hidden columns of this sheet."""
    k = t["kpi"]
    tiles = [(k["rate"], kpi.rate, book.kpi_pct), (k["score"], kpi.score, book.kpi_num1), (k["total"], kpi.total, book.kpi_value),
             (k["non_compliant"], kpi.total - kpi.compliant, book.kpi_value), (k["tolerated"], kpi.tolerated, book.kpi_value),
             (k["waived"], sum(waived_by_account.values()), book.kpi_value), (k["accounts"], len(names), book.kpi_value)]
    ws.set_column(0, 6, 18)
    for c, (label, _, _) in enumerate(tiles):
        ws.write_string(0, c, label, book.kpi_label)
    for c, (_, v, fmt) in enumerate(tiles):
        book.cell(ws, 1, c, v, fmt)
    ws.set_row(1, 30)
    h = t["h"]
    head = 3
    dates = trend["dates"]
    first_data_col = 8
    if trend_rows is not None:
        dates_here: list[str] = []
    else:
        dates_here = dates
    labels = [h["account"], h["total"], h["rate"], h["delta"], h["trend"], h["score"], h["waived"]] +         ([""] + dates_here if dates_here else [])
    for c, label in enumerate(labels):
        ws.write_string(head, c, label, book.header)
    ws.write_comment(head, 2, t["notes"]["rate"], {"x_scale": 2})
    ws.write_comment(head, 3, t["notes"]["delta"], {"x_scale": 2})
    ws.set_column(0, 0, 30)
    ws.set_column(4, 4, 24)
    if dates_here:
        ws.set_column(first_data_col, first_data_col + len(dates_here) - 1, 8, None, {"hidden": True})
    ws.freeze_panes(head + 1, 0)
    order = sorted(by_account, key=lambda a: (by_account[a].rate if by_account[a].rate is not None else 2, names.get(a, "")))
    order += sorted((a for a in waived_by_account if a not in by_account), key=lambda a: names.get(a, ""))
    row = head
    for acc in order:
        if not acc:
            continue
        row += 1
        a = by_account.get(acc) or _Agg()
        tr = trends.get(acc) or {}
        delta = (tr.get("delta_7d") or {}).get("rate")
        book.cell(ws, row, 0, names.get(acc, acc))
        book.cell(ws, row, 1, a.total)
        book.cell(ws, row, 2, a.rate, book.pct)
        book.cell(ws, row, 3, delta, book.delta)
        book.cell(ws, row, 5, a.score, book.num1)
        book.cell(ws, row, 6, waived_by_account.get(acc, 0))
        if dates_here:
            for i, v in enumerate(tr.get("rate") or []):
                book.cell(ws, row, first_data_col + i, v / 100 if v is not None else None, book.pct)
        if dates and any(v is not None for v in tr.get("rate") or []):
            if trend_rows is not None and acc in trend_rows:
                src_sheet, src_row, src_col = trend_sheet, trend_rows[acc], TREND_FIRST_COL
            elif trend_rows is None:
                src_sheet, src_row, src_col = ws.get_name(), row, first_data_col
            else:
                continue
            rng = f"{xl_rowcol_to_cell(src_row, src_col)}:{xl_rowcol_to_cell(src_row, src_col + len(dates) - 1)}"
            ws.add_sparkline(row, 4, {"range": f"{quote_sheetname(src_sheet)}!{rng}", "markers": True,
                                      "show_hidden": True, "series_color": "#06B6D4", "empty_cells": "gaps"})
    if row > head:
        ws.conditional_format(head + 1, 2, row, 2, {"type": "data_bar", "bar_color": "#06B6D4", "bar_solid": True,
                                                    "min_type": "num", "min_value": 0, "max_type": "num", "max_value": 1})
        ws.autofilter(head, 0, row, 6)
    if reg_summary is not None:
        _regression_summary(book, ws, t, row + 2, reg_summary)


def _accounts(book, ws, t, by_account, waived_by_account, names, accounts, last_scans, trends):
    h, n = t["h"], t["notes"]
    cols = [h["account"], h["aws_id"], h["scan"], h["scan_status"], h["total"], h["compliant"], h["tolerated"],
            h["non_compliant"], h["waived"], h["rate"], h["score"], h["iac"], h["delta"], h["top_tags"]]
    book.headers(ws, 0, cols, {6: n["tolerated"], 8: n["waived"], 9: n["rate"], 10: n["score"], 11: n["iac"], 12: n["delta"]},
                 [30, 14, 17, 12, 11, 11, 11, 12, 11, 9, 8, 9, 12, 50])
    row = 0
    for acc in sorted(set(by_account) | set(waived_by_account), key=lambda a: names.get(a, "")):
        if not acc:
            continue
        row += 1
        a = by_account.get(acc) or _Agg()
        scan = last_scans.get(acc)
        tr = trends.get(acc) or {}
        line = [names.get(acc, acc), accounts[acc].aws_account_id if acc in accounts else None,
                report_service._aware(scan[0]) if scan else None, scan[1] if scan else None, a.total, a.compliant,
                a.tolerated, a.total - a.compliant, waived_by_account.get(acc, 0), a.rate, a.score,
                _ratio(a.managed["iac"], a.total), (tr.get("delta_7d") or {}).get("rate"),
                ", ".join(f"{k} ({c})" for k, c in a.tags.most_common(3))]
        fmts = {9: book.pct, 10: book.num1, 11: book.pct, 12: book.delta}
        for c, v in enumerate(line):
            book.cell(ws, row, c, v, fmts.get(c))
    book.rate_colors(ws, 1, row, 9)
    ws.autofilter(0, 0, max(row, 1), len(cols) - 1)


def _types(book, ws, t, by_type, type_service):
    h, n = t["h"], t["notes"]
    cols = [h["type"], h["service"], h["total"], h["compliant"], h["iac_n"], h["manual"], h["unknown"], h["rate"], h["score"],
            h["top_cause"]]
    book.headers(ws, 0, cols, {7: n["rate"], 8: n["score"]}, [34, 14, 11, 11, 9, 9, 12, 9, 8, 40])
    row = 0
    for rtype, a in sorted(by_type.items(), key=lambda x: (-(x[1].total - x[1].compliant), -x[1].total)):
        row += 1
        top = a.causes.most_common(1)
        line = [rtype, type_service.get(rtype, ""), a.total, a.compliant, a.managed["iac"], a.managed["manual"],
                a.managed["unknown"], a.rate, a.score, f"{top[0][0][0]} ({top[0][0][1]}) · {top[0][1]}" if top else None]
        for c, v in enumerate(line):
            book.cell(ws, row, c, v, {7: book.pct, 8: book.num1}.get(c))
    book.rate_colors(ws, 1, row, 7)
    ws.autofilter(0, 0, max(row, 1), len(cols) - 1)


def _causes(book, ws, t, causes, total):
    h, n = t["h"], t["notes"]
    cols = [h["tag"], h["code"], h["resources"], h["share"], h["explain"], h["values"], h["expected"], h["howto"], h["rule"],
            h["proposals"]]
    book.headers(ws, 0, cols, {3: n["share"], 9: n["proposals"]}, [24, 18, 11, 9, 50, 45, 40, 45, 28, 12])
    row = 0
    for (key, code), (count, values, expected, rule, with_fix) in sorted(causes.items(), key=lambda x: -x[1][0]):
        row += 1
        explain, howto = t["codes"].get(code, ("", ""))
        line = [key, code, count, _ratio(count, total), explain,
                ", ".join(f"{key}={v} ({c})" for v, c in values.most_common(5)), expected, howto, rule, with_fix]
        for c, v in enumerate(line):
            book.cell(ws, row, c, v, book.pct if c == 3 else book.wrap if c in (4, 7) else None)
    ws.autofilter(0, 0, max(row, 1), len(cols) - 1)


def _missing(book, ws, t, missing, keys):
    h = t["h"]
    cols = [h["tag"], h["missing"], h["empty"], h["invalid"], h["impacted"]]
    book.headers(ws, 0, cols, None, [28, 12, 12, 14, 18])
    row = 0
    order = keys + sorted(k for k in missing if k not in keys)
    for key in sorted(order, key=lambda k: -sum(missing.get(k, Counter()).values())):
        m = missing.get(key, Counter())
        row += 1
        for c, v in enumerate([key, m["missing"], m["empty"], m["invalid"], sum(m.values())]):
            book.cell(ws, row, c, v)
    ws.autofilter(0, 0, max(row, 1), len(cols) - 1)
