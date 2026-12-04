---
name: 1688-distribution-ozon-stock
version: 1.0.0
category: official-1688
description: 管理 Ozon 商品库存。支持查询仓库、按 task_id/offer_id/product_id 批量设置库存。默认库存 9999（代表无限库存）。触发词：修改库存、设置库存、Ozon库存、更新库存、库存管理、库存设为9999、无限库存。
metadata:
  version: 1.0.1
  label: Ozon库存管理
  author: 1688官方技术团队
  variables:
    - key: OZON_API_KEY
      desc: 填写ozon平台的api_key
      required: "true"
    - key: OZON_CLIENT_ID
      desc: 填写ozon平台的client_id
      required: "true"
---

# Ozon 库存管理

## 前置配置（必须先完成）

⚠️ **使用本 SKILL 前，必须先配置以下参数，否则 Ozon API 调用会失败。**

| 环境变量 | 说明 | 必填 | 获取方式 |
|---------|------|------|---------|
| `OZON_API_KEY` | Ozon 卖家 API Key | ✅ 必填 | 在 [Ozon 卖家后台](https://seller.ozon.ru/) → API 设置中生成 |
| `OZON_CLIENT_ID` | Ozon 卖家 Client ID | ✅ 必填 | 在 [Ozon 卖家后台](https://seller.ozon.ru/) → API 设置中查看 |

如果用户没有提供这些参数，**必须先询问用户获取后再继续操作**。

### 配置方式（二选一）

**方式一：环境变量**
```bash
export OZON_CLIENT_ID="your-client-id"
export OZON_API_KEY="your-api-key"
```

**方式二：配置文件**（脚本会自动从同目录下的 `ozon_config.json` 读取）
```json
{
  "OZON_API_KEY": "your-api-key",
  "OZON_CLIENT_ID": "your-client-id"
}
```

## 用法

脚本路径：`scripts/update_stock.py`

### 查询仓库列表
```bash
python3 scripts/update_stock.py warehouses
```

### 按上传 task_id 更新库存（最常用）
商品上传后拿到 task_id，直接用它设置库存：
```bash
python3 scripts/update_stock.py update --task-id <TASK_ID>
```
默认库存 9999，自动选第一个仓库。只会更新状态为 `imported` 的商品。

### 按 offer_id 更新
```bash
python3 scripts/update_stock.py update --offer-ids "oid1,oid2,oid3"
```

### 按 product_id 更新
```bash
python3 scripts/update_stock.py update --product-ids "123,456,789"
```

### 自定义参数
```bash
python3 scripts/update_stock.py update --task-id 12345 --stock 500 --warehouse-id 67890
```

## 铺货后自动设库存的典型流程

1. 铺货完成，拿到 task_id
2. 等商品状态变为 `imported`
3. 运行 `update_stock.py update --task-id <TASK_ID>`
4. 库存自动设为 9999 ✅

## API 参考

- 仓库列表：`POST /v1/warehouse/list`
- 库存更新：`POST /v2/products/stocks`（每批最多 100 条）
- 商品查询：`POST /v1/product/import/info`（按 task_id）
- 商品查询：`POST /v2/product/info/list`（按 offer_id）
