---
name: "MathBank 字样手册"
description: "本地数学题库的界面视觉参考"
colors:
  action-fill: "#ac3b30"
  review-ink: "#ac3b30"
  workspace-canvas: "#eeece7"
  workspace-surface: "#fbfaf7"
  workspace-border: "#c4c0b7"
  control-edge: "#9b978e"
  text-primary: "#20201e"
  text-secondary: "#55534d"
  action-on-fill: "white"
  dark-canvas: "#22221f"
  dark-surface: "#2b2b27"
  dark-text: "#f4f2eb"
  dark-review: "#ffa38f"
typography:
  display:
    fontSize: "clamp(1.65rem, 3.1vw, 2.85rem)"
    fontWeight: 700
    lineHeight: 1.25
    letterSpacing: "-0.035em"
  stat-value:
    fontFamily: "Inter, 'Segoe UI', sans-serif"
    fontSize: "clamp(2.7rem, 4.7vw, 4.25rem)"
    fontWeight: 650
    lineHeight: 1.08
    letterSpacing: "-0.04em"
  section-title:
    fontSize: "clamp(1.12rem, 1.72vw, 1.6rem)"
    fontWeight: 700
    lineHeight: 1.3
    letterSpacing: "-0.025em"
  body:
    fontSize: "16px"
    lineHeight: 1.7
  caption:
    fontSize: "0.75rem"
    lineHeight: 1.5
rounded:
  control: "6px"
  workspace-card: "10px"
  workspace: "12px"
spacing:
  section-gap: "1.8rem"
  paper-row: "1.25rem"
components:
  primary-button:
    backgroundColor: "{colors.action-fill}"
    textColor: "{colors.action-on-fill}"
    rounded: "{rounded.control}"
  resume-button:
    backgroundColor: "{colors.workspace-surface}"
    textColor: "{colors.action-fill}"
    rounded: "{rounded.control}"
    padding: "0.45rem 0.85rem"
  search-input:
    backgroundColor: "{colors.workspace-surface}"
    textColor: "{colors.text-primary}"
    rounded: "{rounded.control}"
  current-nav:
    backgroundColor: "{colors.text-primary}"
    textColor: "{colors.workspace-surface}"
    rounded: "{rounded.control}"
  category-chip:
    backgroundColor: "{colors.text-primary}"
    textColor: "{colors.workspace-surface}"
    rounded: "{rounded.workspace-card}"
    padding: "8px 14px"
  question-card:
    backgroundColor: "{colors.workspace-surface}"
    rounded: "{rounded.workspace}"
    padding: "12px"
  stat-value:
    textColor: "{colors.text-primary}"
    typography: "{typography.stat-value}"
---

# Design System: MathBank

## Overview

**Creative North Star: "字样手册"**

教师检索题目、校对公式和编排试卷时，视线先落到题干、卷名或统计数字，再读来源、日期和操作。字样手册用字号、字重和分隔线组织这些信息。

**Key Characteristics:**

- 暖灰画布上，标题、题目和统计数字用炭黑字。
- 同组数值使用等宽数字，同行操作沿右侧对齐。
- 行与行之间用细线分隔，当前工作区用整行反白表示。

## Colors

浅色界面采用暖灰画布、象牙白面板和炭黑文字。深色界面使用炭灰画布与暖白字。数据状态与操作分别配色，「易错题」读数固定为朱红，深色下切换为浅珊瑚色。

朱砂红是首次打开的操作色。曜石黑、罗兰紫、深海蓝、翡翠绿、琥珀橙同样可选。操作色用于主按钮、文字链接、输入光标和键盘焦点。深色模式为每种操作色提供浅色版本，实心按钮随之改用深色文字。

## Typography

数字使用本地 Inter；中文由系统字体补齐。桌面首页标题和分区标题用 700 字重，统计数值与卷名用 650。题库详情正文为 16px、1.7 倍行高，日期和次要说明为 12px。手机首页标题缩至 22px，数学公式保留 KaTeX 字体。

**The 等宽读数 Rule.** 同组统计采用等宽数字，题数变化时各位数字占用的宽度一致。

## Layout

48px 顶栏和桌面侧栏围出工作区。首页内容最大宽度为 1200px。四项统计横向排列，上方用 3px 实线，下方用 1px 实线。试卷与动态列表以深色细线起头，后续记录之间使用浅色细线。

宽度降至 1100px 时收紧页边距和数字字号。768px 及以下，四项统计换成两行两列，内容转成单列，导航移至屏幕底部。桌面题库保留可调的列表与详情双栏。

## Elevation & Depth

侧栏、工具栏和题目列表使用实色表面。浮动菜单和弹窗采用柔和投影。模态遮罩降低背景亮度，编辑内容仍有清楚的轮廓。

## Shapes

常用按钮和表单控件使用 6px 圆角。分类筛选按钮使用 10px，题库题卡和弹窗使用 12px。首页统计区采用直角分栏，列表行由横线界定。

## Components

- **主操作与次操作**　新建题目等主操作使用实色按钮。「继续编辑」以细边框和主题色文字呈现，控件最小高度为 44px。
- **导航与筛选**　当前工作区整行反白；分类筛选也用反白标明当前项。桌面工具和工作区导航分组，窄屏导航同时保留图标与文字。
- **输入框与题卡**　输入框边线深于表面分隔线。键盘聚焦时显示 2px 外描边。选中题卡时，内外两层主题色细线共同标明选中范围。
- **组卷预览**　工具和纸张外的画布随主题变化。A4 纸上的题文沿用印刷配色。

## Do's and Don'ts

- 长题干和公式保留阅读空间，来源、日期和数量排在下一层。
- 统计列缩窄时保留标签、数字和说明的阅读顺序。
- 避免用四色卡片区分首页的四项统计。
- 避免让界面暗色主题渗入白纸预览。
