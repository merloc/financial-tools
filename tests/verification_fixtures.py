from decimal import Decimal

from audit_core.facts import AmountFact, Period


def fact(
    fact_id, concept, value, *, statement="资产负债表", row=1,
    role="item", note_reference="", components=None, table_title="",
    measure_role="reported_amount", source_type="GENERIC_TABLE",
    note_links=None, column=1,
):
    period = (
        Period("as_of", as_of="2025-12-31")
        if statement in {"资产负债表", "附注"}
        else Period("flow", start_date="2025-01-01", end_date="2025-12-31")
    )
    evidence = {
        "raw_label": concept,
        "statement_type": statement,
        "table_id": "T1",
        "table_title": table_title,
        "row_index": row,
        "column_index": column,
        "row_role": role,
        "note_reference": note_reference,
    }
    if components is not None:
        evidence["component_fact_ids"] = list(components)
    if note_links is not None:
        evidence["note_links"] = list(note_links)
    return AmountFact(
        id=fact_id, document_sha256="hash", raw_amount=str(value),
        value=Decimal(str(value)), page=1, location="table:1", entity="test",
        scope="合并", concept_id=concept, period=period,
        measure_role=measure_role, currency="人民币", unit="百万元",
        source_type=source_type, source_path=("table",), method="pdf-text",
        confidence=0.95, evidence=evidence,
    )
