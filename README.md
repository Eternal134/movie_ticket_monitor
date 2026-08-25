# 🎬 猫眼排场开售监控

监控指定影院、指定电影（可选指定影厅）的排场开售状态，从未开售变为**可购**的瞬间，通过微信模板消息推送提醒——适合蹲热门场次开票、预售转正售的场景。

**只提醒，不代购。** 检测到开售后你手动下单，程序负责「盯着」，你负责「抢」。

## 特性

- **直连猫眼数据接口**（`m.maoyan.com/ajax/cinemaDetail`），无需登录、无签名验证、返回结构化 JSON
- **多维度过滤**：影院 / 电影 / 影厅（如只盯 IMAX）/ 目标日期
- **状态迁移触发**：按场次唯一 ID 追踪状态，只在「未开售 → 可购」跳变时推送，不重复打扰
- **微信官方推送**：公众平台测试号模板消息直连（免费、无中间商），也支持 Server酱 / 企业微信机器人
- **推送信息丰富**：影院、电影、场次数、完整场次明细（时间/版本/影厅），点消息直达猫眼选座页
- **Windows 防睡眠**：监控期间系统不休眠（屏幕可正常关闭），退出后自动恢复
- 纯标准库 + requests，零重型依赖

## 快速开始

### 1. 安装

```bash
git clone <仓库地址>
cd movie_ticket_monitor
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt   # Windows
# source .venv/bin/activate && pip install -r requirements.txt   # Linux/Mac
```

### 2. 获取影院/电影 ID

手机浏览器打开 `m.maoyan.com`：

- 影院页 `https://m.maoyan.com/cinema/25428` → `cinema_id = 25428`
- 电影页 `https://m.maoyan.com/films/1545360` → `movie_id = 1545360`

### 3. 配置推送（微信测试号，推荐）

个人微信即可开通，免费无中间商：

1. 打开 [微信公众平台接口测试账号](https://mp.weixin.qq.com/debug/cgi-bin/sandbox?t=sandbox/login)，微信扫码登录
2. 记下 `appID` 和 `appsecret`
3. 用自己微信扫页面上的测试号二维码关注，在「测试号用户列表」拿到自己的 `OpenID`
4. 「模板消息接口」→ 新增模板，内容填：

   ```
   {{first.DATA}}
   影院：{{keyword1.DATA}}
   电影：{{keyword2.DATA}}
   场次：{{keyword3.DATA}}
   {{remark.DATA}}
   ```

5. 记下 `template_id`

> ⚠️ 测试号 90 天不登录会被回收，隔一两个月去扫个码续期。

也支持 Server酱（`push_type: serverchan`）和企业微信机器人（`push_type: wecom`）。

### 4. 填配置

```bash
copy config.example.json config.json   # Windows
# cp config.example.json config.json   # Linux/Mac
```

编辑 `config.json`：

| 字段 | 说明 |
|------|------|
| `cinema_id` / `movie_id` | 上一步拿到的 ID |
| `hall_filter` | 影厅过滤，如 `"IMAX"`、`"杜比"`，留空盯全部厅 |
| `target_date` | 目标观影日期，格式 `YYYYMMDD` |
| `push_type` | `wechat_test` / `serverchan` / `wecom` |
| `poll_interval` | 轮询间隔秒数，默认 60 |
| `expected_open_time` | 可选。预计开售时间（`2026-08-26T10:00`），前后 10 分钟自动切快速轮询 |

### 5. 测试 & 启动

```bash
# 测试：抓一次排场 + 发一条测试推送，验证整条链路
python monitor.py --test

# 正式监控（Ctrl+C 停止）
python monitor.py
```

Windows 用户可直接双击 `测试抓取.bat` / `启动监控.bat`。

## 工作原理

```
┌─────────┐    60s 轮询    ┌──────────────────┐   状态跳变    ┌──────────┐
│ 监控脚本 │ ────────────> │ m.maoyan.com      │ ──────────> │ 微信模板 │
│          │ <──────────── │ /ajax/cinemaDetail│              │ 消息推送 │
└─────────┘   排场 JSON    └──────────────────┘              └──────────┘
```

- m.maoyan.com 已是纯 SPA，排场数据来自 `/ajax/cinemaDetail?cinemaId=&movieId=&day=` 接口，无需签名
- 每个场次有唯一 `seqNo`，脚本据此追踪状态；`ticketStatus=0` 即可购
- **猫眼任何时刻只返回今天起 3 天的排场**（滚动放票）。目标日期在 3 天窗口外时接口无数据属正常现象，脚本会安静轮询，等排场公布即触发

## 注意事项

- 请保持合理轮询频率（默认 60s 足够），频率过高可能触发风控
- 本项目仅供个人学习使用，请勿用于商业用途或大规模抓取
- 猫眼接口若变更，`--test` 模式会显示抓取失败，欢迎提 issue
- 电脑需保持开机运行脚本；脚本已内置 Windows 防睡眠，但「合盖即睡眠」的机型请勿合盖

## License

MIT
