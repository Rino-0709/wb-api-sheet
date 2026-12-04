"""Typed local projections of the canonical manual DTO, never Sheets models."""

from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError, field_validator

from presentation_api.errors import invalid_document
from presentation_api.models import canonical_json

Identifier = Annotated[str, Field(strict=True, min_length=1, max_length=256)]
Cost = Annotated[str, Field(strict=True, pattern=r"^[0-9]+(?:\.[0-9]+)?$", max_length=1000)]


class Product(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)
    id: Identifier
    cabinet_id: Identifier
    nm_id: Identifier
    seller_article: str
    title: str
    active: StrictBool | None


class Variant(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)
    id: Identifier
    product_id: Identifier
    chrt_id: str | None
    size: str | None
    active: StrictBool
    cost: Cost | None
    cost_status: str
    barcodes: list[str]

    @field_validator("cost_status")
    @classmethod
    def known_status(cls, value):
        if value not in {"available", "restricted"}:
            raise ValueError("Invalid cost status")
        return value


class Manual(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)
    products: list[Product]
    variants: list[Variant]
    groups: list[dict]
    notes: list[dict]


def parse_manual(document):
    try:
        manual = Manual.model_validate(document)
    except ValidationError:
        raise invalid_document() from None
    products = {item.id: item for item in manual.products}
    variants = {item.id: item for item in manual.variants}
    if len(products) != len(manual.products) or len(variants) != len(manual.variants):
        raise invalid_document()
    if any(item.product_id not in products for item in manual.variants):
        raise invalid_document()
    if any(item.cost_status == "restricted" and item.cost is not None for item in manual.variants):
        raise invalid_document()
    return manual


async def project_manual(connection, workspace, document, revision, mutation_id):
    manual = parse_manual(document)
    products = {item.id: item for item in manual.products}
    before = {row["variant_id"]: dict(row) for row in await connection.fetch("""
        SELECT v.*, p.cabinet_id, p.nm_id FROM public.presentation_variants v
        JOIN public.presentation_products p USING (workspace_id, product_id)
        WHERE v.workspace_id=$1
    """, workspace)}
    after = {}
    for item in manual.variants:
        product = products[item.product_id]
        after[item.id] = {
            "variant_id": item.id, "product_id": item.product_id,
            "cabinet_id": product.cabinet_id, "nm_id": product.nm_id,
            "chrt_id": item.chrt_id,
            "cost": Decimal(item.cost) if item.cost is not None else None,
        }

    # Rebuild only this workspace's current projection. History has no cascading
    # product/variant FK, and the caller holds the workspace lock throughout.
    await connection.execute("DELETE FROM public.presentation_cabinets WHERE workspace_id=$1", workspace)
    await connection.executemany(
        "INSERT INTO public.presentation_cabinets(workspace_id,cabinet_id) VALUES ($1,$2)",
        [(workspace, cabinet) for cabinet in sorted({p.cabinet_id for p in manual.products})],
    )
    await connection.executemany("""
        INSERT INTO public.presentation_products
        (workspace_id,product_id,cabinet_id,nm_id,seller_article,title,active)
        VALUES ($1,$2,$3,$4,$5,$6,$7)
    """, [(workspace, p.id, p.cabinet_id, p.nm_id, p.seller_article, p.title, p.active) for p in manual.products])
    await connection.executemany("""
        INSERT INTO public.presentation_variants
        (workspace_id,variant_id,product_id,chrt_id,size,active,cost,cost_status,barcodes)
        VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9::jsonb)
    """, [(
        workspace, v.id, v.product_id, v.chrt_id, v.size, v.active,
        after[v.id]["cost"], v.cost_status, canonical_json(v.barcodes),
    ) for v in manual.variants])

    audit = []
    for variant_id in sorted(before.keys() | after.keys()):
        old, new = before.get(variant_id), after.get(variant_id)
        if old is not None and new is not None and old["cost"] == new["cost"]:
            continue
        identity = new if new is not None else old
        event = "created" if old is None else "deleted" if new is None else "changed"
        audit.append((
            workspace, variant_id, identity["product_id"], identity["cabinet_id"],
            identity["nm_id"], identity["chrt_id"],
            old["cost"] if old is not None else None,
            new["cost"] if new is not None else None, event, revision, mutation_id,
        ))
    await connection.executemany("""
        INSERT INTO public.presentation_cost_history
        (workspace_id,variant_id,product_id,cabinet_id,nm_id,chrt_id,
         previous_cost,cost,event,revision,mutation_id)
        VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)
    """, audit)
