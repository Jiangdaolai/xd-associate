# 学习状态格式与脚本接口

## 存储位置

在当前工作区使用：

`.xiaodao-learning/profiles/<learner-id>/`

学习者标识只允许小写字母、数字、下划线和连字符，长度不超过64。中文姓名保存在档案的显示名称中。

目录包含：

- `profile.json`：目标、基础、约束和路线。
- `plan.json`：章节、节点、依赖和考核。
- `state.json`：节点状态、成绩、复习队列、误区和下一行动。
- `progress.md`：人可读进度报告。
- `logs/`：完整学习与考核日志。

## 初始化数据

初始化输入是一个结构化数据文件，顶层包含 `profile` 和 `plan`。

档案至少包含：

- `learner_id`：与命令中的学习者标识一致。
- `display_name`：学习者显示名称。
- `goal`：最终目标。
- `final_artifact`：毕业时提交的真实作品。
- `acceptance_evidence`：至少一条验收证据。
- `baseline`：通识、内容、编程、数学等实际诊断结果。
- `constraints`：每天分钟数、每周天数、学习日、开始日期、截止日期、工具和限制。学习日使用1至7表示周一至周日；未指定时按每周天数从周一开始生成。
- `tracks`：主路线和可选副路线。

计划至少包含标题和非空章节。每章包含：

- 唯一章节标识、标题、路线、顺序、前置章节和目标成果。
- 真实作品考核，含证据、验收条件和要求的迁移等级。
- 至少一个每日节点。

每个每日节点包含：

- 唯一节点标识、标题、预计分钟数、权重和前置节点。
- 认知目标层级和“建构”或“互动”参与层级。
- 最多两个新概念；每个概念包含专业说法、大白话、例子、误区和检查题。
- 可观察任务、所需证据、目标迁移等级和可选日期。

初始化或替换计划时，状态脚本会按照开始日期和学习日为缺少日期的节点自动排期。

## 命令

以下命令均从技能目录调用脚本，并把工作区和学习者标识作为显式参数。先把 `<python>` 替换为可用的 Python 3.10 及以上版本解释器：优先使用客户端已经提供的运行时，否则依次检查 `python3`、`python` 和 Windows 的 `py -3`。不得写死用户目录或盘符。

### 查看输入模板

`<python> scripts/state_manager.py --workspace <工作区> --learner-id <标识> template --kind init`

模板类型还包括 `session`、`review` 和 `assessment`。

### 初始化

`<python> scripts/state_manager.py --workspace <工作区> --learner-id <标识> init --input <初始化数据文件>`

### 查看状态

`<python> scripts/state_manager.py --workspace <工作区> --learner-id <标识> status`

### 记录每日学习

`<python> scripts/state_manager.py --workspace <工作区> --learner-id <标识> record-session --input <学习记录文件>`

### 记录复习

`<python> scripts/state_manager.py --workspace <工作区> --learner-id <标识> record-review --input <复习记录文件>`

复习低于70分时，在输入中提供1至3项 `remediation_tasks`，节点会重新进入补救状态；复习成绩会更新当前掌握度。

### 记录章节考核

`<python> scripts/state_manager.py --workspace <工作区> --learner-id <标识> record-assessment --input <考核记录文件>`

### 替换自适应计划

`<python> scripts/state_manager.py --workspace <工作区> --learner-id <标识> replace-plan --input <新计划文件>`

标识相同的历史节点会保留；被删除节点进入归档。

### 顺延计划

`<python> scripts/state_manager.py --workspace <工作区> --learner-id <标识> reschedule --from-date <日期> --days <天数>`

### 恢复上一版本

先取得用户明确确认，再运行：

`<python> scripts/state_manager.py --workspace <工作区> --learner-id <标识> restore --file state`

可恢复文件包括 `profile`、`plan` 和 `state`。

## 写入规则

- 所有结构化状态都带结构版本号。
- 更新前复制上一版本为同名备份文件。
- 使用同目录临时文件和原子替换，避免中断产生半个文件。
- 使用短时锁阻止同一学习者的并发写入。
- 每次更新递增修订号；发现旧修订时拒绝覆盖并要求重新读取。
- 不在技能安装目录保存学习者状态。
- 不把临时输入文件当作长期档案；成功写入后可以删除。
- 不把 `.xiaodao-learning`、学习者日志、备份或临时输入放入技能发布包。
