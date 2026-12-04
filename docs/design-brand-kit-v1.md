# Brand Kit v1：版本、持久化绑定与编辑约束

## 范围与现有边界

Brand Kit 与现有 `POSTER_BRAND_RULES_FILE` 禁用词检查是不同层次：前者约束原生
`DesignDocument` 的结构化样式和保护角色，后者仍是独立的文案验收检查。
#253 实现的只读策略现在接入同一个 DesignRepository；品牌创建通过可信 Python 服务
从运营端注册表选择精确 pin，底层完整 BrandPolicy（kit + exact pin）仍只接受可信调用方。
不会自动给存量设计加品牌。HTTP 提供只读品牌目录，旧版 multipart 创建没有品牌参数，
Canvas 支持打开既有 schema v2，尚无公开 V2 创建、上传 Logo 或品牌迁移入口。
不要把内部存储能力当作已交付 UI 或生产/法律合规。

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
  排列和颜色大小写不改变摘要。变更品牌内容须使用新的版本/摘要；纯策略模块不负责
  版本注册或验证运营者授权。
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

## 运营端版本注册与选择

本地服务支持可选 `POSTER_DESIGN_BRAND_REGISTRY_FILE`，例如：

```bash
export POSTER_DESIGN_BRAND_REGISTRY_FILE="$PWD/docs/examples/brand-registry.synthetic.json"
# 使用既有本地启动命令启动服务，重启后新配置才生效。
curl http://127.0.0.1:8000/api/design-brand-kits
```

[合成品牌注册文件](examples/brand-registry.synthetic.json) 仅用于离线演示。运营端
文件是信任来源，格式为 `{"schema_version":1,"entries":[{"kit":{...},"pin":{...}}]}`。
pin 的 brand_id、version 和 digest 必须与规范化 kit 完全相等；不得用客户端配置
作为新的权威，也不自动选择“最新版本”。注册表最多 64 个版本、256 KiB，严格
UTF-8 JSON，拒绝重复字段、未知字段、同品牌同版本的重复条目（即使内容相同）、
不匹配的 digest、特殊文件及末级符号链接。任何一个条目失败均不加载整份注册表。
目录父路径和配置文件由运营端控制，不提供 HTTP 上传或修改接口；不含 Logo
实际字节、运营凭证或服务器路径。使用合成配置时目录可读取但不会启动模型。

- `GET /api/design-brand-kits` 返回按 (brand_id, version) 排序的 `entries`，
  每项含精确 kit 与 pin，并明确 `public_create_enabled: false`。
  不配置时返回空目录；配置错误时返回 503 / `BRAND_REGISTRY_UNAVAILABLE`，
  不泄露文件路径/内容。只读查询不初始化设计数据库或素材目录。
- 生命周期启动时一次性读取，文件或环境变量后续变更不影响当前进程；重启后生效。
  错误配置不阻断既有 V1 创建/编辑，也不自动降级有品牌的创建请求。
- 可信 Python 服务使用 `manager.create_branded(brand_pin=selected_pin, ...)`：
  selector 必须为 `BrandKitBinding`，先从注册表精确查找，再打开设计仓库，
  沿用已有事务。不存在的版本、错误摘要或非法 selector 在写入前拒绝，
  不接收客户端 kit、自称权威或“最新”别名。必选 Logo 仍因固定模板无槽拒绝创建。
- 删除或替换配置不重写已有 V2 文档，也不影响原有保护策略；历史记录读取使用
  快照与文档级锚点，而不是当前注册表。运营端必须按版本发布新内容；注册表
  拒绝单次配置内身份冲突，**不是跨部署的持久化版本发布历史**。
  跨重启若运营端错误复用 ID/version，旧 digest 不会解析到新内容，
  但不提供全局版本不可复用、签名或运营者权限认证。
- 此环境变量是本地进程配置；容器部署若使用，之后仍需明确只读挂载与精确
  部署验证（本轮未修改 Compose/容器路径）。目录暴露给现有本地 HTTP 边界，
  不支持多租户或额外权限认证；不要配置私密业务品牌标识或素材。

