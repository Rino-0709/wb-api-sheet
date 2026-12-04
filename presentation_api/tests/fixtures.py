"""Synthetic DTO shape inspected in PrimeSellerFrontend/src/entities/manual."""

from copy import deepcopy


def seed_document():
    entity = {
        "version": 1,
        "created_at": "2026-09-01T12:00:00Z",
        "updated_at": "2026-09-01T12:00:00Z",
    }
    product = {
        **entity,
        "id": "demo-product",
        "cabinet_id": "cab_demo",
        "nm_id": "100001",
        "seller_article": "GRAPHITE",
        "title": "Synthetic Graphite",
        "image_url": None,
        "brand": None,
        "category": None,
        "active": True,
        "group_ids": [],
        "variant_count": 3,
        "current_unit_cost": {
            "value": "240.00", "status": "complete", "reason": None,
            "as_of": None, "maturity": None,
        },
    }
    variants = [
        {
            **entity,
            "id": name,
            "product_id": product["id"],
            "chrt_id": str(1001 + index),
            "barcodes": [str(1001 + index)],
            "size": size,
            "active": True,
            "cost": cost,
            "cost_status": "available",
            "supply": {
                "units_per_box": 12, "supplier_lead_days": 14,
                "wb_lead_days": 3, "decision_days": 2,
            },
        }
        for index, (name, size, cost) in enumerate([
            ("var_paid", "S", "480.00"),
            ("var_null", "M", None),
            ("var_zero", "L", "0.00"),
        ])
    ]
    modules = {name: {} for name in (
        "manual", "planning", "settings", "marketing", "inventory", "unit",
        "finance", "organization", "ai", "imports", "exports",
    )}
    modules["manual"] = {
        "products": [product], "variants": variants, "groups": [], "notes": [],
        "replay": {"retained": True},
    }
    return deepcopy({
        "modules": modules,
        "read_models": {"dashboard": {"bigint": "9007199254740993"}},
    })
