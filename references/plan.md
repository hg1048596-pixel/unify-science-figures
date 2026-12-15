# 从输入到可重放的计划

用 Python 3.9 或更高版本。所有例子只示范结构，按任务改名、改选择器和数量。`plan.json` 是工作文件，[示例](plan.json) 里的两图共用一种图标、不同节点数与方向。没有要求的字段可省略。下列命令均在工作目录运行，`S` 为 Skill 根目录。

## 快速定位

```sh
python3 -B "$S/scripts/series.py" scan --input /input --save inventory.json
```

`inventory.json` 以相对路径索引。先查看 `case.json`、样式和映射的 `data`、术语的 `rows`，再看 SVG 的 `labels`、`viewBox`、`nodes`。`parent` 给出局部坐标所在的组，长路径仅显示开头，完整值读源图。出现 `inspect_manually` 时打开文件查原因。工作目录与源目录分开，不原地覆盖输入。

最短计划仅需 `figures`、对应 `id/src/svg` 和实际变化规则。`src` 相对 `--input`，输出名相对 `--stage`。仅当需要 PNG 时写 `png`。`pixels` 支持 `{"width":1600}`、`{"scale":2}` 或明确的宽高，可逐图覆盖。按给定比例导出，避免拉伸。`config` 指定可重放配置的交付路径，`map_out` 指定另存的素材关系表。要求单文件配置时，可省 `map_out`，完整配置已有 `bindings`、`assets` 和 `resolved.usage`。

## 把案例字段映射到视觉规则

- `style_source` 和 `map_source` 是相对路径，分别加载样式 JSON 和素材映射 JSON。嵌套取值写成 `"$style.palette.ink"`、`"$map.stages.0.asset"`，取的是整个值。没有外部样式文件时用 `"style":{...}`。别名、角度单位、百分比、英文字段和中文说明由你根据本案解释。若来源是图片或文本，写入核实后的具体值与依据。
- `roles` 是实际的 SVG 属性字典。`rules` 按全局在先、逐图在后的顺序应用。每条含 `select`、`role` 和/或 `set`，后者覆盖同名属性。`count` 表示此规则在该图精确命中的个数。确实允许不存在时写 `optional:true`。
- 选择器支持 `#id`、`tag.class`、`[data-stage="scan"]`、`g.stage rect`、`@17`（原文件从 0 编号）或并集数组 `["#n1","#n2"]`。空格表示后代。用数组代替逗号。扫描后顺序稳定，但新图要重新定位。命中 `g` 只设置继承，子项有自己的样式时需选子项。处理嵌入样式表后，规则写入属性和行内样式。
- 可设 `fill`、`stroke`、`stroke-width`、`font-family`、`font-size`、`font-weight`、`stroke-linecap`、`stroke-linejoin`、`stroke-dasharray`、`stop-color` 等。`rect` 可设 `rx/ry`，文字可在不改变科学内容的前提下设置 `x/y/dx/dy/text-anchor`。不要把线条填实，或把上下标的相对字号覆盖成正文字号。
- `figures[].counts` 将节点、边、标签等选择器对应到原稿的实测次数。对受保护的对象检查标签类型、ID、位置、父变换、路径和箭头标记，图标内部图元不计为节点。选择稳定组或边，不把待替换的图标槽放进保护项。`orientation` 是你从原图读出的方向说明，脚本不会仅凭该值认定方向正确。可用 `expect_labels` 给出按 SVG 文档顺序期望的全部正文，重复词也保留。`probe_ids` 可额外放入要核查的原始 ID，不带井号。

## 明确每个素材实例

`bindings` 把语义阶段对应到素材键。`assets` 的键和实际素材一一对应。若映射按图或实例不同，用精确的阶段 ID 或复合键，保留原始名称，避免全局同名键冲突。`assets[key].count` 是全系列总次数，单图次数由 `places` 控制。不要为凑数量在画布外、不可见图层或图例里放副本。

```json
{
  "map_source": "inputs/links.json",
  "bindings": {"observation": "$map.by_stage.observation"},
  "assets": {
    "instrument": {"src": "inputs/instrument.svg", "count": 2},
    "aperture": {
      "src": "inputs/reference.svg",
      "extract": {"select": "#opening", "viewBox": [-32,-32,64,64]},
      "rules": [{"select": ".rim", "set": {"stroke": "$style.ink"}}],
      "count": 1
    }
  }
}
```

