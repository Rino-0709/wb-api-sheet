import os

os.environ.setdefault("FERNET_KEY", "r5KjSphiT1ALFIXMemWmuTYdVDKgp3_-dw7UQaCP9Tc=")
os.environ.setdefault("BOT_TOKEN", "test")
os.environ["DEBUG"] = "false"

from services.storage.rnp_sku_metrics import (
    _planning_variant_values_with_snapshot_fallback,
)


def test_marketing_share_uses_snapshot_when_manual_value_is_missing() -> None:
    values = _planning_variant_values_with_snapshot_fallback(
        [
            (
                "planning_snapshot_variant",
                "412496871|vendor:Альгитин_1л|size:",
                "internal_ads",
                "1000",
            )
        ],
        nm_id=412496871,
        barcode="2043922385464",
    )

    assert values["internal_ads"] == 1000


def test_manual_marketing_share_overrides_snapshot_default() -> None:
    values = _planning_variant_values_with_snapshot_fallback(
        [
            (
                "planning_snapshot_variant",
                "412496871|vendor:Альгитин_1л|size:",
                "internal_ads",
                "1000",
            ),
            (
                "planning_variant",
                "412496871|vendor:Альгитин_1л|size:",
                "internal_ads",
                "1500",
            ),
        ],
        nm_id=412496871,
        barcode="2043922385464",
    )

    assert values["internal_ads"] == 1500
