# 真实主题验证记录

本地验证运行：三篇不同主题的中文文章，完整走通
init → outline 导入 → 大纲门 → draft 导入 → 证据登记 →
事实与权利门 → 导出门 → Markdown 导出。未对外发布。

> 三道人工门为演示代行批准记录（批准备注与各文文末编者注均已标注），
> 正式发布前仍需作者本人审阅确认。

| 主题 | 导出副本 | 运行目录 | 证据 | 阶段/门状态 |
|---|---|---|---|---|
| 一周只留三件事：把计划表做轻，而不是做满 | `week-planner-post.md` | `outputs/week-planner/` | verified（1 supported + 1 waived） | 三阶段 completed、三道门 approved |
| 为什么 AI 内容流水线需要证据模型：让每句话都有出处 | `evidence-model-post.md` | `outputs/evidence-model/` | verified（2 supported + 1 waived） | 三阶段 completed、三道门 approved |
| 断点续跑不是锦上添花：长流程为什么要留检查点 | `checkpoint-resume-post.md` | `outputs/checkpoint-resume/` | verified（2 supported + 1 waived） | 三阶段 completed、三道门 approved |

验证要点：

- 每篇均为真实自写大纲与成稿经 `--import` 导入，导出无
  `[[PLACEHOLDER-SIMULATED]]` 标记，front matter 含
  `evidence_status: verified`。
- 事实性 claim 关联 verified 来源：本地项目文件/试跑记录，
  以及开源参照仓库 https://github.com/darkzOGx/youtube-automation-agent
  （试跑报告已核实）；观点性 claim 以 waived + 审核备注留痕。
- 文章不含私人信息，适合随仓库公开；`outputs/` 运行数据不纳入推送。

此前第一篇真实主题见 `first-real-post.md`。
