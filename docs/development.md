# 开发与兼容性维护

本地构建使用项目 Gradle Wrapper、JDK 21 和 Android SDK。提交审查前运行 Kotlin 检查及 Python 流水线测试。

```sh
./gradlew --no-daemon :compat-core:test :compat-rules:test :compat-checker:test :app:testDebugUnitTest :app:testReleaseUnitTest :app:assembleDebug :app:verifyModuleMetadata
python3 -m unittest discover -s scripts -p 'test_*.py'
actionlint .github/workflows/*.yml
```

完整的 `:compat-rules:test` 依赖项目锁定的 Linux DexKit 原生库。macOS 可以运行其余 Gradle 任务，原生规则用例需在已准备依赖的 Linux 环境单独执行并记录。Python 测试也有平台相关用例，报告结果时应区分通过和跳过。

## 三应用历史基线验收

当前归档以[微信](../compatibility/wechat/acceptance-v2.json)、[QQ](../compatibility/qq/acceptance-v2.json)和[企业微信](../compatibility/wecom/acceptance-v2.json)各自的验收表为准。以下记录仅对应所列历史构建。

微信 8.0.69 / 3040、QQ 9.3.1 / 14378、企业微信 5.0.8 / 70675 已使用同一份 GitHub 构建 APK 完成独立 ARM64 ReDroid 验收。完整行为、候选 APK 身份、tooling 与限制见[已验证版本与范围](support.md)和[三应用运行验证记录](validation/runtime-feature-matching-final.md)。

