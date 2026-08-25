#!/usr/bin/env python3
"""
猫眼电影排场开售监控器
======================
检测到目标影院排场从"待开售"变为"可购"时，推送微信提醒。

数据通道 (2026-08 实测可用):
  GET https://m.maoyan.com/ajax/cinemaDetail?cinemaId={id}&movieId={mid}&day={YYYYMMDD}
  返回 JSON: showData.movies[] -> shows[](按日期) -> plist[](具体场次)
  一次请求返回今天起 3 天的排场。

用法:
  1. 编辑 config.json 填入影院ID、电影ID、推送key
  2. 测试模式:  python monitor.py --test
  3. 监控模式:  python monitor.py

依赖:
  pip install requests beautifulsoup4
"""

import argparse
import json
import logging
import sys
import time
from datetime import datetime
from pathlib import Path

try:
    import requests
except ImportError:
    print("缺少 requests，请先安装: pip install requests")
    sys.exit(1)


# ============================================================
# 配置加载
# ============================================================

CONFIG_PATH = Path(__file__).parent / "config.json"


def load_config():
    if not CONFIG_PATH.exists():
        if (CONFIG_PATH.parent / "config.example.json").exists():
            print("config.json 不存在。请复制 config.example.json 为 config.json 并填入你的配置:")
            print("  Windows: copy config.example.json config.json")
            print("  Linux/Mac: cp config.example.json config.json")
        else:
            print("config.json 不存在，请先配置")
        sys.exit(1)
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


# ============================================================
# 猫眼数据抓取
# ============================================================