## V2 Canvas（已有设计）

打开已由可信服务创建的 V2 设计时，Canvas 展示绑定品牌 ID / version / digest、
颜色和允许字体字重。浏览器只校验配置格式及 pin/kit 的身份一致性，并在同文档
修订或历史读取时拒绝绑定漂移；摘要权威性、保护规则和审批由服务器验证。
V1 文档不得携带非预期品牌字段，未知版本继续拒绝。

本阶段只开放未锁定且可见的标题/副标题文案修改，以及已有撤销、重做、历史
预览/恢复和审核导出。其他图层只读；所有 V2 布局变换、颜色/字重、图层锁及排序、
AI 修改、修改建议和背景/视觉修复按钮禁用。此保守 UI 子集小于服务端允许的编辑
集合，不是新的授权边界。后端始终对所有客户端强制品牌策略。
公开新建表单继续创建 V1，品牌目录公开只读；不把已有 V2 查看编辑能力与新建
带品牌模板的完整产品流程混淆。

## 六种模板的品牌 PNG 候选预览

Canvas「模板预览」支持选择模板、可选注册品牌、上传商品图并填写标题/价格/CTA。
默认路径仍为历史 SVG 预览；选择品牌后仅返回本地测量的 PNG 候选，不在失败时
自动降级。注册品牌和固定字体均为运营端授权，不接受客户端上传字体或完整 kit。

例如 Ubuntu 已安装 Noto CJK 字体的本地演示（运营端须独立确认实际字体文件、
许可、SHA256、TTC face index 以及字重；以下仅演示本机文件的摘要计算）：

```bash
export POSTER_DESIGN_BRAND_REGISTRY_FILE="$PWD/docs/examples/brand-registry.synthetic.json"
export POSTER_TEMPLATE_PREVIEW_FONT_FILE=/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc
export POSTER_TEMPLATE_PREVIEW_FONT_SHA256="$(sha256sum "$POSTER_TEMPLATE_PREVIEW_FONT_FILE" | cut -d ' ' -f 1)"
export POSTER_TEMPLATE_PREVIEW_FONT_INDEX=2
export POSTER_TEMPLATE_PREVIEW_FONT_WEIGHT=700
# 重启本地服务
```

- 四个字体配置值必须齐全；最多 64 MiB，拒绝末级符号链接、特殊文件、错误摘要、
  非 Noto Sans CJK SC、非固定 400/700 字重或不匹配 face。启动时快照，重启才更新。
  未配置或错误配置不影响 V1 和默认模板预览。
- `GET /api/design-templates/brand-preview` 只列出无必选 Logo 且兼容固定物理
  字体的注册 kit/pin 和字体指纹；对比度、文本覆盖等最终由合成器检查。
- `POST /api/design-templates/{template_id}/brand-preview.png` 输入严格模板 pin、
  精确 brand pin、字体指纹、文案和受限图片；响应为六种原生尺寸的 PNG 候选，
  携带模板/品牌/字体/PNG/候选摘要及 `X-Design-Release-Ready: false`。
  不查找最新版本、不创建修订、不写入素材、不授予审核或审批、不提供批准后导出。
- 已有 V2 编辑器与预览共存；PNG 候选不等同于已批准 V2 文档的 SVG 栅格，
  不保证未来持久设计和候选像素一致。真正模板绑定持久化由独立后续工作处理。

## 后续集成门槛

1. 将已验证的模板/品牌/字体候选身份扩展到持久化原生文档及批准渲染；不可用客户端 JSON 自选权威。
2. 对用户提供明确品牌选择、预览和确认，扩展已有的受限 V2 Canvas 体验。暂不
   开启 V2 的公开创建能力；Logo 槽、版本迁移与初次应用存量设计尚不支持。
3. 进行独立安全审查、隔离备份恢复/升级回滚演练、真实浏览器及准确版本 CPU 容器
   验收；部署时必须排除未实现 #239 的老可执行文件。
4. 发布仍受 #227 约束。本阶段不执行模型调用、字体/Logo 下载或生产部署。
