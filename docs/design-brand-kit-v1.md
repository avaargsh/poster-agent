# Brand Kit v1：版本、持久化绑定与编辑约束

## 范围与现有边界

Brand Kit 与现有 `POSTER_BRAND_RULES_FILE` 禁用词检查是不同层次：前者约束原生
`DesignDocument` 的结构化样式和保护角色，后者仍是独立的文案验收检查。
#253 实现的只读策略现在接入同一个 DesignRepository，**仅允许可信 Python 调用方**
在创建新设计时选择完整 BrandPolicy（kit + exact pin）；不会自动给存量设计加品牌。
旧版 HTTP multipart 创建没有品牌参数，Canvas 仍拒绝 schema v2，尚无公开品牌选择、
上传 Logo 或品牌迁移入口。不要把内部存储能力当作已交付 UI 或生产/法律合规。

## 合成演示配置

以下颜色取自现有确定性方形模板，非真实品牌：

```json
{
  "brand_id": "synthetic-summer",
  "version": 1,
  "palette": {
    "background": "#0b1f3a",
    "foreground": "#f8fafc",
    "accent": "#67e8f9"
  },
  "font_family": "Noto Sans CJK SC",
  "font_weights": [400, 700],
  "logo": null
}
```

- `parse_brand_kit` 读取最多 16 KiB 的严格 UTF-8 JSON，拒绝重复字段、未声明字段、
  非 JSON 常量、无效版本/ID、无效颜色、非法字体和不完整 Logo 引用。
- 品牌 ID、正整数版本、SHA-256 摘要组成 `BrandKitBinding`；摘要绑定规范 JSON
  以及独立的 `poster-agent/brand-kit/v1` 域。颜色统一小写、字体字重按数值排序，
  排列和颜色大小写不改变摘要。变更品牌内容须使用新的版本/摘要；此模块不是
  版本注册表，不能验证运营者的授权或历史版本发布。
- `logo` 可为空；非空必须有精确的 `asset_id`、`sha256`、`media_type` 与
  `byte_size`。固定字体为现有允许的系统字体，不引入外部字体或字体下载。
  具体字体文件指纹与栅格字形一致性由独立的字体验证链路处理。

## 只读校验

可信调用方须从服务端受信任的品牌注册/配置取得期望摘要；客户端提交的 kit
与自称摘要不能建立信任。

```python
from app.designs.brand_kit import (
    parse_brand_kit,
    validate_brand_document,
    validate_brand_transition,
)

kit = parse_brand_kit(operator_config_bytes)
# trusted_pin: 受信任版本注册记录；不能直接相信客户端提供的 pin。
validate_brand_document(authoritative_snapshot, kit=kit, pin=trusted_pin)
validate_brand_transition(
    authoritative_snapshot, projected_next_revision, kit=kit, pin=trusted_pin
)
```

文档校验要求：页面/背景矩形使用 background；标题、副标题、CTA 使用
foreground；价格、原价及装饰填充使用 accent；矩形描边限于三种 token。
不接受无法通过元数据确认色彩的图片背景。声明和使用的字体均须在允许列表内。
产品必须存在，并有完整素材元数据；配置 Logo 时必须存在独立的 Logo 节点，
使用精确的引用；未配置则不允许 Logo 节点。产品、价格、原价、CTA、Logo
（存在时）必须可见、不透明、无旋转且其节点框在页面内。

普通编辑候选校验要求同一文档、连续 revision、相同模板来源及页面尺寸，
前后均通过相同品牌 pin；价格事实、保护节点（包括几何、文字、样式、锁定状态）
和保护素材引用不变，不允许增删节点或改变堆叠顺序。初次品牌应用仅在可信创建路径；品牌升级尚不支持。普通历史恢复须维持同一品牌，
不允许通过提交一个自选 pin 绕过约束。

校验失败抛出 `BrandPolicyError`（稳定的 `BRAND_*` code）或模型验证异常。
校验不改写快照、不访问数据库/网络，不代替现有素材存储和渲染器对实际图片
字节的验证，也不保证字体印刷、文字溢出、节点遮挡、对比度或像素色彩质量。

## 新建、持久化与现有事务

```python
from app.designs.brand_kit import parse_brand_kit
from app.designs.models import BrandPolicy

kit = parse_brand_kit(operator_config_bytes)
policy = BrandPolicy(kit=kit, pin=trusted_pin)
document = repository.create(
    title="合成商品", price=price, product_bytes=synthetic_product_bytes,
    cta="立即购买", brand_policy=policy,
)
```

- 在既有方形模板的 revision 1 写入之前，根据 token 设置背景、填充、文字颜色和
  白名单内字重；保持业务事实、节点几何与产品素材。这个模板没有 Logo 槽，配置
  了 Logo 的品牌拒绝创建，不自动伪造 Logo 或位置。
- V2 文档的 `brand_policy` 包含完整 kit 与 pin；V1 不序列化空字段，历史
  JSON、spec_digest 和 asset_manifest_digest 保持字节/摘要兼容。V2 的现有审批
  spec_digest 自然包含品牌配置；不同品牌版本不能复用同一个批准。
- 在同一 SQLite 写事务内插入 design、初始 revision、head、资产索引和
  `design_brand_bindings` 文档级权威记录；首次 V2 创建将 `PRAGMA user_version`
  更新到 2。旧 V1 仍能由新实现读写；已合入 #239 的旧实现拒绝非零版本。
  版本标记和品牌记录不一致时，新实现拒绝启动/读取。这里的权威记录与快照均
  在受信任本地数据库内，不是防恶意管理员篡改的签名系统。
- 所有读取（包括审批目标和历史）对照文档级记录；命令投影拒绝任何违规中间操作，
  提案生成和应用走原命令路径；核心修订提交在事务内重新读取旧快照并验证候选。
  undo/redo/restore 不能丢失或替换品牌，也不继承之前修订的批准。
- 图片背景在当前品牌规则中无法通过 palette 校验，故品牌设计拒绝背景候选
  入场和应用，在候选预留、模型调用和新素材发布之前拒绝；其他 V1 行为不变。
- 新修订仍需显式批准，沿用现有渲染和受保护 SVG/PNG 输出。品牌绑定不授予审批、
  工具执行或发布权限。仍需独立字体/真实像素/人工质量审查。

## 后续集成门槛

1. 服务端版本注册与模板目录/槽位/布局/字体指纹绑定；不可用客户端 JSON 自选权威。
2. 对用户提供明确品牌选择、预览和确认，支持 V2 Canvas 解析和可见约束。暂不
   开启 V2 的公开创建能力；Logo 槽、版本迁移与初次应用存量设计尚不支持。
3. 进行独立安全审查、隔离备份恢复/升级回滚演练、真实浏览器及准确版本 CPU 容器
   验收；部署时必须排除未实现 #239 的老可执行文件。
4. 发布仍受 #227 约束。本阶段不执行模型调用、字体/Logo 下载或生产部署。
