# 共同开发与交接说明

给下一位接手项目的共同开发者。更新时间：2026-12-29。功能看 [README.md](README.md)。

## 现状

- 主分支代码版本 v0.15.0-beta.1；**仓库公开**，main 还没有自动 CI。
- PR #1「改进桌面蓝图浏览和投稿，新增收藏、可选历史与同类蓝图对比」仍是 open、未合并。head 是 `01366ca`，14 个提交、114 个文件。本轮 Windows CI 通过 397 项全量测试、150% 缩放 123 项界面测试和 17 项原生 Qt 链接测试。待办和复测反馈以 [GitHub Issues](https://github.com/mmxts/dsp-blueprint-library/issues) 为准。
- 数据不进仓库，目前 2333 张蓝图、71 个账号、约 263.5MB。真实 data 不要提交，也不要用 PR 或新代码直接开真实 data。
- **公开仓库，Issue、PR、提交和文档里都不能写服务器 IP、IPv6、实例 ID、SSH 密钥、账号密码、token 或真实用户数据。** 服务器信息由维护者私下提供。

## 怎么跑

```powershell
python -m dspm.cli desktop
python -m unittest discover -s tests -p "test_*.py"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\build_exe.ps1
```

需要 Python 3.11 + PySide6-Essentials。打包前关掉 `DSP蓝图库.exe`，脚本会备份 data。模块分工：`dspm/desktop/` 界面，`dspm/server.py` API，`dspm/store.py` 数据层，`dspbp/` 蓝图解析。

## 协作流程

1. Agent 提交 PR，并给出可手动打开的测试版本。
2. 维护者做 Code Review：看代码、跑测试、打开测试版本。
3. 维护者在本地写意见，助手把关键问题整理成 GitHub Issues。只记关键问题和要求，不写教程。
4. Agent 按 Issues 修改。
5. Agent 再提交 PR 和新测试版本，回到第 2 步。

合并用 **Squash and merge**。主分支版本提交标题只写版本号；正式版之前不写版本更新公告、不建 Release 公告。PR 说明只写改了什么、怎么验证、兼容性/迁移影响。

仓库不跟踪 `.gitignore` 和 `.dockerignore`，不要再提交。clone 后用 `.git/info/exclude` 忽略 `data/`、`backups/`、`dist/`、`dist-build/`、`build/`、`out/`、`*.db*`、`desktop_cookies*.txt`、`__pycache__/`、`*.log`、`.env*`、`.secrets/`。

## 待办：交付标准

每条待办已登记成 GitHub Issue，编号写在行尾。状态和讨论以 Issue 为准。

这是一份硬指标，不是愿望清单。**PR #1 的反馈全部清零前，不收下一轮大功能。** 每项交付必须同时给出：可复现的验证步骤、自动测试；UI 改动带当前版本截图；涉及数据或迁移的，带备份与回滚验证。拿不出验证证据，就不算完成。

标了 **【需游戏本体】** 的项等维护者提供本体或环境后立刻补，不许用假实现和假数据糊过去；其余项没有这个借口。

