# 从原稿定位对象

在工作区写一份最小的 JSON，用 `--adapt 文件名` 交给 `folio.py`。适配器应当只解释输入，不应填入渲染结果、校验状态或最终答案。操作前核对任务文字、样式字段和每张图的实际内容。不同案例无需采用同一套键名。

## 先定位，再改一处

```json
{
  "sources": [{"id":"overview","src":"figs/overview.svg"}],
  "selectors": {"frame":"rect.station","label":"text.caption-name","route":"path.wire","icon":"g.symbol-set"},
  "style_keys": {"label.font-family":"typeface.name","frame.stroke":"palette.border"},
  "instances": {"overview":{"#object7":{"label_id":"caption7","box":[-18,-18,36,36]}}},
  "labels": {"Signal receiver":"receive"},
  "preview": {"width":1200}
}
```

只使用实际需要的选项。`sources` 在案例未枚举图稿时提供有依据的范围，不含背景参考和素材文件。`selectors` 采用 ID、类、标签、属性过滤、后代选择器或清单中 `@序号`。选中文字节点，不要把图标内的细节当成流程节点。如果可见名称与素材表的完整键名在统一大小写、空格和连接符后完全吻合，却与声明的阶段矛盾，先回到原始要求查明原因。切勿按相似拼写自动改绑。未分组图优先通过 `data-node`、`aria-labelledby`、`data-label-id` 或逐实例 `label_id` 关联。角色可为 `label`、`note`、`heading`、`kicker`、`node`、`frame`、`paper`、`route`、`slot`、`icon`。空占位符需有明确的素材来源。`icon` 表示可提取的既有图形。原生节点可保留轮廓并以同一角色样式绘制。

- `style_keys` 的右侧是样式文件的**字段路径**。同类对象使用相同规则。`size_space` 默认 `viewport`，在各级等比坐标变换后实现相同显示大小。明确指定 SVG 局部用户单位时用 `local`。`preview` 可用 `width`、`height` 或 `scale`。采样不改变实际排版。带有状态、数值或类别编码的原色要单独保护。文字、画法与参考样式冲突时先定位科学含义。
- 已给定的素材表可包含 `stage_to_asset`、`mapping`、`bindings` 或阶段条目及文件路径。逐实例核对标签或 `data-stage` 等声明。若所有待替换图标组共用同一局部范围，可给出 `glyph_box`，四个数字依次表示左、上、宽、高。`instances` 也可逐图逐选择器指定 `stage`、`box`。读取 `transform` 内侧的局部坐标，源图层的变换会保留。`master_px` 在每个槽内居中放置同样显示大小的母版，不能超过最小槽位。`approved_master` 只在确认槽中已有可复用的真实图形时才使用。
- 术语替换默认整条精确匹配。`term_mode` 可依据原文件使用 `token` 或 `literal`，考虑大小写与单位。区分图例、普通注释和节点限定的词条。跨上下标时用 `span_targets` 指明授权后各文字段，保持原有基线。没有明确授权时保留文字。
- 输出仅由 `output_contract` 和任务书决定。`paths` 里可填 `config`、`mapping` 和各图 ID 下的 `svg`、`png` 相对路径。未知输出键可用 `fields` 将合同的字段路径指向 `id`、`svg`、`png`、`config` 或 `mapping`，如 `{"fields":{"items[].vector_file":"svg","theme":"config"}}`。若合同要求特定结构或额外格式，按交付说明写转换器并独立检查，不能省略必交项。

## 实际生成的新素材

将工具真实返回的文件与调用记录保存在工作目录的 art 子目录。记录为 JSON，填写 `status`（仅调用成功为 `generated`）、实际 `event_id`、`tool`、原始 `prompt`、相对路径 `file`、文件 `sha256`。在适配器的 `generated` 中按输入阶段名指向相对的记录文件名，运行时加 `--art "$W/art"`。将事件、摘要和最终嵌入内容与环境的真实工具日志对照。记录文件只便于追溯，不能单独证明远程调用。禁止伪造事件。仅使用参考试稿且未采用新素材时，另在工作记录中说明依据与取舍。

## 读懂交付的映射

`uses` 逐一列出实际嵌入的母版。`native_instances` 记录原生节点框、关联标签及科学色彩。同一节点的框与图标不能算成两次阶段。`target` 和 `label_ref` 用于经样式和节点引用展开的原稿。引用整个节点组的本地 use 会显式展开，每个副本的内部 ID、标签和连接均单独定位。保留其平移和外层变换。对于依赖 symbol 或嵌套 SVG 视口的整组节点，先在工作区等效展开，和原图逐页叠合检查大小与位置后再处理。打开最终 SVG 时用 `output_target` 和 `output_label_ref`。`#id` 是元素 ID，`@N` 是把根元素算作 0 的文档顺序号。图标内部的装饰图元不计入原生节点。`protected_paint.rules` 记录必须优先于普通样式的颜色和状态。新状态没有依据时先复核。

## 复用检查

`extend` 只读取已交付的配置和新图，不需要旧工程。仅需新图定位信息时加 `--adapt`，只支持 `instances`、`selectors`、`labels`、`icon_boxes`。旧配置发生变更、已知对象形状或使用尺寸矛盾时停止并回到来源记录修复。需要引入新母版、改术语或改变已锁定的规则时，以明确的新要求重建整个系列，交叉检查未变更页。

新的配置通过 `panel_history` 保存每个 ID 的原稿和交付稿摘要，包括原始字节、布局文字特征、标注与连线特征。`verify` 从实际输入和交付 SVG 重新计算。仅持配置时无法排除有人重写过全部记录，请另行保存经核实的交付配置摘要。工作索引的 `source_comparison` 记录比对结果、命中页和位置、输入及输出摘要。比对覆盖所有旧页，和待处理图使用什么 ID 无关。

- `replay` 表示命中过相同字节。只算原有文件重放。
- `possible_replay` 表示布局和文字特征相同，`possible_revision` 表示标注与连线等特征相同。这两项都要看原稿确认实际改动。特征提取不能还原全部 CSS、视觉语义或作者身份。
- `no_history` 表示旧配置缺少对照信息。原配置仍可用于处理单图。
- `different_unconfirmed` 仅表示各组特征均有变化。仍须另查原稿交付记录与具体改动。不能自动认定为外部新稿。
- 如需筛除命中已有特征摘要的稿件，可加 `--require-distinct`。只有最后一种情况才继续生成，不能用它拒绝合法的微调或替换。元素按多重集合比对，不依赖无关图层的书写顺序。标注依据包括明确的文字角色、节点内标签和读数。节点外未标明角色的自由文字可能是带编号的标题。此类文字的变化只用于布局比对，单独改写时仍须复核。如果无角色文字确实承载读数，也应按原始要求逐个核查。复杂引用、路径重写和等效变换可能漏过比对。正常交付时省略该开关。比对不核验作者声明或文件元数据中的来源说法。无论哪种结果，脚本都不认证作者来源。
