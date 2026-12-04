# 认证与租户

## 凭证来源

1. **环境变量 `SPE_API_KEY`**（最高优先级，推荐）——服务密钥，请求头 `X-API-Key`，
   适合 skill/脚本/无人值守机器，租户级、可撤销、可限能力域。在 SPE 网页
   「系统设置 → API 密钥」自助创建（勾选生图能力域），明文只显示一次。
2. **环境变量 `SPE_TOKEN`**——用调用方给的登录 JWT（`Authorization: Bearer`），适合临时调试。

租户身份由凭证自动识别：服务密钥在 SPE 侧等同该租户管理员，JWT 自带 tenantId，
因此积分归属自动正确，不需要（也不允许）直连生产库解密或自签令牌。

## 租户怎么选

- 租户由凭证锁定，`--tenant` 参数只作防呆校验：传入的 id/名称须匹配当前凭证的租户，
  否则报错。不传则用当前租户。
- 查看当前租户与余额：`tenants` 子命令（走 `GET /api/v1/tenants/current`）。
- 余额单位是**厘**，1 积分 = 10 厘。

## 权限

- 采集箱套图端点要 `integration:write` / `integration:read` 权限（按能力域解析）。
  租户 ADMIN 通常具备；用 USER 角色的账号会 403。
- 直生 `generate-hosted` 只要登录即可，按凭证识别的 tenantId 扣该租户积分。
- 订阅校验走后端数据库（`subscriptionService.isSubscriptionActive(tenantId)`），不读 claims；
  租户订阅过期会被 403「订阅已过期，请续费后继续使用」拦下。

## 环境变量一览

| 变量 | 默认 | 说明 |
|---|---|---|
| `SPE_BASE_URL` | `https://ozon.oxsm.gz.cn` | SPE 后端地址 |
| `SPE_API_KEY` | 空 | 服务密钥（推荐），请求头 `X-API-Key` |
| `SPE_TOKEN` | 空 | 直接给 JWT 时用 |
| `SPE_IMAGE_CACHE` | `~/.cache/spe-product-image` | 运行记录目录 |
