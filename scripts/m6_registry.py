"""Shared M6 cohort registry checks for pre-run and final evidence gates."""

from __future__ import annotations

import hashlib
import json
import re

MIN_SKUS = 20
SKU = re.compile(r"^[A-Za-z0-9_-]{2,64}$")

REGISTRY_FIELDS = (
    "cohort_id",
    "sku_id",
    "product_category",
    "product_family_id",
    "variant_or_packaging_condition",
    "source_asset_authorization_status",
    "authorization_evidence_ref",
    "logo_authorization_status",
    "source_image_sha256",
    "distinct_sku_verified",
    "duplicate_source_image_reviewed",
    "reviewer_alias",
    "notes",
)


def request_set_sha256(prepared_by_sku: dict) -> str:
    """Commit to the full set of validated, path-independent request hashes."""
    pairs = [[sku, item["request_sha256"]] for sku, item in sorted(prepared_by_sku.items())]
    return hashlib.sha256(json.dumps(pairs, separators=(",", ":")).encode()).hexdigest()


def inspect_registry(
    registry_rows: list[dict],
    prepared_by_sku: dict,
    source_hash_by_sku: dict,
    *,
    expected_cohort_id: str | None = None,
    source_label: str = "M5g journal",
) -> tuple[str, list[str], list[str]]:
    """Check operator declarations, source digests and exact SKU coverage.

    An absent expected cohort ID is for pre-run use only. The final gate
    must receive the journal-derived ID. Neither mode attests authorization.
    """
    expected_skus = set(prepared_by_sku)
    errors: list[str] = []
    warnings: list[str] = []
    cohort_ids = {row["cohort_id"] for row in registry_rows if row["cohort_id"]}
    if len(cohort_ids) != 1 or any(not row["cohort_id"] for row in registry_rows):
        errors.append("M6 registry 必须使用且仅使用一个非空 cohort_id")
    cohort_id = min(cohort_ids, default="")
    if expected_cohort_id is not None and cohort_id and cohort_id != expected_cohort_id:
        errors.append("M6 cohort_id 必须由当前 M5g journal SHA-256 派生")
    registry_by_sku: dict[str, dict] = {}
    for index, row in enumerate(registry_rows, start=2):
        sku = row["sku_id"]
        if not SKU.fullmatch(sku):
            errors.append(f"registry 第 {index} 行 sku_id 不合法")
            continue
        if sku in registry_by_sku:
            errors.append(f"registry 中 sku_id 重复：{sku}")
            continue
        registry_by_sku[sku] = row
        if sku not in expected_skus:
            errors.append(f"registry 含冻结 M5g CSV 之外的 SKU：{sku}")
            continue
        prepared_item = prepared_by_sku[sku]
        if row["source_asset_authorization_status"] != "AUTHORIZED":
            errors.append(f"{sku}: 商品素材授权状态不是 AUTHORIZED")
        if not row["authorization_evidence_ref"]:
            errors.append(f"{sku}: 缺少本地授权证据引用")
        if row["logo_authorization_status"] not in {"AUTHORIZED", "NOT_APPLICABLE"}:
            errors.append(f"{sku}: Logo 授权状态无效")
        if (
            prepared_item.get("logo_sha256") is None
            and row["logo_authorization_status"] != "NOT_APPLICABLE"
        ):
            errors.append(f"{sku}: M5g 未使用 Logo，registry 应标 NOT_APPLICABLE")
        if (
            prepared_item.get("logo_sha256") is not None
            and row["logo_authorization_status"] != "AUTHORIZED"
        ):
            errors.append(f"{sku}: M5g 使用了 Logo，但 registry 未标 AUTHORIZED")
        if row["source_image_sha256"] != source_hash_by_sku.get(sku):
            errors.append(f"{sku}: registry 源图 SHA-256 与 {source_label} 不一致")
        if not re.fullmatch(r"[0-9a-f]{64}", row["source_image_sha256"]):
            errors.append(f"{sku}: registry 源图 SHA-256 格式无效")
        if row["distinct_sku_verified"] != "YES":
            errors.append(f"{sku}: distinct_sku_verified 必须是 YES")
        if row["duplicate_source_image_reviewed"] != "YES":
            errors.append(f"{sku}: duplicate_source_image_reviewed 必须是 YES")
        for field in (
            "product_category",
            "product_family_id",
            "variant_or_packaging_condition",
            "reviewer_alias",
        ):
            if not row[field]:
                errors.append(f"{sku}: registry 字段 {field} 不能为空")

    if set(registry_by_sku) != expected_skus:
        errors.append("M6 registry 的 SKU 集合必须与冻结 M5g CSV 完全一致")
    if len(registry_rows) != len(expected_skus):
        errors.append("M6 registry 必须恰好每个 SKU 一行")
    if len({row["product_category"] for row in registry_rows if row["product_category"]}) < 2:
        warnings.append("cohort 只记录到一种商品类别；请确认样本覆盖是否足够多样")
    if len({row["product_family_id"] for row in registry_rows if row["product_family_id"]}) < 2:
        warnings.append("cohort 只记录到一个商品家族；请确认是否把近似变体误当成独立样本")

    source_hashes = list(source_hash_by_sku.values())
    if len(set(source_hashes)) < len(source_hashes):
        warnings.append("不同 SKU 存在重复源图 SHA-256；已保留样本，但需在最终汇总中报告")
    return cohort_id, errors, warnings