class MaoyanMonitor:
    """
    猫眼电影排场监控 (走 H5 AJAX 接口 cinemaDetail)

    接口: https://m.maoyan.com/ajax/cinemaDetail
    参数: cinemaId, movieId, day (YYYYMMDD)
    返回: showData.movies[] 每部电影 -> shows[] 按日期分组 -> plist[] 具体场次

    场次关键字段:
      seqNo             场次唯一ID (状态迁移追踪用)
      dt / tm / tp      日期 / 时间 / 制式
      th / lang         影厅 / 语言
      ticketStatus      0=可购, 其他=不可购(售罄/停售/未开售)
      ticketStatusContent  状态文案, 如 "已售罄"
      saleTimeText      预售开售时间文案, 如 "9月1日 10:00 开售"
    """

    MOBILE_UA = (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 "
        "Mobile/15E148 Safari/604.1"
    )

    def __init__(self, config):
        self.cinema_id = str(config["cinema_id"])
        self.movie_id = str(config.get("movie_id", ""))
        self.target_date = config.get("target_date", "")  # YYYYMMDD
        self.movie_name_filter = config.get("movie_name", "")  # 可选, 按电影名过滤
        self.hall_filter = config.get("hall_filter", "")  # 可选, 按影厅关键词过滤, 如 "IMAX"
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": self.MOBILE_UA,
            "Referer": f"https://m.maoyan.com/cinema/{self.cinema_id}",
            "Origin": "https://m.maoyan.com",
        })
        # 目标日期的规范化形式, 用于比对 dt 字段 (YYYY-MM-DD)
        self.target_dt = (
            f"{self.target_date[:4]}-{self.target_date[4:6]}-{self.target_date[6:8]}"
            if len(self.target_date) == 8 else ""
        )

    def fetch_showtimes(self):
        """
        获取排场数据, 返回标准化场次列表 (已按 target_date 过滤)

        返回: [{"seq": str, "movie_name": str, "time": str, "hall": str,
                "format": str, "status_type": str, "status_text": str,
                "sale_info": str}, ...]
              status_type: "on_sale" | "not_on_sale" | "sold_out" | "unknown"
        """
        url = "https://m.maoyan.com/ajax/cinemaDetail"
        params = {
            "cinemaId": self.cinema_id,
            "day": self.target_date or datetime.now().strftime("%Y%m%d"),
        }
        if self.movie_id:
            params["movieId"] = self.movie_id

        try:
            resp = self.session.get(url, params=params, timeout=10)
            if resp.status_code != 200:
                logging.warning(f"cinemaDetail 接口返回 {resp.status_code}")
                return []
            data = resp.json()
            return self._parse(data)
        except json.JSONDecodeError:
            logging.warning("接口返回非 JSON, 可能被风控拦截或接口变更")
            return []
        except Exception as e:
            logging.warning(f"抓取失败: {e}")
            return []

    def _parse(self, data):
        """解析 cinemaDetail JSON -> 标准化场次列表"""
        showtimes = []
        show_data = data.get("showData") or {}
        movies = show_data.get("movies", [])

        for movie in movies:
            if not isinstance(movie, dict):
                continue
            name = movie.get("nm", "未知")

            # 按 movie_id 过滤 (cinemaDetail 会返回影院全部电影)
            if self.movie_id and str(movie.get("id", "")) != self.movie_id:
                continue

            # 可选: 按电影名过滤
            if self.movie_name_filter and self.movie_name_filter not in name:
                continue

            for day_group in movie.get("shows", []):
                # 不指定目标日期时返回全部
                if self.target_dt and day_group.get("showDate") != self.target_dt:
                    continue

                for st in day_group.get("plist", []):
                    if not isinstance(st, dict):
                        continue

                    # 可选: 按影厅关键词过滤 (如 "IMAX" 只保留 IMAX 厅)
                    if self.hall_filter and self.hall_filter not in str(st.get("th", "")):
                        continue

                    status_type, status_text = self._classify(st)
                    showtimes.append({
                        "seq": str(st.get("seqNo", "")),
                        "movie_name": name,
                        "time": f"{st.get('tm', '')} {st.get('tp', '')} {st.get('lang', '')}".strip(),
                        "hall": st.get("th", ""),
                        "format": st.get("tp", ""),
                        "status_type": status_type,
                        "status_text": status_text,
                        "sale_info": st.get("saleTimeText", "") or "",
                        "date": st.get("dt", ""),
                    })
        return showtimes

    @staticmethod
    def _classify(st):
        """
        判断单场次开售状态

        返回: (status_type, status_text)
          on_sale     ticketStatus == 0
          not_on_sale 有开售时间信息 (saleTimeText) 或文案含"开售"
          sold_out    文案含"售罄"/"停售"/"下架"
          unknown     其他
        """
        ts = st.get("ticketStatus")
        content = str(st.get("ticketStatusContent", ""))
        sale_text = str(st.get("saleTimeText", ""))

        if ts == 0 or content == "":
            return "on_sale", "可购"

        for kw in ("售罄", "停售", "下架", "不可售"):
            if kw in content:
                return "sold_out", content

        if sale_text or "开售" in content:
            return "not_on_sale", sale_text or content

        return "unknown", content or f"ticketStatus={ts}"

    @staticmethod
    def summary(showtimes):
        """按电影汇总状态, 返回 [(电影名, 可购n, 待开售n, 售罄n, 未知n), ...]"""
        by_movie = {}
        for st in showtimes:
            name = st["movie_name"]
            if name not in by_movie:
                by_movie[name] = {"on_sale": 0, "not_on_sale": 0, "sold_out": 0, "unknown": 0}
            by_movie[name][st["status_type"]] += 1
        return [
            (name, c["on_sale"], c["not_on_sale"], c["sold_out"], c["unknown"])
            for name, c in by_movie.items()
        ]


# ============================================================
# 通知推送
# ============================================================

