# MOZI 三端配送联调

客户小程序、商家与第三方协作页、调度页共用独立的 FastAPI 服务和 SQLite 数据库。以下命令从源码根目录运行。现有 SkyMind 启动脚本及 Compose 用于仿真，履约服务单独启动。

## 第一次运行

准备 Python 3.11 或更新版本、Node.js 22 或更新版本和 npm。在已安装依赖的主仓库中，可复用 `backend/.venv` 和 `frontend/node_modules` 里的 TypeScript 6.0.3。独立源码包可在 Windows PowerShell 中按顺序执行以下命令。

```powershell
py -3.11 -m venv backend\.venv
backend\.venv\Scripts\python.exe -m pip install -r backend\fulfillment\requirements.txt
npm ci --prefix wechat-client
node wechat-client/scripts/build.mjs
backend\.venv\Scripts\python.exe scripts/check-fulfillment.py
backend\.venv\Scripts\python.exe -m backend.fulfillment.local
```

在 macOS 或 Linux 中可用 `python3.11 -m venv backend/.venv` 创建环境，用 `backend/.venv/bin/python` 运行对应命令。构建脚本优先用小程序本地的 TypeScript，也可用环境变量 `MOZI_P4_TSC` 指定编译器的 `typescript/lib/tsc.js` 文件。

