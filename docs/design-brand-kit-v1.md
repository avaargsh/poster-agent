# Brand Kit v1：只读策略与编辑候选校验

## 范围与现有边界

Brand Kit 与现有 `POSTER_BRAND_RULES_FILE` 禁用词检查是不同层次：前者约束原生
`DesignDocument` 的结构化样式和保护角色，后者仍是独立的文案验收检查。未变更
V1 文档格式、已有 SQLite、命令事务、HTTP、MCP、批准或导出路径。

本阶段只实现 `app.designs.brand_kit` 中可独立调用的严格策略契约与**无写入**
候选校验，为后续在现有命令事务中绑定 Brand Kit 提供基础。当前 Canvas 不提供
品牌选择或应用入口，现有编辑也不会自动调用此模块；不可声称已实现品牌强制
执行、可批准的品牌版本绑定或生产/法律合规。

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
和保护素材引用不变，不允许增删节点或改变堆叠顺序。初次品牌应用、品牌升级、
历史恢复和真正写入的授权须分别设计；不是通过提交一个自选 pin 绕过约束。

校验失败抛出 `BrandPolicyError`（稳定的 `BRAND_*` code）或模型验证异常。
校验不改写快照、不访问数据库/网络，不代替现有素材存储和渲染器对实际图片
字节的验证，也不保证字体印刷、文字溢出、节点遮挡、对比度或像素色彩质量。

## 后续集成门槛

1. 选定权威文档 schema 及不可变品牌绑定（不混用旧 schema 的批准证据）。
2. 使用现有命令投影和仓储事务；在持久化前加载真实受信任品牌、资产、相邻
   revision，执行同一策略。初次应用必须有独立、明确授权与受限样式操作。
3. UI 和 MCP 共用校验，禁止通过历史操作、修复、背景应用或重放绕过；原子拒绝
   后证明 DB、历史、资产与批准状态不变。
4. 保留历史品牌/模板版本；真实浏览器和批准 SVG/PNG 复核，再做独立安全及质量审查。
5. 发布仍受 #227 约束。本阶段不进行模型调用、字体/Logo 下载或生产部署。