class Notifier:
    """
    微信推送通知器
    支持: 微信测试号模板消息(官方API) / Server酱 / 企业微信机器人
    """

    def __init__(self, config):
        self.push_type = config.get("push_type", "serverchan")
        self.serverchan_key = config.get("serverchan_key", "")
        self.wecom_webhook = config.get("wecom_webhook", "")
        self.wx_appid = config.get("wx_appid", "")
        self.wx_secret = config.get("wx_secret", "")
        self.wx_openid = config.get("wx_openid", "")
        self.wx_template_id = config.get("wx_template_id", "")
        self.cinema_name = config.get("cinema_name", "")
        self.cinema_id = str(config.get("cinema_id", ""))
        # access_token 缓存 (有效期 7200s)
        self._token_cache = {"token": "", "expire_at": 0}

    def send(self, title, content=None, **fields):
        """
        发送推送

        Args:
            title: 主标题 (微信作为 first, 其他通道作为消息标题)
            content: 纯文本内容 (serverchan/wecom 用, 微信作为 remark 兜底)
            **fields: 结构化字段 (仅 wechat_test 用)
                cinema: 影院名
                movie: 电影名 (多个用逗号分隔)
                shows: 场次摘要, 如 "5 个 IMAX 场次, 最早 09:30"
                remark: 详情/备注 (覆盖 content)
        """
        if self.push_type == "wechat_test":
            return self._send_wechat_test(title=title, content=content, **fields)
        elif self.push_type == "serverchan":
            return self._send_serverchan(title, content or "")
        elif self.push_type == "wecom":
            return self._send_wecom(title, content or "")
        else:
            logging.warning(f"未知推送类型: {self.push_type}")
            return False

    def _get_wx_token(self):
        """获取微信测试号 access_token (带缓存, 有效期 7200s)"""
        now = time.time()
        if self._token_cache["token"] and now < self._token_cache["expire_at"]:
            return self._token_cache["token"]

        url = "https://api.weixin.qq.com/cgi-bin/token"
        params = {
            "grant_type": "client_credential",
            "appid": self.wx_appid,
            "secret": self.wx_secret,
        }
        try:
            resp = requests.get(url, params=params, timeout=10)
            result = resp.json()
            token = result.get("access_token")
            if token:
                # 提前 5 分钟过期, 避免边界问题
                self._token_cache = {
                    "token": token,
                    "expire_at": now + int(result.get("expires_in", 7200)) - 300,
                }
                return token
            logging.error(f"获取 access_token 失败: {result}")
            return ""
        except Exception as e:
            logging.error(f"获取 access_token 异常: {e}")
            return ""

    def _send_wechat_test(self, title, content=None, **fields):
        """
        通过微信公众平台测试号模板消息推送 (微信官方 API, 免费无中间商)

        模板需使用微信官方标准占位符 (5 段):
          {{first.DATA}}        标题/摘要 (红)
          {{keyword1.DATA}}     影院 (蓝)
          {{keyword2.DATA}}     电影 (蓝)
          {{keyword3.DATA}}     场次摘要 (蓝)
          {{remark.DATA}}       详情/备注 (灰)

        前置准备:
          1. mp.weixin.qq.com/debug/cgi-bin/sandbox?t=sandbox/login 扫码登录
          2. 记下 appID / appsecret
          3. 微信扫测试号二维码关注, 用户列表里拿到自己的 OpenID
          4. 模板消息接口 -> 新增模板, 粘贴下面的模板内容
        """
        if not all([self.wx_appid, self.wx_secret, self.wx_openid, self.wx_template_id]):
            logging.error("微信测试号配置不完整 (需 wx_appid/wx_secret/wx_openid/wx_template_id)")
            return False

        token = self._get_wx_token()
        if not token:
            return False

        payload = {
            "touser": self.wx_openid,
            "template_id": self.wx_template_id,
            "url": f"https://m.maoyan.com/cinema/{self.cinema_id}",
            "data": {
                "first":     {"value": title,                          "color": "#E24B4A"},
                "keyword1":  {"value": fields.get("cinema", self.cinema_name or "—"), "color": "#173177"},
                "keyword2":  {"value": fields.get("movie", "—"),        "color": "#173177"},
                "keyword3":  {"value": fields.get("shows", "—"),        "color": "#173177"},
                "remark":    {"value": fields.get("remark", content or ""), "color": "#888888"},
            },
        }
        url = f"https://api.weixin.qq.com/cgi-bin/message/template/send?access_token={token}"
        try:
            resp = requests.post(url, json=payload, timeout=10)
            result = resp.json()
            if result.get("errcode") == 0:
                logging.info("微信测试号 推送成功")
                return True
            # token 失效则清缓存重试一次
            if result.get("errcode") in (40001, 40014, 42001):
                logging.warning("access_token 已失效, 清除缓存重试")
                self._token_cache = {"token": "", "expire_at": 0}
                token = self._get_wx_token()
                if token:
                    url = f"https://api.weixin.qq.com/cgi-bin/message/template/send?access_token={token}"
                    resp = requests.post(url, json=payload, timeout=10)
                    result = resp.json()
                    if result.get("errcode") == 0:
                        logging.info("微信测试号 推送成功 (重试后)")
                        return True
            logging.error(f"微信测试号 推送失败: {result}")
            return False
        except Exception as e:
            logging.error(f"微信测试号 推送异常: {e}")
            return False

    def _send_serverchan(self, title, content):
        """通过 Server酱 (sct.ftqq.com) 推送到微信"""
        if not self.serverchan_key:
            logging.error("Server酱 sendkey 未配置 (config.json -> serverchan_key)")
            return False

        url = f"https://sctapi.ftqq.com/{self.serverchan_key}.send"
        try:
            resp = requests.post(url, data={"title": title, "desp": content}, timeout=10)
            result = resp.json()
            if result.get("code") == 0:
                logging.info("Server酱 推送成功")
                return True
            logging.error(f"Server酱 推送失败: {result}")
            return False
        except Exception as e:
            logging.error(f"Server酱 推送异常: {e}")
            return False

    def _send_wecom(self, title, content):
        """通过企业微信群机器人 Webhook 推送"""
        if not self.wecom_webhook:
            logging.error("企业微信 webhook 未配置 (config.json -> wecom_webhook)")
            return False

        try:
            resp = requests.post(self.wecom_webhook, json={
                "msgtype": "markdown",
                "markdown": {"content": f"**{title}**\n\n{content}"},
            }, timeout=10)
            result = resp.json()
            if result.get("errcode") == 0:
                logging.info("企业微信 推送成功")
                return True
            logging.error(f"企业微信 推送失败: {result}")
            return False
        except Exception as e:
            logging.error(f"企业微信 推送异常: {e}")
            return False


