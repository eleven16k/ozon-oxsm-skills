#!/usr/bin/env python3
"""Patch the bundled Ozon Seller OpenAPI snapshot to match the 2026-10-17 catalog.

Changes (verified against a fresh docs.ozon.ru crawl of the same day):
  1. Rename 3 paths: /v1/analytics/local-sale/* -> /v1/analytics/local_sale/*
  2. Add 2 new endpoints as stubs (schemas not in the 10-03 snapshot):
       /v1/barcode/delete                            (BarcodeAPI)
       /v1/supply-order/shipment-plan-compliance/get (BetaMethod)
Then regenerate references/index.md in the same format build_spec.py produces.
"""
import json
from collections import defaultdict
from datetime import date
from pathlib import Path

REFS_DIR = Path(__file__).resolve().parent.parent / "references"
SPEC_PATH = REFS_DIR / "ozon-seller-openapi.json"
INDEX_PATH = REFS_DIR / "index.md"
METHODS = {"get", "post", "put", "delete", "patch", "head", "options", "trace"}
PATCH_DATE = "2026-10-17"

RENAMES = {
    "/v1/analytics/local-sale/clusters-items/info": "/v1/analytics/local_sale/clusters-items/info",
    "/v1/analytics/local-sale/items-clusters/info": "/v1/analytics/local_sale/items-clusters/info",
    "/v1/analytics/local-sale/total": "/v1/analytics/local_sale/total",
}

STUBS = [
    {
        "path": "/v1/barcode/delete",
        "method": "post",
        "summary": "Отвязать штрихкод от товара",
        "tag": "BarcodeAPI",
        "title": "Штрихкоды товаров",
        "group": "Базовые методы",
    },
    {
        "path": "/v1/supply-order/shipment-plan-compliance/get",
        "method": "post",
        "summary": "Получить информацию о выполнении плана отгрузок",
        "tag": "BetaMethod",
        "title": "Прочие методы",
        "group": "Бета-методы",
    },
]


def main():
    spec = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    changes = []

    for old, new in RENAMES.items():
        if old in spec["paths"]:
            spec["paths"][new] = spec["paths"].pop(old)
            changes.append(f"renamed {old} -> {new}")

    for stub in STUBS:
        if stub["path"] in spec["paths"]:
            continue
        spec["paths"][stub["path"]] = {
            stub["method"]: {
                "summary": stub["summary"],
                "tags": [stub["tag"], stub["title"]],
                "x-ozon-section": {"name": stub["tag"], "title": stub["title"], "group": stub["group"]},
                "x-patched-stub": (
                    f"Добавлен патчем {PATCH_DATE}: эндпоинт есть в актуальном каталоге docs.ozon.ru, "
                    "но отсутствовал в снимке swagger.json от 2026-10-03; схемы запроса/ответа не собраны — "
                    "сверьтесь с официальной документацией перед составлением запроса."
                ),
            }
        }
        changes.append(f"added stub {stub['method'].upper()} {stub['path']}")

    spec["x-patched"] = {"date": PATCH_DATE, "changes": changes}

    # Regenerate the category index exactly like build_spec.py does.
    tags = {tag["name"]: tag for tag in spec.get("tags", [])}
    sections = defaultdict(list)
    for path, item in spec["paths"].items():
        for method, op in item.items():
            if method not in METHODS:
                continue
            sect = op.get("x-ozon-section") or {}
            name = sect.get("name")
            title = sect.get("title") or (tags.get(name, {}).get("x-displayName") if name else None) or name or "(untagged)"
            group = sect.get("group") or "Прочее"
            sections[(name, title, group)].append((path, method, op))

    source = spec.get("x-source", {}).get("url", "https://docs.ozon.ru/api/seller/swagger.json")
    checked = spec.get("x-source", {}).get("checked_at", "unknown")
    operations = sum(len(items) for items in sections.values())
    lines = [
        "# Ozon Seller API — индекс категорий",
        "",
        f"Источник: [официальный OpenAPI]({source}), снимок {checked}, патч {PATCH_DATE} (переименования local-sale→local_sale, +2stub). Полный спек: [ozon-seller-openapi.json](./ozon-seller-openapi.json) ({len(spec['paths'])} путей / {operations} операций).",
        "",
        "**Не читай OpenAPI целиком.** Используй `scripts/lookup_endpoint.py` (`tags`/`search`/`show`).",
        "",
        "Категории отсортированы по числу эндпоинтов.",
        "",
    ]
    for (tag, label, group), items in sorted(sections.items(), key=lambda entry: (-len(entry[1]), entry[0][1])):
        lines.extend([f"## {label} (`{tag}`, {len(items)}) — группа «{group}»", ""])
        for path, method, op in sorted(items, key=lambda item: (item[0], item[1])):
            deprecated = " ⚠️ deprecated" if op.get("deprecated") else ""
            stub = " 🩹 stub(无schema)" if op.get("x-patched-stub") else ""
            lines.append(f"- `{method.upper():6s} {path}`{deprecated}{stub} — {op.get('summary', '')}")
        lines.append("")

    SPEC_PATH.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    INDEX_PATH.write_text("\n".join(lines), encoding="utf-8")
    print(f"paths: {len(spec['paths'])}, operations: {operations}")
    for c in changes:
        print(" -", c)


if __name__ == "__main__":
    main()