- 在上例中，假如 `by_stage.observation` 的值是 `instrument`，就用该键。映射给的是文件名时，把文件名作为素材键或逐条显式转换。核对输入文件、语义和图像内容，不能只信文件名。`origin` 默认 `provided`。`derived` 和 `generated` 从 `--art` 读取，前者写 `basis`，后者见 [模型工作单](image-model.md)。
- 没有独立素材但原图已有规范图标时，`extract` 从原稿取一个图形或组，保留绘制属性及实际引用的定义。`viewBox` 是其局部坐标的 `[x,y,宽,高]`。默认去掉所选组最外层变换，因为落点本身持有变换。确需保留时用 `keep_transform:true` 并对应调整取景框。只需统一几何样式时也可直接保留源对象，用角色规则说明哪些对象共享画法。
- 每图 `places` 数组中用 `{"stage":"observation","select":"#slot"}` 替换图标槽。支持从 `rect/image/circle/ellipse` 推得边界。对 `g/path` 指定 `box`，单位是**目标自身局部坐标**。`mode:"append"` 在指定的 `g` 或 `svg` 内新增，用父组局部坐标并指定 `box`。`pad` 向内留空。相同重复槽可用 `count` 指定其精确出现数，每槽定位不同就拆开。默认单次，直接提供 `asset` 时与已有绑定必须一致。
- 指定矢量母版会真实展开为可编辑图元，保留独立视窗，片段 ID 和渐变等引用逐次隔离。输入要求原样时不加 `assets[key].rules`。允许统一着色时在母版上定义一次，跨图共享。局部 PNG/JPEG 仅限允许栅格的案例，内嵌后文字与连线仍须可编辑。`export` 可在合同允许时另存该母版，绝不能额外泄露未经允许的输入。`sha256` 记录源文件，`artwork_sha256` 记录实际提取或着色后的母版。授权更换母版或样式时只更新对应的旧摘要。
- 无独立素材、直接保留原图形时，在样式规则里增加 `stage`，例如 `{"select":"circle.detector","role":"sensor","stage":"detect","count":2}`。此处 `sensor` 是 `roles` 中定义的真实样式。脚本将两次命中的原图形、选择位置、源文件、哈希、视觉属性和阶段写进 `native_instances`，单独统计 `native_counts`。同一目标后续若又被改色或替换会报错。只把承载阶段语义的实际实例记一次，图标内部零件不另计。
- 用 `--probe` 时，放置的图标及上面登记的原图形会自动做可见性检查。可在逐图条目中加入 `"probe_select":["text.label","path.flow"]` 核查关键文字与箭头。无 ID 的源元素只在临时检查副本中编号，正式 SVG 保持原 ID。每个目标需重新渲染一次，大图控制核验范围。

## 限定术语

```json
{"terms":{"file":"inputs/vocabulary.csv","from":"original","to":"preferred","where":{"scope":"label"},"select":"text.label","mode":"exact","counts":{"Sensor":2}}}
```

按实际表头填写列名。`where` 可选，筛选行。`counts` 可选，按来源词检查全组次数。默认 `exact` 精确匹配整条标签并保留首尾空白，`token` 限完整词，`literal` 只用于任务明确要求的子串。按最长词一次替换，不连锁改写。每图可通过 `term_scope` 改 `select` 或 `mode`，或设 `apply_terms:false`。不要改说明文字里的同形词。跨不同格式的片段优先逐段复核，禁止破坏上下标。若 CSV 是受保护术语清单，保留原文并核查，勿擅自创建替换对。

跨多个文字片段时，字符数相同也可能改变上下标的含义。默认拒绝跨片段改写。只有核实每个片段应保留的位置和字形后，才在 `terms.span_targets` 或该图的 `term_scope.span_targets` 里，按原文字、各 `tspan` 及紧随文字的文档顺序逐段指定目标。比如已获准把 `x<下标>i</下标>+` 改为 `y<下标>i</下标>+`，表中是 `xi+` 到 `yi+`，则指定 `{"xi+":["y","i","+"]}`。段数与拼接结果必须匹配。不同格式或不同图分开处理，重查实际渲染。若整条由无属性的纯文本 `tspan` 构成，可经确认设 `join_plain_spans:true`。

## 增补和替换

用交付的配置或 `locked.json` 作为下一版计划，保留 `roles`、`bindings`、素材哈希和样式来源。新增就追加图项，替换就更新原项。重新定位新稿，更新该图 `src`、`places`、`counts`、`expect_labels` 和输出路径，按需调整总次数。只对明确已换的来源移除其旧 `sha256`，不要全局清空。若母版来自将被替换的图，先保存母版或保留旧稿作为只读参考，防止引用悬空。生成资产复用时，`--art` 指向保存母版的目录，`src` 指向其中对应文件。新的计划会重新计算用量和位置。

构建到新目录，以原始图稿和已冻结素材作输入。比较未改图、实际素材、风格规则和颜色。重放时保持相同的输入文件、渲染器和字体。若环境变化造成栅格差异，应检查渲染差异及字号，不能声称字节级相同。