# ============================================================
# Windows 防睡眠 (仅在监控期间保持系统唤醒, 屏幕可正常关闭)
# ============================================================

def prevent_sleep():
    """声明 '系统别睡' (ES_CONTINUOUS | ES_SYSTEM_REQUIRED)。
    返回 True 表示已生效 (仅 Windows)。"""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        # ES_CONTINUOUS=0x80000000 | ES_SYSTEM_REQUIRED=0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
        return True
    except Exception:
        return False


def allow_sleep():
    """恢复默认电源策略 (ES_CONTINUOUS)。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
    except Exception:
        pass


# ============================================================
# 监控主循环
# ============================================================

def run_monitor(config):
    """启动监控循环 (状态迁移触发推送)"""
    monitor = MaoyanMonitor(config)
    notifier = Notifier(config)

    poll_interval = config.get("poll_interval", 60)
    fast_poll_interval = config.get("fast_poll_interval", 3)
    expected_open_time = config.get("expected_open_time", "")
    max_errors = config.get("max_errors", 20)

    # 上一轮各场次状态: {seqNo: status_type}
    prev_state = {}
    first_round = True

    consecutive_errors = 0

    logging.info("=" * 60)
    logging.info("监控启动")
    if prevent_sleep():
        logging.info("  防睡眠: 已启用 (监控期间系统不会休眠, 屏幕可正常关闭)")
    logging.info(f"  影院: {config.get('cinema_name', '')} (ID: {monitor.cinema_id})")
    logging.info(f"  电影ID: {monitor.movie_id or '全部'}")
    logging.info(f"  目标日期: {monitor.target_date or '今天'}")
    logging.info(f"  轮询间隔: {poll_interval}s")
    logging.info(f"  推送方式: {notifier.push_type}")
    if expected_open_time:
        logging.info(f"  预计开售: {expected_open_time}")
    logging.info("=" * 60)

    while True:
        try:
            # ---- 自适应轮询间隔 ----
            current_interval = poll_interval
            if expected_open_time:
                try:
                    open_dt = datetime.fromisoformat(expected_open_time)
                    delta_sec = (datetime.now() - open_dt).total_seconds()
                    # 预计开售前后 10 分钟内, 切换到快速轮询
                    if -300 <= delta_sec <= 300:
                        current_interval = fast_poll_interval
                        if 0 < delta_sec < 60:
                            logging.info(f">> 已过预计开售时间 {delta_sec:.0f}s, 可能随时开售!")
                        elif delta_sec < 0:
                            logging.info(f">> 距预计开售 {abs(delta_sec):.0f}s, 已切换快速轮询")
                except ValueError:
                    pass

            # ---- 获取排场快照 ----
            showtimes = monitor.fetch_showtimes()

            if not showtimes:
                # 目标日期排场还没公布 (接口只返回今天起 3 天)
                logging.info(f"目标日期 {monitor.target_date} 暂无排场 (可能尚未公布)")
                consecutive_errors = 0
                time.sleep(current_interval)
                continue

            now = datetime.now()
            current_state = {st["seq"]: st["status_type"] for st in showtimes}

            # 状态汇总日志
            for name, on, wait, sold, unk in monitor.summary(showtimes):
                parts = []
                if on:
                    parts.append(f"可购{on}")
                if wait:
                    parts.append(f"待开售{wait}")
                if sold:
                    parts.append(f"售罄{sold}")
                if unk:
                    parts.append(f"未知{unk}")
                logging.info(f"  {name}: {' / '.join(parts)}")

            # ---- 检测状态迁移: 非可购 -> 可购 ----
            newly_on_sale = [
                st for st in showtimes
                if st["status_type"] == "on_sale"
                and st["seq"] in current_state
                and prev_state.get(st["seq"]) not in ("on_sale",)
            ]

            if newly_on_sale and (prev_state or first_round):
                # 首轮且全部已可购: 提示一次 "已在售", 不算开售跳变
                if first_round and not prev_state:
                    note = "启动时已处于可购状态"
                else:
                    note = ""

                movie_names = list(dict.fromkeys(st["movie_name"] for st in newly_on_sale))
                earliest_time = min(
                    (st["time"] for st in newly_on_sale if st.get("time")),
                    default="",
                )
                # 微信模板场次摘要: 提取最早的开场时间, 例如 "5 个 IMAX 场次, 最早 09:30"
                hall_hint = ""
                if newly_on_sale and newly_on_sale[0].get("hall"):
                    hall_hint = newly_on_sale[0]["hall"]
                    if len(newly_on_sale) > 1 and newly_on_sale[0]["hall"] == newly_on_sale[-1]["hall"]:
                        hall_hint = newly_on_sale[0]["hall"]
                shows_summary = (
                    f"{len(newly_on_sale)} 个场次可购"
                    + (f", 最早 {earliest_time}" if earliest_time else "")
                    + (f" | {hall_hint}" if hall_hint else "")
                )

                # remark: 场次明细列表 (最多 10 条, 微信 remark 长度有限)
                detail_lines = [
                    f"• {st['date']} {st['time']} | {st['hall']}"
                    for st in newly_on_sale[:10]
                ]
                if len(newly_on_sale) > 10:
                    detail_lines.append(f"… 等共 {len(newly_on_sale)} 个场次")
                remark = (
                    (f"[{note}] " if note else "")
                    + "场次明细:\n"
                    + "\n".join(detail_lines)
                    + f"\n\n👉 抢票直达: https://m.maoyan.com/cinema/{monitor.cinema_id}"
                )

                # serverchan / wecom 兜底用的纯文本
                content = "\n".join([
                    f"影院: {config.get('cinema_name', '')}",
                    f"时间: {now.strftime('%Y-%m-%d %H:%M:%S')}" + (f" ({note})" if note else ""),
                    f"可购场次: {len(newly_on_sale)} 个",
                    "",
                    "场次详情:",
                    *detail_lines,
                    "",
                    f"抢票直达: https://m.maoyan.com/cinema/{monitor.cinema_id}",
                ])
                title = f"🎬 {', '.join(movie_names)} 已开售!"

                notifier.send(
                    title=title,
                    content=content,
                    cinema=config.get('cinema_name', ''),
                    movie=', '.join(movie_names),
                    shows=shows_summary,
                    remark=remark,
                )

                logging.info("=" * 40)
                logging.info(f"!!! 检测到可购场次 ({note or '状态迁移'})! 已推送提醒 !!!")
                for st in newly_on_sale[:10]:
                    logging.info(f"  -> {st['movie_name']} {st['date']} {st['time']} {st['hall']}")
                logging.info("=" * 40)

            prev_state = current_state
            first_round = False
            consecutive_errors = 0

        except requests.RequestException as e:
            consecutive_errors += 1
            logging.warning(f"网络错误 ({consecutive_errors}/{max_errors}): {e}")

        except KeyboardInterrupt:
            logging.info("用户中断 (Ctrl+C), 监控停止")
            break

        except Exception as e:
            consecutive_errors += 1
            logging.error(f"未知错误 ({consecutive_errors}/{max_errors}): {e}", exc_info=True)

        if consecutive_errors >= max_errors:
            logging.error(f"连续错误达 {max_errors} 次, 退出")
            break

        time.sleep(current_interval)


# ============================================================
# 测试模式
# ============================================================

def run_test(config):
    """单次获取排场数据并打印, 用于验证抓取逻辑"""
    monitor = MaoyanMonitor(config)

    print()
    print("=" * 60)
    print("  测试模式 - 猫眼排场抓取 (接口: /ajax/cinemaDetail)")
    print(f"  影院: {config.get('cinema_name', '')} (ID: {monitor.cinema_id})")
    print(f"  电影ID: {monitor.movie_id or '全部'}")
    print(f"  目标日期: {monitor.target_date or '今天'}")
    print("=" * 60)
    print()

    showtimes = monitor.fetch_showtimes()

    if not showtimes:
        print("  *** 未获取到目标日期的排场数据 ***")
        print()
        print("  可能原因:")
        print("  1. 目标日期排场尚未公布 (猫眼一次只返回今天起 3 天)")
        print("  2. 影院ID / 电影ID 错误")
        print("  3. 猫眼接口再次变更 (返回非 JSON 可能是被风控)")
    else:
        print(f"  获取到 {len(showtimes)} 个场次:")
        print()
        for name, on, wait, sold, unk in monitor.summary(showtimes):
            parts = []
            if on:
                parts.append(f"可购 {on}")
            if wait:
                parts.append(f"待开售 {wait}")
            if sold:
                parts.append(f"售罄 {sold}")
            if unk:
                parts.append(f"未知 {unk}")
            print(f"  [{name}]  " + " | ".join(parts))
        print()
        print("  场次明细 (前 20 条):")
        for st in showtimes[:20]:
            mark = {
                "on_sale": "可购",
                "not_on_sale": "待开售",
                "sold_out": "售罄",
                "unknown": "未知",
            }[st["status_type"]]
            extra = f" ({st['sale_info']})" if st["sale_info"] else ""
            print(f"    {st['date']} {st['time']:<18} {st['hall']:<20} [{mark}]{extra}")

        on_count = sum(1 for st in showtimes if st["status_type"] == "on_sale")
        wait_count = sum(1 for st in showtimes if st["status_type"] == "not_on_sale")
        print()
        if on_count:
            print(f"  *** 有 {on_count} 个场次当前可购, 直接去买即可 ***")
            print("      (监控模式下启动时会推送一次提醒, 之后仅跟踪新变化)")
        if wait_count:
            print(f"  *** 有 {wait_count} 个场次待开售, 监控模式会盯到它变为可购 ***")

    print()
    print("=" * 60)

    # 测试推送
    push_configured = (
        config.get("serverchan_key")
        or config.get("wecom_webhook")
        or (config.get("wx_appid") and config.get("wx_secret")
            and config.get("wx_openid") and config.get("wx_template_id"))
    )
    if push_configured:
        print()
        answer = input("是否发送测试推送? (y/n): ").strip().lower()
        if answer == "y":
            notifier = Notifier(config)
            notifier.send(
                title="🎬 猫眼监控测试推送",
                content=f"猫眼监控测试\n影院: {config.get('cinema_name', '')}\n时间: {datetime.now()}",
                cinema=config.get('cinema_name', ''),
                movie="测试电影",
                shows="5 个 IMAX 场次可购, 最早 09:30 | 1号激光IMAX厅",
                remark="这是一条测试消息, 看到这条说明微信推送通道已就绪。\n\n👉 抢票直达: https://m.maoyan.com/cinema/25428",
            )
            print("推送已发送, 请检查微信")


# ============================================================
# 入口
# ============================================================

def main():
    parser = argparse.ArgumentParser(description="猫眼电影排场开售监控")
    parser.add_argument("--test", action="store_true", help="测试模式: 单次抓取并打印结果")
    args = parser.parse_args()

    config = load_config()

    # 日志配置
    log_file = Path(__file__).parent / "monitor.log"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[
            logging.FileHandler(log_file, encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
    )

    if args.test:
        run_test(config)
    else:
        try:
            run_monitor(config)
        except KeyboardInterrupt:
            logging.info("监控已停止")
        finally:
            allow_sleep()  # 恢复默认电源策略


if __name__ == "__main__":
    main()