三次运行都引用构建 [39554279828](https://github.com/NKU100/ImPad/actions/runs/39554279828) 的 `impad-module-apk`，模块 APK SHA-256 为 `d8cdaf1aba2d19503c9a9a2679195456657faae1b5fae8e9d52e2c5ba1b88691`。构建提交为 `8690ed5162ba71c1d756f9e57793c774f2501de7`，127 项模块源码树 SHA-256 为 `654e389fd9b35a1362d6d9c79d2f07f8cd249f141fdfff59c74cff1b70f25aae`。三项运行分别是 [QQ 39555436990](https://github.com/NKU100/ImPad/actions/runs/39555436990)、[微信 39556863774](https://github.com/NKU100/ImPad/actions/runs/39556863774) 和[企业微信 39557803980](https://github.com/NKU100/ImPad/actions/runs/39557803980)。这些均是无账号验证；用户不会提供账号、扫码或提交登录。

## QQ collector 所有权合同

QQ 的验收复用历史自然请求采集合同：SYN 阶段用 PID、UID、精确进程名、process starttime 和 socket inode 确认 owner，并按 tuple generation 缓存。相同 tuple 和 ISN 的 SYN 只有在缓存 socket 与当前 inode/UID 可确认一致时才作为同 socket 重传；身份变化或缺失时重新解析，未知 owner 必须 fail-closed。MSF 请求仍须经过进程身份校验，非目标 flow 按已确认的 generation 过滤。

迁移验收不要求新增每包唯一 FD 扫描、FD handoff 跟踪或依赖 FIN 的关闭监听；不得把这些增量门槛重新加入，也不得据此放宽未知 owner、UID、进程名、starttime、包序列、流重组、capture 完整性、scope 或 AppID 检查。沿用该合同意味着 SYN 后的任意 FD handoff 未经过本合同验证；这是明确保留的局限，不能声称风险已消除。具体设计记录见[批准的统一设计](superpowers/specs/2026-10-21-wechat-rules-unification-design.md)。

## 构建与运行结果边界

QQ owner-contract restoration 的普通 Python 套件为386项、385通过、1项跳过。157项 JVM 测试因该轮未改 JVM 源码而复用之前结果，并非在该轮重新执行。随后 GitHub 构建 run 39554279828 独立执行完整 Python 测试（386项通过），Gradle 测试、模块元数据校验、三应用固定静态回归和 APK 构建均通过。每个检查的身份和结果见[三应用运行验证记录](validation/runtime-feature-matching-final.md)。

Oracle ARM64 ReDroid 的四轮运行均未通过；即使复测另一历史运行曾成功的精确 binary/APK 也未通过。Oracle framework 文件与权限一致性未经确认，因此现有证据只说明环境或部署差异仍待定位，不能归因为纯宿主问题。GitHub-hosted ARM64 ReDroid 上上述三次运行均通过；该结果不反向解释 Oracle 失败。

## 应用适配徽章

README 中微信、QQ 和企微各有一个 endpoint 徽章，数据分别来自专用 `compatibility-badge-data` 分支的 `wechat.json`、`qq.json` 和 `wecom.json`。共享 compatibility workflow 在终态汇总结构化输出；独立 `workflow_run` 发布器只接受官方仓库 `main` 上三个应用入口由 `schedule` 或 `workflow_dispatch` 启动的 `completed` 运行。发布器检出默认分支代码，下载报告后只解析有界 JSON，不执行 artifact 内容。

状态依据精确候选和阶段证据分类：

- 绿“已兼容”：候选静态检查、固定历史回归及真实运行验证均通过。版本只取该候选报告。
- 黄“待合并”：适配候选运行验证通过、正式登记完成，且 PR 已成功标为 ready；不表示已合并。
- 黄“待验证”：新适配静态检查和固定回归通过，但精确候选的运行验证尚未完成。
- 橙“需适配”：verify-only 的静态选择报告明确为 `NO_MATCH` 或 `CONFLICT`，尚未尝试适配。
- 橙“适配未完成”：确有适配尝试，但结构化终态显示阻塞或中断；已有 checkpoint 仍可用于后续恢复。
- 红“回归失败”：精确历史样本报告明确失败。
- 红“验证未通过”：严格运行 verifier 在健康环境中确认 `RUNTIME_INCOMPATIBLE`。
- 红“检查失败”或“构建失败”：只接受结构化检查/构建失败证据。
- 灰“执行异常”：报告缺失、身份不匹配、超时或失败原因不明；灰“已取消”仅对应取消；灰“暂无记录”表示尚无合格完成运行。

版本名只从绑定的精确候选读取；恢复旧 checkpoint 时不借用本次新发现候选的版本。候选或报告无法验证时不猜版本。公开 JSON 仅保存 app、run ID/attempt、源 SHA、状态、候选版本名/版本码及 APK SHA-256，不保存 URL、token、凭据、自由文本诊断或原始运行 payload。

适配 job 总是单独导出白名单摘要：仅在模型步骤实际运行或精确的静态验证 checkpoint 已恢复时标记适配尝试；新版本和静态成功证据必须来自该 task 的候选报告。runtime job 明确失败或超时时显示执行异常，静态成功和 job 结果缺失本身不会冒充运行验证通过。

发布器逐应用比较 `runNumber` 和 `runAttempt`，并以 compare-and-swap 重试更新对应 JSON，保留另两个应用的文件。`compatibility-badge-data` 分支首次创建前，endpoint 暂无记录且可能不可用；首个合格完成运行发布后才可读取。该数据分支与已有 `build-badge-data/build.json` 完全分开。

## 主分支构建徽章

README 的“构建”徽章只跟踪官方仓库 `main` 分支 push 触发的 `Build module APK`。单测、固定静态回归、release APK 构建签名和产物上传全部有成功证据时显示绿色（“通过”）；能确认的检查或构建失败显示红色。取消、超时、依赖或样本下载、runner 异常、上传失败以及已完成运行缺少或无法匹配报告显示灰色；没有合格完成运行时 bootstrap 状态为“暂无记录”。

发布器由独立的 `workflow_run` workflow 运行，只处理 `completed` 事件并检出默认分支代码；下载的 badge JSON 仅按大小、schema、run ID、attempt 和 commit SHA 校验，不执行。它通过 compare-and-swap 更新专用 `build-badge-data` 分支，并拒绝覆盖较新的 run 或 rerun attempt。该分支尚不存在时无需手动创建：首个合格 main push 的完成事件会以该分支和 `build.json` 自动初始化；在该事件完成前，endpoint 尚无可读记录。构建 workflow 保持 `contents: read`，且忽略该数据分支以避免递归构建。

Gradle 构建失败分类要求失败 task 与已知编译、签名或 APK 创建异常同时匹配；仅有 task 名称不足以判红。已识别的依赖/网络、OOM、I/O、文件系统及 daemon 原因，以及无法确认的异常，均归为执行异常。静态检查器报错、输入不受支持或分析未完成也归为执行异常；确定无匹配、方案冲突或固定期待不符才归为检查失败。

## 指定 APK 的候选检查

兼容性入口调用固定提交的 [LSPosedModuleCI](https://github.com/NKU100/LSPosedModuleCI)。[工作流封装](../.github/workflows/runtime-validation.yml)和[本地加载器](../scripts/ci/framework.py)必须使用同一提交。升级时同步修改两处完整 SHA，再运行下面的契约测试。框架版本、验证脚本或应用策略变化后，旧的运行验收保留在历史记录中，首次检查需重新验证。

[应用配置](../ci/apps/)声明包名、签名、验收路径和允许修改的范围。[ImPad 适配器](../ci/impad.py)负责官方源发现、JVM 语义规则、历史回归、原始证据复核和结果映射。共享流程负责核对 APK 身份、安排各阶段、校验跨任务产物和管理 ReDroid。定时任务只有在官方候选通过静态检查和历史回归、没有待恢复任务且命中相同输入的验收时，才跳过模块构建和设备。正式验收仍由 ImPad 在确认 main 未改变后写入。

首次运行需要 Git 访问框架的公开仓库。离线环境可指定已检出同一提交的 `MODULE_CI_ROOT`。默认缓存为 `$XDG_CACHE_HOME/lsposed-module-ci/<SHA>`，未设置时使用 `~/.cache`。运行 Python 契约测试需要 Python 3.11 或更新版本、支持 Draft 2020-12 的 `jsonschema` 和 Ruby。

```sh
python3 -m scripts.ci.framework
python3 -m unittest scripts.test_module_ci scripts.test_acceptance_reuse_workflow scripts.test_runtime_validation_workflow
```

在 GitHub Actions 中选择 **Check WeChat compatibility**、**Check QQ compatibility** 或 **Check WeCom compatibility**，再选择 `operation`。

- `verify` 执行共享静态检查、分组回归和独立运行验收。它不启动模型、创建 PR 或写正式验收表。可用 `module_run_id` 和 `module_artifact` 指定模块，留空时使用默认构建。
- `adapt` 仅对尚未登记的精确 APK 输入启动隔离适配。静态检查必须给出结构化不兼容报告。若静态结果为 `SELECTED`，则必须有独立运行验收的 `RUNTIME_INCOMPATIBLE` 结论，并在模型启动前根据原始证据复核。下载失败、运行环境异常、超时或证据缺失不能触发运行失败适配。修改后重新走静态检查、分组回归和独立运行验收。恢复细节见[自动适配的 Goal 与检查点](ci/goal-checkpoints.md)。

`apk_url` 可以填写精确 APK 或 XAPK 的公共 HTTPS 直链，支持第三方来源和查询参数。每次重定向都检查 HTTPS 和公共目标地址。留空时，自动发现仅使用官方来源。有所有者新反馈和可用检查点时，适配任务优先复查检查点指定的输入。

下载和 XAPK 解包各有 1.5 GB 上限。所有分包保持原始签名，由共享检查器核对官方证书、包名、版本和 ABI。候选保存外层下载哈希与每个 APK 的哈希。独立验收整体安装并复核已安装分包哈希，不会换成最新版本。GitHub Actions 的完整运行验收与本地静态检查分别记录。

本地可用共享候选准备器检查指定 URL 并生成候选报告：

```sh
export APK_URL='https://<公共下载主机>/<精确 APK 或 XAPK 路径>'
python3 -m scripts.ci.candidate_selection \
  --app-id qq \
  --apk-url "${APK_URL:?请设置精确 HTTPS APK 或 XAPK 下载 URL}" \
  --directory work/candidates/qq
```

将 `qq` 换成 `wecom` 或 `wechat` 时，使用对应应用的下载 URL。此命令生成候选报告，不执行分组回归、Android 模块构建、独立运行验收或登记。

## 有界回归与身份

`python3 -m scripts.ci.static_regression --app-id qq`、`--app-id wecom` 和 `--app-id wechat` 分别从对应的 `acceptance-v2.json` 选取最多三个历史行为组。`--all-apps` 为三款应用执行同样的检查。选样按完整 APK 输入去重，组内先用哈希匹配的缓存包，缓存缺失时依次尝试原始下载。每组用实际取得的第一份原包及其验收记录执行一次静态检查。原包全部不可用时记录该组跳过。检查器、规则或验收归档出错时回归失败。详情见输出目录下的 `results.json`。

三个应用通过 `SemanticAppCatalogs.forApp` 选择各自的语义规则目录。规则和策略随模块源码构建。运行时依据当前启动代码解析完整计划，校验包身份并绑定策略。验收表用于 CI 回归、验收复用和证据索引，模块启动时不加载它。

## 构建签名

本地 release 构建需在未纳入版本控制的 `keystore.properties` 中配置 `storeFile`、`storePassword`、`keyAlias` 和 `keyPassword`，或提供构建配置支持的签名环境变量。配置完成后执行：

```sh
./gradlew --no-daemon :app:assembleRelease :app:verifyReleaseModuleMetadata
```

不得把密钥或目标应用 APK 放入仓库。`THIRD_PARTY_NOTICES.md` 和模块 `assets/licenses/` 应与实际运行依赖及所分发许可证保持一致；更新依赖时重新核对依赖锁、原始许可证和 APK 内材料。

## 运行日志

按同一进程、同一启动顺序核对以下事件。

1. 微信和企业微信记录 `tinker_ready`，QQ 在 `:MSF` 进程记录 `qfix_ready`。微信在 Tinker 设置实际 loader 后、执行 `createInlineFence` 前安装 `inner`、`tablet`、`login` 三个 Hook，后续通过 `onBaseContextAttached` 监视启动代次。
2. `rule-runtime event=semantic_plan protocolVersion=2` 给出完整计划、`executionSha256`、`cacheHit` 和 `attempts`。检查[启动快照和计划缓存](development/semantic-runtime-cache.md)时要同时核对已安装 APK、分包和活动 loader 的有序代码输入。
3. `rule-runtime event=hook_installed protocolVersion=2` 给出进程、Hook 数量、策略、快照和执行摘要。执行摘要应与计划事件相同。安装成功后还需验证微信、企微的登录入口和二维码页面，或 QQ 的自然请求对照。

QQ 和企微的 `semantic plan rejected` 表示解析器未选出唯一完整计划。`semantic installation failed` 后的原因可用于区分输入、方法绑定和注册错误。看到 `startup inputs changed repeatedly` 表示两次尝试后仍未完成安装。微信早期入口会记录 `wechat-early-after installation rejected` 或 `wechat-early-after phase=failed`。出现 `RESTART_REQUIRED` 时要重启目标进程，不在原进程内切换计划。

无账号运行验收不证明真实账号登录、服务端接受或双设备会话共存。Tinker readiness 观测不等于完整热补丁还原与匹配；QQ socket FD handoff 也未覆盖。
