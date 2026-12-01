# Research Wiki 快速开始（Windows，零额度）

English: [QUICKSTART.md](QUICKSTART.md)

三步从零把 Wiki 打开。**这是零额度模式：不接模型、不接 Codex、不做任何检索，也不会自动运行研究**，所以不会花任何额度。需要 Windows PowerShell 5.1（系统自带）、Git 和 Python 3.11 或更新版本。

## 1. 克隆并装好依赖

```powershell
git config --global core.longpaths true
git clone https://github.com/WenyuChiou/AutoResearchAgent.git
cd AutoResearchAgent
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r harness-ui\requirements.txt
.\.venv\Scripts\python.exe harness-ui\setup_vendor.py
```

最后一句下载前端依赖 `three.core.js`（它被 Git 忽略，克隆下来默认没有，缺了 Wiki 起不来），并校验固定哈希。没有网络时加 `--from-file <已有的 three.core.js>`。

## 2. 自检（只读）

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File harness-ui\doctor.ps1
```

每一项显示“通过”，或“没通过：原因；怎么修”。只要“必需项”没通过，就照“怎么修”处理，再运行一次，直到最后写着“必需项全部通过”。自检不会替你安装或修改系统设置；标着“仅前端测试”“仅真实运行”“建议”的项不影响启动。其中 Codex 项会运行 `codex --version` 和 `codex login status`（只读本机状态，不调用模型、不检索）；不想运行它就给 doctor 加 `-SkipCodex`，`Start-Wiki.ps1` 调用 doctor 时已自动加上。

## 3. 启动

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File harness-ui\Start-Wiki.ps1 -Open
```

脚本会建好数据目录（默认 `C:/ara`，可用 `-DataDir` 换成别的短路径）、选一个空闲端口、启动并打开浏览器，首次启动大约要二三十秒。重复运行不会起第二个：同一个数据目录已有 Wiki 在运行时，直接打开已有的。

- 先干跑检查、什么都不启动：加 `-CheckOnly`
- 停止：`powershell -NoProfile -ExecutionPolicy Bypass -File harness-ui\Start-Wiki.ps1 -Stop`（数据目录不是默认值时加同一个 `-DataDir`）
- 默认端口被占用时自动换下一个，不会动占用它的程序；脚本只会停止它自己启动的、能确认是本项目 Wiki 的那个进程。

打开后在首页“新研究主题”里输入标题，点“创建项目”即可开始。

## 真实运行（会联网、会调用模型、会花额度）

`Start-Wiki.ps1 -Real` 把真实运行需要的东西一次传给 `run_v9.py`。下面每一项都要显式给出，缺任何一项就报错退出、什么都不启动，没有默认值：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File harness-ui\Start-Wiki.ps1 -Real `
  -DataDir D:\ara-real `
  -QueryRuntime <检索运行时配置文件> -QueryRuntimeSha256 <它的 sha256> `
  -Codex <codex 可执行文件路径> -CodexHome <专用 CODEX_HOME 目录> `
  -RunLimits <运行上限 json 文件> -Model <模型名>
```

默认只注册检索运行时、公开来源和模型，页面里逐步授权。想让页面能创建整轮运行许可，再单独加 `-EnableRunGrant`（默认关）；加了以后，启动前的确认里会单独列一行“页面将可以创建整轮运行许可”，因为一份许可可以覆盖多个步骤（例如依次检索、取原文和模型阅读全文）。

- `-QueryRuntime` 就是后端的 `--stage1-query-runtime` 配置文件（别名 `-ConfigFile`、`-ConfigSha256`）。脚本只算它的 sha256 和你给的值比对，不一致就拒绝。
- `-CodexHome` 里要已有 `config.toml`；`-MaterialsRoot` 可选，默认 `<数据目录>\materials`，必须已存在，脚本不替你建。
- `-SourceCapSeconds`（1 到 300，默认 300）是一次来源获取的期限。真实运行需要 300 秒，因为抓取、解析和登记共用这一个期限，而每次完整校验要花几秒；脚本会显式传 `--source-cap-seconds 300`。
- `-ModelCapSeconds`（1 到 600，默认 600）是一次模型作业（规划、阅读）的期限。启动器自己的默认值只有 120 秒，而一个阅读作业光本地校验就要几分钟，所以脚本会显式传 `--model-cap-seconds 600`。600 是上限，其中约一半要用于本机校验，留给模型生成的时间有限。超出 1..600（`-SourceCapSeconds` 超出 1..300 同理）会直接报错说明；启动器的上限不变。
- **运行上限文件里的 `seconds` 要按整段运行给够。** 它是一份共用预留，用掉不退。估算：`seconds` ≥ 规划（`-ModelCapSeconds`，600）+ N 篇 ×（模型阅读 600 + 取源 `-SourceCapSeconds`，300），N 取 `source_reads`。例如 `source_reads` 为 5 要 600 + 5 × 900 = 5100 秒。文件里的值不够时，确认页会打印算式、需要的值和当前值（只是提示，不拦启动）。
- 脚本只传路径，不读、不写、不打印这些文件的内容（唯一例外是上面的 sha256，以及从运行上限文件读出 5 个数字显示在确认里）。凭据留在你自己的 `CODEX_HOME`，脚本里没有。
- 启动前会打印“会联网、会调用模型、各项额度上限”，要求输入确认词 `START-REAL`；非交互时用 `-ConfirmReal START-REAL`。输错或不输，什么都不启动。想先看将要执行的命令行：加 `-PrintCommand`（只打印，不启动、不建任何东西）。
- 这些参数只是注册，不是授权：每一步仍要在页面里授权。
- `-Real` 不复用已在运行的 Wiki（它的额度和模型可能和这次确认的不一样）：发现数据目录里已有实例在运行就直接退出，先用 `-Stop` 停掉再启动。
- **要用整轮运行许可，`-Real` 还不够。** 许可只有在 Wiki 用 `run_v9_progression.py` 加同意书启动时才会真的往下跑（`--stage-progression-consent <同意书路径> --stage-progression-consent-sha256 <它的 sha256>`）。同意书绑定具体课题和版本，所以顺序是：先建课题并确认范围，再写同意书，最后用 `run_v9_progression.py` 重启。这几步目前要手工做，脚本不替你写同意书，也不自动换入口。

## 现在的限制

- 一键脚本默认是零额度模式；要真实运行用 `-Real`，见上一节“真实运行”（含整轮运行许可需要的额外步骤）。命令行的 `--stage1-run-request` 不再支持，启动时会被拒绝。
- 零额度下可以新建课题、写范围、导入已有检索规划，但**拿不到文献**：没有检索，账本里就没有来源，「导入已保存的来源包」的入口还没有。
- Stage 2、Stage 3 需要的运行配置，这个脚本没有传，默认不启用。
- 唯一入口是 `run_v9.py`（`Start-Wiki.ps1` 是它的零额度一键启动）。旧启动器 `run-project-workspace.py` 只为兼容保留，不再推荐，不支持的参数 `run_v9.py` 会在启动时拒绝并说明。
- 项目数据都在数据目录里，不在 Git 检出中。路径不能太长：`<数据目录>/projects` 不超过 60 个字符，超过时自检会提示换短路径。
- `Start-Wiki.ps1` 在 `.venv` 存在时会自动用它；也可以用 `-Python <路径>` 或环境变量 `ARA_PYTHON` 指定别的 Python。
- 只在已有的 Windows 账号上测过；没有在全新的干净 Windows 账号上测过。