- [ ] 收藏、可选浏览历史默认开启；每个账号保留最近 100 张。默认值、关闭开关、去重、上限和旧数据迁移都要有测试。 — [#2](https://github.com/mmxts/dsp-blueprint-library/issues/2)
- [ ] 戴森球当量做成正式数据字段，不能只改标题：全量戴森球蓝图的标题末尾「--数字」必须一个不漏地解析入库，缺失值统一「未知」；分类、筛选、详情、数据兼容全部打通，不能错一条。游戏内用当前戴森球测算当量并一键填写、发布时积分调用、失败与未知值兜底，整个链路要闭环。**【需游戏本体】** 游戏内测算工具部分。 — [#3](https://github.com/mmxts/dsp-blueprint-library/issues/3)
- [ ] 机甲蓝图详情加入 3D 预览：从游戏内提取，不是塞静态截图；要稳定、可用，和详情体验接得上。**【需游戏本体】** — [#4](https://github.com/mmxts/dsp-blueprint-library/issues/4)
- [ ] 整体 UI 提升到商业级桌面产品的质感：字体、间距、层级、配色、状态反馈、动效统一重做，交付完整设计方案和改前改后对比。换皮、换色、加圆角不算完成。 — [#5](https://github.com/mmxts/dsp-blueprint-library/issues/5)
- [ ] 裁决庭整体重做：先把举报、申诉、投票、评论、结果展示的完整流程梳清楚，再重写界面和交互；重点必须一眼可见，评论逻辑必须说得通，不在旧界面上贴补丁。 — [#6](https://github.com/mmxts/dsp-blueprint-library/issues/6)
- [ ] 首页左下角「星冕赞助者」标记显示不全：标记放到名字下方；昵称最多 8 个汉字。所有改名入口统一校验，边界要有测试。 — [#7](https://github.com/mmxts/dsp-blueprint-library/issues/7)
- [ ] 「设置 → 我的个人主页」、个人主页里的「B站主页」等所有链接入口必须能打开；在 Windows 上逐个真点，留下验证记录。有一条失效就整项不通过。 — [#8](https://github.com/mmxts/dsp-blueprint-library/issues/8)
- [ ] 关注和粉丝列表直接展示在「我的主页」：点关注/粉丝那块直接进对应列表，不再用顶部标签页绕；个人主页整体 UI 一并达到新的设计标准。 — [#9](https://github.com/mmxts/dsp-blueprint-library/issues/9)
- [ ] 服务器能力做成可上线的闭环接口，不能只停在本地 API：账号、会话、蓝图、上传存储、权限与安全边界都要设计到位；桌面端要能真正连到远程服务。旧 `dspm/web` 现在的残缺前端不能当交付。 — [#10](https://github.com/mmxts/dsp-blueprint-library/issues/10)
- [ ] 积分装扮做出真正可收集、可展示的头像框、蓝图框等，要有实际美术资产和清楚的规则；纯 CSS 画框和 emoji 占位不算完成。是否需要专职美术由维护者定。 — [#11](https://github.com/mmxts/dsp-blueprint-library/issues/11)
- [ ] 设置统一：个人主页里的设置全部迁到首页设置，全局只保留一个入口；同一设置不能出现两套值或两种说法。 — [#12](https://github.com/mmxts/dsp-blueprint-library/issues/12)
- [ ] 标签管理入口已隐藏：deepseek暂时无法理解需求，未来有更好的模型再做。 — [#13](https://github.com/mmxts/dsp-blueprint-library/issues/13)
- [ ] 戴森球、机甲蓝图的标签体系暂缓，等体系定完一次做完整，不许零散硬凑。 — [#14](https://github.com/mmxts/dsp-blueprint-library/issues/14)
- [ ] 结构图接详情页：加入一个新功能，自动根据蓝图文件生成大致的结构图，作为详情中的预览方式之一，需要根据游戏源码制作。**【需游戏本体】** 不能让用户看样图；细节要经得起真实蓝图，性能不能拖垮详情。 — [#15](https://github.com/mmxts/dsp-blueprint-library/issues/15)
- [ ] 经验等级积分等数学型系统需要进行专业型数值策划。给出完整数值模型、成长曲线、边界与反例，不许拍脑袋填数。 — [#16](https://github.com/mmxts/dsp-blueprint-library/issues/16)
- [ ] 自动化 CI 补上：每个 PR 自动跑测试和编译，失败就挡在门外，不允许靠人工“记得跑”。 — [#17](https://github.com/mmxts/dsp-blueprint-library/issues/17)
- [ ] 私人定制：发布佣金请求 → 作者投标 → 选人 → 交付 → 验收 → 平台提 10% → 争议处理，整个闭环一次做完；缺任何一环都不算上线。 — [#18](https://github.com/mmxts/dsp-blueprint-library/issues/18)
- [ ] 蓝图数据清理：目标把所有缺口清零。475 张工厂蓝图最终产物未分类、1291 张每分钟产量为 0、1294 张描述为空、预览图 0 张、2034 张带旧标签、107 组标题重复；另有 2 条产物写成「硅石」、7 条有速度没产物名。先出干跑报告，再备份、批量修、回滚验证和回归测试，一步都不能省。 — [#19](https://github.com/mmxts/dsp-blueprint-library/issues/19)