打开[统一登录页](http://127.0.0.1:18081/)。首次启动在本机生成 `data/fulfillment.accounts.local`。从该文件取对应账号的访问码，按角色在不同标签页登录。网页会话有效期为 8 小时。访问码、账号文件、数据库和开发者工具私有配置请留在本机。再次启动会沿用现有数据和账号，旧库自动补充领取反馈字段。给已有业务库升级前建议先停服务并备份数据库和配套账号文件。

| 使用者 | 入口 | 本地验收账号 |
| --- | --- | --- |
| 客户 | 微信开发者工具导入项目根目录下的 `wechat-client`，首页为「点餐与配送」 | 顾客甲、顾客乙 |
| 商家、配送方、站点 | [协作工作台](http://127.0.0.1:18081/partner) | 禾田店员、南街店员、东区配送员、西区配送员、海棠站员、南门站员 |
| 研发运维、调度 | [调度工作台](http://127.0.0.1:18081/dispatch) | 运维观察员只读，调度员可写 |

### 配置

| 环境变量 | 用途 |
| --- | --- |
| `MOZI_FULFILLMENT_DB` | 可选数据库路径，默认 `data/fulfillment.sqlite3`。账号文件放在同一目录。 |
| `MOZI_FULFILLMENT_PORT` | 本机 HTTP 默认 18081，独立 HTTPS 入口默认 18443。本机改端口后重新构建小程序。 |
| `MOZI_WX_PROJECT` | 可选的微信工程根目录，需含项目配置和已编译的 `build/miniprogram`。 |
| `MOZI_WECHAT_CLI` | 可选的 Windows 微信开发者工具 `cli.bat` 路径。自动检测失败时可配置或手动导入。 |
| `MOZI_FULFILLMENT_ORIGIN` | 真机构建用的 HTTPS 服务源地址，不带业务路径。改动后重新构建。 |
| `MOZI_WECHAT_LOGIN` | 构建时可设 `1` 显示微信登录或 `0` 显示访问码。默认配置了 HTTPS 域名时启用微信登录。 |
| `MOZI_WECHAT_APP_ID`、`MOZI_WECHAT_APP_SECRET` | 仅服务端使用，需与导入的微信项目对应。 |
| `MOZI_HTTPS_CERT`、`MOZI_HTTPS_KEY` | HTTPS 服务端使用的 PEM 证书链和对应私钥文件路径。 |
| `MOZI_FULFILLMENT_BIND` | 仅用于 HTTPS 入口，默认 `127.0.0.1`。 |

本机启动器只监听回环地址。默认工程使用测试用 AppID 占位值，导入时可在本机选用自己的测试项目配置。开发者工具联调本机 HTTP 时，只在该项目的开发调试设置中关闭合法域名校验。真机需在本地配置自己的 AppID、完成域名登记并提供可访问的 HTTPS 服务。回环地址只在开发者工具的开发环境生效。

## 微信登录与 HTTPS 验收

1. 为试用单独准备数据库。用上文的本机入口可初始化样例商家、取餐站和测试账号。停止本机入口后再启动 HTTPS 入口。`backend.fulfillment.secure` 只建表，不添加账号或餐品，也不提供打开本机开发者工具的接口。若使用空库，顾客登录后没有可选餐品。
2. 在服务进程的环境中配置微信 AppID、AppSecret、证书链及私钥路径，再运行 `backend\.venv\Scripts\python.exe -m backend.fulfillment.secure`。默认只供本机访问。真机测试需要提供手机可访问的受信任 HTTPS 服务，可将公网域名通过反向代理接到该入口。不要把本机验收入口、测试账号文件或私钥暴露到公网。
3. 在微信项目中使用对应的 AppID。按[微信小程序网络说明](https://developers.weixin.qq.com/miniprogram/dev/framework/ability/network.html)登记 request 合法域名，核对端口。将下面的示例域名换为已登记的服务地址。访问 `/api/health` 时，`ok` 表示数据库可读，`wechat_configured` 仅检查服务端两项微信配置是否存在，无法确认凭据有效。

```powershell
$env:MOZI_FULFILLMENT_ORIGIN='https://trial.example.org'
node wechat-client/scripts/build.mjs
```

4. 打开微信开发者工具的域名和证书校验，重新编译并在手机预览。按[微信登录流程](https://developers.weixin.qq.com/miniprogram/dev/framework/open-ability/login.html)，小程序通过 `wx.login` 取得临时凭证，服务端换取微信身份并返回有效期 8 小时的业务会话。小程序不保存 AppSecret 或微信会话密钥。相同小程序中的同一微信身份沿用同一顾客账号，首次登录不会继承本机顾客甲的订单。
5. 用两个测试身份分别下单，核对彼此订单隔离。退出后重新登录，检查原订单仍可查看。再检查断网重试、站点交接前后取餐码的显示、申诉及答复。回到本机访问码模式时，在未设置 `MOZI_FULFILLMENT_ORIGIN` 和 `MOZI_WECHAT_LOGIN` 的终端重新构建。

## 工作人员管理

管理员在数据库所在主机运行以下命令，确保 `MOZI_FULFILLMENT_DB` 指向同一个库。示例使用样例站点，访问码写入用户目录下的新文件，不会覆盖已有文件。请限制文件读取权限，单独保管。

```powershell
$py='backend\.venv\Scripts\python.exe'
& $py -m backend.fulfillment.accounts list
& $py -m backend.fulfillment.accounts create 试用站员 --role station --scope 海棠站 --output "$HOME\mozi-station.local"
& $py -m backend.fulfillment.accounts assign 试用站员 --role station --scope 南门站
& $py -m backend.fulfillment.accounts suspend 试用站员
& $py -m backend.fulfillment.accounts enable 试用站员
```

`merchant`、`carrier`、`station` 分别绑定已登记的门店、配送方、站点。`dispatch` 和只读的 `observer` 不填范围。顾客只能停用和恢复，不能通过此命令升为工作人员。调整角色、停用或恢复均撤销已有会话。恢复后原访问码仍有效。

## 验证一笔订单

1. 东区配送员为 D-01 上报位置或上线。顾客甲选择禾田厨房的香菇鸡肉饭与海棠站，立即下单。预约单在预约时间进入商家队列。
2. 禾田店员在「待接单」接单，然后在「备餐中」确认备餐完成。调度员把订单分配给 D-01，接货前仍可改派。设备占用至交接，站位占用至取餐核验完成。
3. 东区配送员确认接货，在「上报位置」同时填写经纬度，再确认到站。顾客在「查看配送详情」里查看本单进度和下一步。站点交接之前没有取餐码。
4. 海棠站员确认交接。顾客出示详情里的 6 位取餐码，站员在「待核验」核对订单并输入取餐码。成功后订单归档、取餐码失效、站位释放。站员看不到系统保存的取餐码。
5. 顾客可反馈已领取或撤回反馈。反馈本身不会释放站位。交接满 30 分钟仍未核验会产生异常。调度员可以在核实已取走并填写依据后复核结单。超时本身不会自动清空站点。

## 取消、售后和运营统计

- 预约及等待商家接单的订单可在详情页二次确认取消。取消后进入历史订单。接单和取消同时发生时，仅先成功的操作生效，另一方需核对最新状态。
- 商家接单后，顾客可在详情中申诉或申请退款，已取餐的订单也可提交。拒单仅支持申诉。每单同时只能有一个待答复申请。退款申请只登记给工作人员核实，系统未接入支付，不会转账或中止配送。
- 调度员在「异常处理」筛选「待答复售后」。处理备注仅供内部查看。「查看并答复」提交后，顾客能在订单详情中看到答复，申请随即关闭。请勿在答复中填写内部信息。
- 设备从分配到站点交接前可上报本单坐标。两项都留空只更新时间，单独发送心跳不生成轨迹。调度员和观察员可在「运力与站点」或订单记录看本单最近 200 个点。图中北向上，橙色为最新位置，连线只表示上报顺序。没有实机遥测或道路匹配。
- 「今日履约」按北京时间统计当天取餐结单数、取消数、当天到站订单从接货到到站的平均耗时。售后待答复数包含往日尚未答复的申请。

## 异常和重试

- 小程序发送订单前，按服务地址和账号分开保存未确认请求。只缓存请求编号、餐品、站点和预约时间，不保存访问码及取餐码。退出账号或重开小程序后，原账号先向服务查询回执，绝不自动下单。可手动「核对上一单」或「重试原订单」，重试沿用原请求编号和预约时间。成功后移除本机待确认记录。
- 本机存储不可写时不发送订单，仍可查看已有订单。若提示记录损坏，先核对进行中和历史订单，再清除本账号的损坏记录。换手机或清空本机数据后无法自动恢复待确认请求。
- 设备主动下线或超过 5 分钟未上报心跳后不能正常接货。主动下线后须点击「设备上线」，迟到的心跳和位置上报不会恢复在线。首次上报和普通心跳过期后的恢复方式不变。若实际已接货，调度可核实并填写原因后补录。已发生的到站仍可确认。
- 无运力时备好餐品会产生异常。资源恢复后显示等待分配，填写处理说明不会重复记作恢复。分配、改派、补录与核验均校验权限、状态及版本。
- 工作台约每 4 秒读取快照。服务约每 5 秒检查预约及超时，数据库故障时自动重试，间隔上限 30 秒。调度台显示连续失败次数。待接单、已派未接货、到站未交接均以 10 分钟为提醒阈值，运输中超过 5 分钟无新位置记录也会提醒。
- 商家、站点和配送员按当前分类每页查询 10 单。调度台总览读取各条路线的待派数量、执行中订单、前三条待派订单和前三条未结异常，点击查看全部可分页查询。客户只可查看本人订单的公开进度，调度备注及内部复核说明不显示给客户。
- 在异常处理弹窗提交后若回执丢失，原弹窗内不改内容直接重试会沿用同一编号，只写一条记录。关闭后再打开是一次新操作，请先查处理记录。网页点击退出会立即清除当前标签页的本机会话和订单内容。若服务器未确认注销，旧会话可能持续至原有效期结束，最长 8 小时。

## 回归和打包

```powershell
backend\.venv\Scripts\python.exe -m unittest backend.tests.test_fulfillment -v
node --test backend/tests/fulfillment-web.test.mjs
npm test --prefix wechat-client
backend\.venv\Scripts\python.exe scripts/check-fulfillment.py
backend\.venv\Scripts\python.exe scripts/package-fulfillment.py
```

跨端脚本使用临时数据库和随机本地端口，运行编译后的小程序页面逻辑，检查下单、丢回执恢复、账号切换、坐标上报、站点核验、售后答复、取消与归档。安装 OpenSSL 后可以另跑 `backend\.venv\Scripts\python.exe scripts/check-fulfillment.py --https`，需要时加 `--openssl` 指定可执行文件路径。脚本只在测试进程中信任临时证书。两个模式都模拟微信登录上游、页面生命周期和本机存储，不会登录现有账号。

源码包默认写入 `outputs/mozi-fulfillment.zip`，只收录履约服务、小程序源码、构建脚本、测试与本说明。再次打包请传入新的目标文件路径。源码包不含真实项目配置、数据库、访问码或证书。微信上游、真机和公网环境需分别验收。
