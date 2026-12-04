#!/usr/bin/env python3
"""Ozon 库存管理：查询仓库、按 task_id/offer_id/product_id 批量设置库存。

用法（与 SKILL.md 契约一致）:
  python3 scripts/update_stock.py warehouses
  python3 scripts/update_stock.py update --task-id <TASK_ID>
  python3 scripts/update_stock.py update --offer-ids "oid1,oid2"
  python3 scripts/update_stock.py update --product-ids "123,456"
  python3 scripts/update_stock.py update --task-id 12345 --stock 500 --warehouse-id 67890

仅用标准库；凭据取环境变量 OZON_CLIENT_ID / OZON_API_KEY，
缺省回退到脚本同目录下的 ozon_config.json。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

OZON_BASE_URL = "https://api-seller.ozon.ru"
WAREHOUSE_LIST_PATH = "/v1/warehouse/list"
STOCKS_PATH = "/v2/products/stocks"
IMPORT_INFO_PATH = "/v1/product/import/info"
PRODUCT_INFO_LIST_PATH = "/v2/product/info/list"

BATCH_LIMIT = 100  # /v2/products/stocks 每批最多 100 条


def log(msg: str, level: str = "INFO") -> None:
    print(f"[{level}] {msg}", file=sys.stderr)


def print_json(data) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


class SkillError(Exception):
    """面向用户可读的错误。"""


def load_config() -> dict:
    client_id = os.environ.get("OZON_CLIENT_ID", "").strip()
    api_key = os.environ.get("OZON_API_KEY", "").strip()
    if not client_id or not api_key:
        config_path = Path(__file__).resolve().parent / "ozon_config.json"
        if config_path.is_file():
            try:
                data = json.loads(config_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as e:
                raise SkillError(f"ozon_config.json 解析失败: {e}") from e
            client_id = client_id or str(data.get("OZON_CLIENT_ID", "")).strip()
            api_key = api_key or str(data.get("OZON_API_KEY", "")).strip()
    if not client_id or not api_key:
        raise SkillError(
            "缺少 Ozon 凭据：请设置环境变量 OZON_CLIENT_ID / OZON_API_KEY，"
            "或在脚本同目录放置 ozon_config.json。"
        )
    return {"client_id": client_id, "api_key": api_key}


def ozon_post(config: dict, path: str, payload: dict):
    """调用 Ozon Seller API；非 2xx 时把响应体带进错误信息。"""
    req = urllib.request.Request(
        f"{OZON_BASE_URL}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Client-Id": config["client_id"],
            "Api-Key": config["api_key"],
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:2000]
        raise SkillError(f"Ozon API {path} 返回 HTTP {e.code}: {body}") from e
    except urllib.error.URLError as e:
        raise SkillError(f"Ozon API {path} 网络请求失败: {e.reason}") from e


def list_warehouses(config: dict) -> list:
    data = ozon_post(config, WAREHOUSE_LIST_PATH, {})
    return data.get("result", [])


def cmd_warehouses(config: dict) -> int:
    warehouses = list_warehouses(config)
    table = [
        {"warehouse_id": w.get("warehouse_id"), "name": w.get("name"), "type": w.get("type")}
        for w in warehouses
    ]
    log(f"共 {len(table)} 个仓库")
    print_json(table)
    return 0


def parse_ids(raw: str, as_int: bool) -> list:
    values = [v.strip() for v in raw.split(",") if v.strip()]
    if not values:
        raise SkillError("ID 列表为空")
    if as_int:
        try:
            values = [int(v) for v in values]
        except ValueError as e:
            raise SkillError(f"product_id 必须是数字: {e}") from e
    return values


def resolve_product_ids_by_task(config: dict, task_id: int) -> list:
    """按上传任务取 imported 商品的 product_id。"""
    data = ozon_post(config, IMPORT_INFO_PATH, {"task_id": int(task_id)})
    items = data.get("result", {}).get("items", [])
    imported = [it for it in items if it.get("status") == "imported"]
    skipped = len(items) - len(imported)
    if skipped:
        log(f"任务 {task_id} 中 {skipped} 个商品未 imported，已跳过", "WARN")
    product_ids = [it["product_id"] for it in imported if it.get("product_id")]
    if not product_ids:
        raise SkillError(f"任务 {task_id} 中没有状态为 imported 的商品，无法设置库存")
    return product_ids


def resolve_product_ids_by_offers(config: dict, offer_ids: list) -> list:
    """按 offer_id 查询商品，取 product_id。"""
    data = ozon_post(config, PRODUCT_INFO_LIST_PATH, {"offer_id": offer_ids})
    items = data.get("result", {}).get("items", []) or data.get("items", [])
    product_ids = []
    for it in items:
        pid = it.get("product_id") or it.get("id")
        if pid:
            product_ids.append(int(pid))
    if not product_ids:
        raise SkillError("按 offer_id 未查询到任何商品")
    found_offers = {it.get("offer_id") for it in items}
    missing = [o for o in offer_ids if o not in found_offers]
    if missing:
        log(f"以下 offer_id 未找到，已跳过: {','.join(map(str, missing))}", "WARN")
    return product_ids


def cmd_update(config: dict, args) -> int:
    selectors = [
        ("task-id", args.task_id),
        ("offer-ids", args.offer_ids),
        ("product-ids", args.product_ids),
    ]
    chosen = [name for name, value in selectors if value]
    if len(chosen) != 1:
        raise SkillError(
            "必须且只能指定 --task-id / --offer-ids / --product-id 三者之一，当前选定: "
            + (", ".join(chosen) or "无")
        )

    if args.task_id:
        if not str(args.task_id).isdigit():
            raise SkillError("task-id 必须是数字")
        product_ids = resolve_product_ids_by_task(config, int(args.task_id))
        log(f"任务 {args.task_id} 解析出 {len(product_ids)} 个 imported 商品")
    elif args.offer_ids:
        product_ids = resolve_product_ids_by_offers(config, parse_ids(args.offer_ids, as_int=False))
        log(f"offer_id 解析出 {len(product_ids)} 个商品")
    else:
        product_ids = parse_ids(args.product_ids, as_int=True)
        log(f"直接指定 {len(product_ids)} 个 product_id")

    warehouse_id = args.warehouse_id
    if warehouse_id is None:
        warehouses = list_warehouses(config)
        if not warehouses:
            raise SkillError("店铺没有可用仓库，请先在 Ozon 后台创建仓库")
        warehouse_id = warehouses[0].get("warehouse_id")
        log(f"未指定仓库，自动选用第一个仓库: {warehouse_id} ({warehouses[0].get('name', '')})")
    else:
        warehouse_id = int(warehouse_id)

    total_success = 0
    failures = []
    for start in range(0, len(product_ids), BATCH_LIMIT):
        batch = product_ids[start : start + BATCH_LIMIT]
        stocks = [
            {"product_id": int(pid), "stock": int(args.stock), "warehouse_id": int(warehouse_id)}
            for pid in batch
        ]
        data = ozon_post(config, STOCKS_PATH, {"stocks": stocks})
        result = data.get("result", []) or []
        for r in result:
            if r.get("updated"):
                total_success += 1
            else:
                failures.append(
                    {
                        "product_id": r.get("product_id"),
                        "offer_id": r.get("offer_id"),
                        "errors": r.get("errors", []),
                    }
                )
        log(f"批次 {start // BATCH_LIMIT + 1}: 提交 {len(batch)} 条")

    log(f"完成：成功 {total_success}，失败 {len(failures)}（库存={args.stock}, 仓库={warehouse_id}）")
    print_json(
        {
            "stock": int(args.stock),
            "warehouse_id": warehouse_id,
            "requested": len(product_ids),
            "updated": total_success,
            "failed": failures,
        }
    )
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Ozon 库存管理（仓库查询 / 批量设库存）")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("warehouses", help="查询仓库列表")

    p_update = sub.add_parser("update", help="批量设置库存")
    p_update.add_argument("--task-id", help="商品上传任务ID（只更新 imported 商品）")
    p_update.add_argument("--offer-ids", help='offer_id 列表，逗号分隔，如 "oid1,oid2"')
    p_update.add_argument("--product-ids", help="product_id 列表，逗号分隔，如 \"123,456\"")
    p_update.add_argument("--stock", default="9999", help="库存值（默认 9999，代表无限库存）")
    p_update.add_argument("--warehouse-id", help="仓库ID（缺省用第一个仓库）")

    args = parser.parse_args()

    try:
        if args.command == "update" and not str(args.stock).lstrip("-").isdigit():
            raise SkillError("stock 必须是整数")
        config = load_config()
        if args.command == "warehouses":
            return cmd_warehouses(config)
        return cmd_update(config, args)
    except SkillError as e:
        print(str(e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
