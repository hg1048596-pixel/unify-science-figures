---
name: unify-science-figures
description: 统一同一研究的系列示意图、流程图及其增补稿和替换稿。依据原稿、素材、术语与参考样式调用获准的图像生成或编辑工具，保护科学含义和每页布局，交付可编辑图稿、预览、可移植配置、对象映射及结果索引。
---

# 统一系列科研图

先读本案的 `/input/case.json`、`task.md` 全文和工具说明。完成实际图稿。用本案给出的 ID、路径、格式、尺寸、类型和必填字段。输入和 Skill 只读，中间文件留工作目录。以下命令按真实挂载点调整。Python 3.9+、Pillow 及 resvg_py、CairoSVG 或 rsvg-convert 中的一种。

## 一　先记录不可改变的内容

```sh
S=/skills/weekly-skill
I=/input
W=/app/work
O=/app/output
PY=python3
test -f "$S/scripts/folio.py" || S=/app/submission
"$PY" -B "$S/scripts/folio.py" inspect --input "$I" --work "$W"
```

- 对照原图、`W/inventory.json`、`W/requirements.json` 和 `W/style_review.json`。逐页记下画布、方向、节点、每种对象出现的位置和数量、连线与箭头。没有端点属性时看真正的箭头。单列读数、精度、单位、正负号、上下标、图例及同名干扰项。术语只改授权图号与角色。标题、长词组、图例和其他页要逐个对照。
- 先确定**来源**。给定素材原件优先。已批准的图标从指定图提取。新增稿或替换稿中的占位符不能当母版。用 `master_panels` 指明各对象来源，或 `master_panel` 指定全套参考。用 `locked_panels` 标记明确要求外观不变的整页。图号顺序与引用顺序分别核对。
- 查字号、边框和连线的实际角色。科学色、状态、虚实、形状优先保留。逐个核对图例对应的节点。自动解释仅覆盖部分自然语言，检查遗漏字段和保护范围。必要时按[输入适配](references/adapter.md)把依据写入工作区 JSON。遇到未识别结构，先补选择器、边界或字段对应关系再画。不要编辑原件消除报错。

## 二　完成真实图像工具环节

按[模型工作单](references/image-model.md)发现本环境获准的生图或编辑工具，实际调用并查看返回物。任务禁止生成时遵守限制。给定原件全部锁定时，只用获准的试稿比较视觉细节。缺少且明确允许新增的对象，每种生成、检查并冻结一份无字母版，跨图复用。要求逐图生成时逐张传递同一来源和每页的独立结构约束。核实轮廓、比例、方向与数量，文字、数据和拓扑回到原稿逐项确定。

留存真实返回物与工具记录。仅作参考使用 `references`，采用新素材使用 `generated`。不得把 PNG 渲染、旧图重放或丢弃的试稿说成新生成并采用。缺工具则如实说明缺口，尽力完成允许的部分，硬性条件未满足不宣称成功。

## 三　生成并独立复核

```sh
"$PY" -B "$S/scripts/folio.py" run --input "$I" --work "$W" --output "$O"
```

有适配时在命令后加 `--adapt "$W/adapt.json"`，有工具记录另加 `--art "$W/art"`。全套源稿齐全就一次构建整套。不能直接解析的合同仍应交付。把 run 换成 draft 得到工作稿，明确适配后用 finalize 重新定位、计算摘要并写索引。两次使用同一工作目录。遇到复杂图层、特殊格式或自定义规则，按[精细处理](references/plan.md)和[交付说明](references/delivery.md)作独立转换。最终目录只留允许的文件。

1. 取回 `W/verification.json` 的 `source_checks`、`figures`、`contract`，和交付的 `result.json` 逐个对照第一步记录。检查实际母版、图标与框的配对及节点、连线数量。图标和外框是一个节点。若零个实例被识别而原稿中有图标，必须补定位。查看有无规则和文字未处理。
2. 按[终稿复核](references/prepress.md)打开每张最终 PNG，成组比较。放大看图例、上下标、读数、箭头、窄槽、文字末端、遮挡以及 `visual.print.review`。自动复核不会读懂所有自然语言和视觉含义。修正后在新目录重建，PNG 必须来自最终 SVG。将 run 换成 verify 可按相同原件、适配和凭据重新检查。
3. 配置须保存实际素材、尺寸、状态、术语及位置。只有一张新稿和配置时用 `folio.py extend --profile "$CONFIG" --source "$NEW" --id "$ID" --output "$W/page"`。已有整套交付时见[连续更新](references/adapter.md#连续更新)，用 `revise.py` 保留其他页，替换沿用旧 ID，增补用新 ID。每步使用上一步更新的配置。没有独立新稿就只说明检查范围，不把改名重放当成新稿实测。
