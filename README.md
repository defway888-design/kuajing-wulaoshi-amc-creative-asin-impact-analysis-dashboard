# 跨境吴老师 AMC 多变体广告投放分析看板 Skill

上传 AMC 的 **Creative ASIN impact analysis** CSV，验证通过后生成单文件离线 BI 看板。先用桑基图查看变体的购买去向，再按同购率和承接贡献度各占 50% 的得分比较投放优先级。

## 适用场景

- 比较多个投放 ASIN 的自购表现与承接其它投放成交的数量，辅助选择投放顺序。
- 按本次上传的单份 Creative ASIN impact analysis 报表生成看板。

## 运行前准备

- 本次 Creative ASIN impact analysis CSV，至少包含 `asin_in_creative`、`asin_purchased`、`occurrences`；其它列忽略。
- Python 3.10+，仅使用标准库，无需第三方 Python 包、MCP、其它 Skill 或联网图表库。
- 现代浏览器或支持 HTML/SVG 的文件预览器，用于打开最终 HTML。数据和图表随文件保存，脚本可用时启用搜索、排序和点击详情。模板、品牌图片和程序均已随包提供。

## 首次安装

这是公开仓库，无需提交 GitHub 用户名或接受私有仓库邀请，也无需在聊天中提供密码、Token。复制下面整段指令发送给你使用的 AI Agent：

```text
请从 https://github.com/defway888-design/kuajing-wulaoshi-amc-creative-asin-impact-analysis-dashboard 安装跨境吴老师 AMC 多变体广告投放分析看板 Skill，并告诉我如何启动。
```

安装后若当前会话尚未识别新 Skill，按客户端提示刷新或重新打开会话。其它支持文件型 Skill 的 Agent 应完整导入本仓库文件，并按 SKILL.md 执行；仅复制 SKILL.md 不足以生成看板。agents/openai.yaml 是支持该格式的平台使用的界面元数据，不是运行计算的外部依赖。

## 启动方式

```text
使用跨境吴老师 AMC 多变体广告投放分析看板 Skill 生成看板。请先让我上传 Creative ASIN impact analysis CSV，验证通过后再计算并生成固定格式看板。
```

未附文件时会提示上传；已经提供本次 CSV 时直接验证，不重复索取。多个候选报表且未指明哪份时，会先请你选择。

## 执行结果与失败边界

- 生成单文件 HTML 和 validation.json 验证记录；完整评分表在看板中展开查看。
- 流程固定为：接收报表 → 格式和可计算性验证 → 计算 → 固定模板生成 → 输出校验。
- 缺列、CSV 结构损坏、负数/小数计数、零分母、计数超出浏览器安全整数范围等情况停止，说明原因后等待修正文件。
- 任一 ASIN 为空或 occurrences 非数值/非有限的行按业务规则整行排除，记录明细；排除后仍无法计算时停止。不会填零、猜列名或截断小数。
- 输入改变后需重新验证；模板或资源缺失、哈希不匹配时停止，不能另写近似看板。
- 看板先显示三项指标和第一名，再依次展示变体去向桑基图、“自购效率 × 承接数量”散点图和单项领先商品。完整评分明细可展开、搜索和排序。
- 在桑基图中选择投放 ASIN 查看购买去向，选择购买 ASIN 反查投放来源。流带宽度表示成交次数，颜色区分自购、其他投放 ASIN 承接和仅在购买列出现的 ASIN。展开“流向明细”可查看每条路径的次数和双向占比。筛选仅影响桑基图及其明细。
- 每侧有成交的投放 ASIN 不超过 6 个时全部单列，达到 7 个及以上时保留 5 个，其余合并为“其余投放”。总览按该侧成交次数选取，单 ASIN 视图优先保留自购。仅购买 ASIN 单独统计。
- 承接贡献度精确合计为 100.00%；逐行两位小数的展示合计可能存在舍入差异。

## 使用边界

- 真实客户 CSV 和生成看板只在自己的运行环境处理，不要提交到这个公开仓库。
- 该评分只使用 occurrences 描述相对表现，不代表去重人数、广告增量、ROAS 或预算收益预测。
- 相同输入与版本使用同一套模板；不同操作系统字体、浏览器和缩放可能有细微像素差异。当前发布验证范围见 [审核记录](references/release-audit.md)，不能将目录迁移测试等同于所有系统均已实测。
- .gitattributes 保留原始文件字节。不要手动转换包内文件换行符或只更新哈希绕过完整性检查。

## 仓库文件

- [SKILL.md](SKILL.md)：上传、验证、计算和生成的执行入口。
- [agents/openai.yaml](agents/openai.yaml)：界面显示名称与启动语。
- [scripts/creative_asin_dashboard.py](scripts/creative_asin_dashboard.py)：标准库验证和生成程序。
- [assets/dashboard_template.html](assets/dashboard_template.html)：固定 HTML/CSS/JS 模板。
- [assets/dashboard_interactions.js](assets/dashboard_interactions.js)：内嵌到 HTML 的兼容交互脚本。
- [assets/header_logo.jpg](assets/header_logo.jpg)：随包品牌图片。
- [references/data-contract.md](references/data-contract.md)：数据筛选和评分公式。
- [references/sankey-contract.md](references/sankey-contract.md) 规定分组条件、排序、展开和校验规则。
- [references/layout-contract.md](references/layout-contract.md)：版式、交互与运行环境约定。
- [manifest.json](manifest.json)：版本及 SHA-256 文件清单。
- [tests/test_workflow.py](tests/test_workflow.py)：合成数据测试，不含客户报表。

开发自检：在仓库目录运行 `python -I -S tests/test_workflow.py`。普通使用者直接发出上面的启动语即可。

## 版本更新记录

### v1.2.0｜2026-12-25

- 统一概览、第一名、桑基图、散点图、单项领先商品和明细表的样式。所有图标和配色均内嵌。
- 优化窄屏布局、分组标签、散点图文字位置和明细表横向滚动。
- 数据契约 v1.1.0、桑基图契约 v1.0.0、评分和模块顺序沿用上一版。

### v1.1.0｜2026-12-25

- 新增变体去向桑基图及固定分组契约。总览与双向筛选共用一套生成规则。
- 散点图提示精简为三项得分。图下新增单项领先商品，评分明细保留在底部。
- 评分仍按同购率和承接贡献度各占 50% 计算。

### v1.0.4｜2026-12-09

- 数据、排名、散点图及完整明细在生成时写入 HTML，增强微信电脑端文件预览兼容性。
- 交互脚本改用基础语法和 DOM 接口；增加脚本禁用和接口缺失的回归检查。

### v1.0.3｜2026-12-08

- 调整 README，集中说明本 Skill 的用途、输入要求和运行方式。

### v1.0.2｜2026-12-08

- 首次公开发布；在本地 v1.0.1 包基础上完成逻辑、场景残留与独立运行检查。
- 统一精确百分比显示与排序，修复极大计数坐标和特殊文本占位符冲突，补齐异常 CSV、验证记录和资源缺失的测试。
- 清除旧场景的固定数量编号和坐标范围说明；加入跨系统 Git 字节保留规则和安装说明。
- 影响范围：验证、数值显示、边界处理及分发；SR、承接量、贡献度、50%/50% 公式和已确认卡片结构保持不变。
