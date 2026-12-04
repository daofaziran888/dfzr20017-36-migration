"""节庆自由文本时间解析与场地时区解释。

旧版「时间安排」是自由文本，跨地展演无法直接核对起止。本模块把可辨认的
中文时间按**举办地时区**解释为带时区的起止时刻（新格式），同时：

- 原样保留旧文本（``raw_text``），新旧环境都能核对；
- 缺少日期、缺少结束时刻或场地无法辨别时返回结构化的待补原因，
  绝不猜测一个时段；
- 跨午夜的区间结束日顺延一天，并给出按场地本地日期占用的日期集合。

纯函数、无持久化依赖，便于单元测试与被迁移服务复用。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

# ---- 星期中文映射 ----
WEEKDAY_CN = {
    "一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6,
}
WEEKDAY_LABEL = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

# ---- 模糊/非具体时间信号：出现这些且没有绝对日期时一律待补 ----
VAGUE_WORDS = ("周末", "双休日", "周六日", "礼拜天", "节假日", "节日期间", "假期",
               "每周", "每逢", "定期", "固定时间", "待定", "暂定", "另行通知",
               "择期", "某月", "月底", "月初")
WEEKEND_ONLY_HINTS = ("周末", "双休日", "周六日")

# ---- 时间基准提示（文本里明确写了当地时间/北京时间）----
LOCAL_BASIS_HINTS = ("当地时间", "本地时间", "场地时间", "新疆时间", "西藏时间")
BEIJING_BASIS_HINTS = ("北京时间", "北京时", "国标时间", "CST")


@dataclass(frozen=True)
class VenueZone:
    """场地可辨别到的时区：关键词命中即采用。"""

    keywords: tuple[str, ...]
    iana: str
    offset_hours: float
    label: str

    def tzinfo(self):
        """优先使用系统/IANA 时区库（可处理夏令时），缺失时退回固定偏移。"""
        try:
            return ZoneInfo(self.iana)
        except Exception:
            return timezone(timedelta(hours=self.offset_hours))

    def offset_text(self, on: datetime | None = None) -> str:
        tz = self.tzinfo()
        ref = on or datetime(2026, 1, 1, tzinfo=timezone.utc)
        off = ref.astimezone(tz).utcoffset() or timedelta(0)
        total = int(off.total_seconds())
        sign = "+" if total >= 0 else "-"
        total = abs(total)
        return f"{sign}{total // 3600:02d}:{(total % 3600) // 60:02d}"


# 顺序敏感：特殊时区（新疆/西藏/港澳台/境外）必须排在全国通用 +8 城市之前，
# 避免「连云港」这类含「港」的地名误命中（这里不使用单字关键词）。
VENUE_ZONES: list[VenueZone] = [
    VenueZone(
        ("乌鲁木齐", "乌市", "新疆", "喀什", "喀什噶尔", "伊宁", "伊犁", "阿克苏",
         "和田", "吐鲁番", "哈密", "克拉玛依", "石河子", "阿勒泰", "库尔勒",
         "巴音郭楞", "昌吉", "博尔塔拉", "克孜勒苏", "博乐", "大巴扎",
         "乌鲁木齐大剧院", "新疆大剧院"),
        "Asia/Urumqi", 6, "新疆场地当地时间（UTC+06:00）",
    ),
    VenueZone(
        ("拉萨", "日喀则", "林芝", "昌都", "山南", "那曲", "阿里地区", "西藏",
         "布达拉宫", "大昭寺", "拉萨大剧院"),
        "Asia/Urumqi", 6, "西藏场地当地时间（UTC+06:00）",
    ),
    VenueZone(("香港", "香港文化中心", "红磡", "维多利亚港", "香港小巨蛋", "港珠澳"),
              "Asia/Hong_Kong", 8, "香港时间（UTC+08:00）"),
    VenueZone(("澳门", "澳门文化中心", "大三巴"), "Asia/Macau", 8, "澳门时间（UTC+08:00）"),
    VenueZone(("台北", "台湾", "高雄", "台中", "台南", "台北小巨蛋", "中正纪念堂"),
              "Asia/Taipei", 8, "台北时间（UTC+08:00）"),
    VenueZone(("东京", "大阪", "京都", "横滨", "名古屋", "札幌", "冲绳", "日本",
               "东京国立剧场", "东京巨蛋"),
              "Asia/Tokyo", 9, "日本时间（UTC+09:00）"),
    VenueZone(("首尔", "釜山", "仁川", "韩国", "韩国文化"), "Asia/Seoul", 9, "韩国时间（UTC+09:00）"),
    VenueZone(("曼谷", "清迈", "普吉", "泰国"), "Asia/Bangkok", 7, "泰国时间（UTC+07:00）"),
    VenueZone(("新加坡", "狮城", "滨海湾"), "Asia/Singapore", 8, "新加坡时间（UTC+08:00）"),
    VenueZone(("吉隆坡", "马来西亚", "槟城"), "Asia/Kuala_Lumpur", 8, "马来西亚时间（UTC+08:00）"),
    VenueZone(("河内", "胡志明", "越南", "岘港"), "Asia/Ho_Chi_Minh", 7, "越南时间（UTC+07:00）"),
    VenueZone(("雅加达", "印尼", "印度尼西亚", "巴厘岛"), "Asia/Jakarta", 7, "印尼西部时间（UTC+07:00）"),
    VenueZone(("悉尼", "墨尔本", "布里斯班", "澳大利亚", "澳洲"),
              "Australia/Sydney", 10, "澳大利亚东部时间（UTC+10:00）"),
    VenueZone(("伦敦", "英国", "大英博物馆"), "Europe/London", 0, "伦敦时间（UTC+00:00）"),
    VenueZone(("巴黎", "里昂", "法国", "卢浮宫"), "Europe/Paris", 1, "巴黎时间（UTC+01:00）"),
    VenueZone(("柏林", "慕尼黑", "德国"), "Europe/Berlin", 1, "柏林时间（UTC+01:00）"),
    VenueZone(("罗马", "米兰", "意大利"), "Europe/Rome", 1, "罗马时间（UTC+01:00）"),
    VenueZone(("马德里", "巴塞罗那", "西班牙"), "Europe/Madrid", 1, "马德里时间（UTC+01:00）"),
    VenueZone(("莫斯科", "俄罗斯"), "Europe/Moscow", 3, "莫斯科时间（UTC+03:00）"),
    VenueZone(("纽约", "华盛顿", "波士顿", "费城", "美国东部", "曼哈顿", "百老汇"),
              "America/New_York", -5, "美国东部时间（UTC-05:00）"),
    VenueZone(("洛杉矶", "旧金山", "圣何塞", "西雅图", "美国西部", "好莱坞"),
              "America/Los_Angeles", -8, "美国西部时间（UTC-08:00）"),
    VenueZone(("多伦多", "温哥华", "蒙特利尔", "加拿大"),
              "America/Toronto", -5, "多伦多时间（UTC-05:00）"),
    # ---- 中国大陆通用城市与省份（北京时间 UTC+8），含常见场馆名 ----
    VenueZone(
        ("北京", "国家大剧院", "人民大会堂", "故宫", "天坛", "鸟巢", "水立方",
         "国家体育场", "中国国家博物馆", "北京展览馆", "首都体育馆", "长安大戏院",
         "上海", "上海大剧院", "上海博物馆", "外滩", "世博", "梅赛德斯奔驰文化中心",
         "天津", "天津大剧院", "五大道", "广州", "广州大剧院", "长隆", "深圳",
         "深圳大剧院", "世界之窗", "市民中心", "成都", "成都大剧院", "宽窄巷子",
         "锦里", "四川大剧院", "西安", "西安大剧院", "大雁塔", "大唐不夜城",
         "兵马俑", "陕西大剧院", "杭州", "杭州大剧院", "西湖", "南京", "南京大剧院",
         "夫子庙", "中山陵", "苏州", "苏州大剧院", "苏州博物馆", "拙政园", "平江路",
         "武汉", "武汉大剧院", "黄鹤楼", "长沙", "长沙大剧院", "橘子洲", "郑州",
         "河南艺术中心", "济南", "山东大剧院", "青岛", "青岛大剧院", "栈桥",
         "大连", "大连大剧院", "沈阳", "沈阳大剧院", "哈尔滨", "哈尔滨大剧院",
         "冰雪大世界", "长春", "长春大剧院", "昆明", "云南大剧院", "滇池", "贵阳",
         "贵州大剧院", "南宁", "广西文化艺术中心", "海口", "海南大剧院", "三亚",
         "福州", "福建大剧院", "厦门", "厦门大剧院", "鼓浪屿", "南昌", "江西大剧院",
         "合肥", "安徽大剧院", "太原", "山西大剧院", "石家庄", "河北大剧院", "兰州",
         "甘肃大剧院", "西宁", "青海大剧院", "银川", "宁夏大剧院", "呼和浩特",
         "内蒙古大剧院", "宁波", "无锡", "佛山", "东莞", "珠海", "中山", "温州",
         "江苏", "浙江", "广东", "山东", "河南", "四川", "湖北", "湖南", "福建",
         "安徽", "江西", "辽宁", "吉林", "黑龙江", "河北", "山西", "陕西", "甘肃",
         "青海", "云南", "贵州", "海南", "广西", "内蒙古", "宁夏", "重庆"),
        "Asia/Shanghai", 8, "北京时间（UTC+08:00）",
    ),
]


def resolve_venue_zone(venue_text: str | None) -> VenueZone | None:
    """按举办地文本辨别场地时区；辨别不出返回 None（进入待补）。"""
    if not venue_text:
        return None
    text = str(venue_text)
    for zone in VENUE_ZONES:
        for keyword in zone.keywords:
            if keyword and keyword in text:
                return zone
    return None


# ---- 日期提取 ----
_FULL_DATE_RE = re.compile(
    r"(?P<y>20\d{2})\s*[年/\-.]\s*(?P<m>\d{1,2})\s*[月/\-.]\s*(?P<d>\d{1,2})\s*[日号]?"
)
_BARE_DATE_RE = re.compile(r"(?P<m>\d{1,2})\s*月\s*(?P<d>\d{1,2})\s*[日号]")
_WEEKDAY_RE = re.compile(r"(?:周|星期|礼拜)\s*(?P<w>[一二三四五六日天])")
_CROSS_MIDNIGHT_RE = re.compile(r"次日|第二天|翌日|明日|隔天|凌晨|后半夜")
_DURATION_RE = re.compile(r"时长\s*(?:约)?\s*(?P<h>\d{1,2})\s*小时(?:\s*(?P<m>\d{1,2})\s*分(?:钟)?)?")

# 时钟 token：必须带明确时间标记（: / 点 / 时），避免把日期里的数字误当时间。
_CLOCK_RE = re.compile(
    r"(?P<period>凌晨|清晨|清早|早上|早晨|上午|中午|下午|傍晚|晚上|晚间|夜里|夜晚|夜间)?"
    r"\s*(?P<hour>\d{1,2})\s*"
    r"(?:[:：]\s*(?P<colon_min>\d{1,2})"
    r"|[点时]\s*(?:(?P<dian_min>\d{1,2})\s*分(?:钟)?|(?P<dian_half>半))?"
    r"|(?P<bare_half>半))?"
)
_RANGE_SEP_RE = re.compile(r"\s*(?:-{1,2}|–|—|～|~|至|到|－|—)\s*")
_ALL_DAY_RE = re.compile(r"全天|整日|一整天|当天全日|全日")


@dataclass
class ClockToken:
    hour: int
    minute: int
    pos: int
    raw: str
    period: str | None = None

    @property
    def minutes(self) -> int:
        return self.hour * 60 + self.minute


@dataclass
class ParsedSchedule:
    """自由文本迁移解析结果。"""

    raw_text: str
    venue_text: str | None = None
    venue_zone: VenueZone | None = None
    venue_source: str = "举办地点"  # 举办地点 / 时间文本内联
    day: date | None = None
    weekday_label: str | None = None
    weekday_mismatch: bool = False
    clocks: list[ClockToken] = field(default_factory=list)
    start_local: datetime | None = None
    end_local: datetime | None = None
    crosses_midnight: bool = False
    all_day: bool = False
    duration_minutes: int | None = None
    time_basis_hint: str | None = None
    reasons: list[dict[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def recognizable(self) -> bool:
        return self.start_local is not None and self.end_local is not None and self.venue_zone is not None

    def add_reason(self, code: str, message: str) -> None:
        if not any(r["code"] == code for r in self.reasons):
            self.reasons.append({"code": code, "message": message})

    def occupied_dates(self) -> list[str]:
        if self.start_local is None or self.end_local is None:
            return []
        days: list[str] = []
        cur = self.start_local.date()
        end_day = self.end_local.date()
        while cur <= end_day:
            days.append(cur.isoformat())
            cur += timedelta(days=1)
        return days

    def session_dict(self) -> dict[str, Any]:
        """输出新格式时段：场地时区 + 起止时刻（本地偏移与 UTC 双写）。"""
        if not self.recognizable or self.venue_zone is None:
            return {}
        assert self.start_local is not None and self.end_local is not None
        zone = self.venue_zone.tzinfo()
        start = self.start_local.replace(tzinfo=zone) if self.start_local.tzinfo is None else self.start_local
        end = self.end_local.replace(tzinfo=zone) if self.end_local.tzinfo is None else self.end_local
        return {
            "format": "festival-session/v2",
            "raw_text": self.raw_text,
            "venue": self.venue_text or "",
            "venue_tz": self.venue_zone.iana,
            "venue_tz_label": self.venue_zone.label,
            "utc_offset": self.venue_zone.offset_text(start),
            "time_basis": "venue_local",
            "time_basis_hint": self.time_basis_hint or "按举办地当地时间解释",
            "start_local": start.isoformat(timespec="seconds"),
            "end_local": end.isoformat(timespec="seconds"),
            "start_utc": start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "end_utc": end.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "start_date": start.date().isoformat(),
            "end_date": end.date().isoformat(),
            "weekday_start": WEEKDAY_LABEL[start.weekday()],
            "crosses_midnight": self.crosses_midnight,
            "all_day": self.all_day,
            "duration_minutes": self.duration_minutes,
            "occupied_dates": self.occupied_dates(),
            "weekday_mismatch": self.weekday_mismatch,
            "warnings": list(self.warnings),
        }


def _adjust_hour(hour: int, minute: int, period: str | None) -> tuple[int, int]:
    h = hour
    if period in ("下午", "傍晚", "晚上", "晚间", "夜里", "夜晚", "夜间") and h < 12:
        h += 12
    elif period == "中午" and h < 12:
        h += 12
    elif period == "凌晨" and h == 12:
        h = 0
    if h > 23 or minute > 59:
        raise ValueError(f"非法时钟时刻：{hour}:{minute} {period or ''}")
    return h, minute


def _extract_date(text: str, now: datetime | None) -> tuple[date | None, int, int, str | None]:
    """返回 (日期, 日期片段起点, 日期片段终点, 星期原文)。"""
    wm = _WEEKDAY_RE.search(text)
    weekday = wm.group("w") if wm else None
    m = _FULL_DATE_RE.search(text)
    if m:
        y, mo, d = int(m.group("y")), int(m.group("m")), int(m.group("d"))
        try:
            return date(y, mo, d), m.start(), m.end(), weekday
        except ValueError:
            pass
    m = _BARE_DATE_RE.search(text)
    if m:
        year = (now or datetime.now()).year
        mo, d = int(m.group("m")), int(m.group("d"))
        try:
            return date(year, mo, d), m.start(), m.end(), weekday
        except ValueError:
            pass
    return None, -1, -1, weekday


def _extract_clocks(masked_text: str) -> list[ClockToken]:
    tokens: list[ClockToken] = []
    for m in _CLOCK_RE.finditer(masked_text):
        hour = int(m.group("hour"))
        minute = 0
        marker = False
        if m.group("colon_min") is not None:
            minute = int(m.group("colon_min"))
            marker = True
        elif m.group("dian_min") is not None:
            minute = int(m.group("dian_min"))
            marker = True
        elif m.group("dian_half") or m.group("bare_half"):
            minute = 30
            marker = True
        elif re.search(r"[点时]", m.group(0)):
            marker = True
        if not marker:
            continue
        try:
            h, mi = _adjust_hour(hour, minute, m.group("period"))
        except ValueError:
            continue
        tokens.append(ClockToken(hour=h, minute=mi, pos=m.start(), raw=m.group(0).strip(),
                                  period=m.group("period")))
    # 去重（同一位置可能因正则重叠）并按位置排序
    seen: set[tuple[int, int]] = set()
    unique = []
    for tok in sorted(tokens, key=lambda t: t.pos):
        key = (tok.pos, tok.minutes)
        if key in seen:
            continue
        seen.add(key)
        unique.append(tok)
    return unique


def _pick_range_pair(text: str, clocks: list[ClockToken]) -> tuple[ClockToken, ClockToken] | None:
    """在时钟 token 之间寻找带范围分隔符的起止对。"""
    best: tuple[ClockToken, ClockToken, int] | None = None
    for sep in _RANGE_SEP_RE.finditer(text):
        before = [c for c in clocks if c.pos <= sep.start()]
        after = [c for c in clocks if c.pos >= sep.end()]
        if not before or not after:
            continue
        start, end = before[-1], after[0]
        gap = (end.pos - start.pos)
        # 分隔符应紧贴两个时钟（允许中间有「次日/凌晨」等词）
        between = text[start.pos:end.pos]
        if len(re.sub(r"[\s:：点时分钟0-9\-–—~～至到次日第二天翌日明日隔天凌晨后半夜上午早上早晨清晨清早中午下午傍晚晚上晚间夜里夜晚夜间()（）]",
                      "", between)) > 6:
            continue
        score = sep.start()
        if best is None or gap < best[2]:
            best = (start, end, gap)
    if best is not None:
        return best[0], best[1]
    # 没有显式分隔符但恰好两个时钟：按先后作为起止（如「10月3日 20:00 00:30」）
    if len(clocks) >= 2:
        return clocks[0], clocks[1]
    return None


def parse_legacy_schedule(
    text: str | None,
    venue_text: str | None = None,
    *,
    now: datetime | None = None,
    reference_venue_text: str | None = None,
) -> ParsedSchedule:
    """解析一条旧版自由文本时间记录。

    ``venue_text`` 为节庆记录的「举办地点」；若无法辨别，会再尝试在时间
    文本本身中寻找场地关键词（部分旧记录把地点写在时间串里）。
    """
    raw = (text or "").strip()
    result = ParsedSchedule(raw_text=raw, venue_text=(venue_text or "").strip() or None)

    # 时间基准提示
    for hint in LOCAL_BASIS_HINTS:
        if hint in raw:
            result.time_basis_hint = hint
            break
    if result.time_basis_hint is None:
        for hint in BEIJING_BASIS_HINTS:
            if hint in raw:
                result.time_basis_hint = hint
                break

    # 场地时区：先看举办地点，再看时间文本内联地点
    zone = resolve_venue_zone(venue_text)
    venue_source = "举办地点"
    if zone is None and raw:
        zone = resolve_venue_zone(raw)
        if zone is not None:
            venue_source = "时间文本内联"
            result.venue_text = raw
    result.venue_zone = zone
    result.venue_source = venue_source
    if zone is None:
        result.add_reason("venue_unresolved",
                          f"举办地点「{venue_text or '空'}」无法辨别场地时区，需补充场地或城市")

    if not raw:
        result.add_reason("empty_time", "时间安排为空，无法迁移")
        return result

    # 日期
    day, d_start, d_end, weekday_raw = _extract_date(raw, now)
    result.day = day
    if weekday_raw:
        idx = WEEKDAY_CN.get(weekday_raw)
        if idx is not None:
            result.weekday_label = WEEKDAY_LABEL[idx]
            if day is not None and day.weekday() != idx:
                result.weekday_mismatch = True
                result.warnings.append(
                    f"文本标注{result.weekday_label}与日期 {day.isoformat()} 实际星期不符")

    has_absolute_date = day is not None
    vague_hit = next((w for w in VAGUE_WORDS if w in raw), None)
    if not has_absolute_date:
        if any(w in raw for w in WEEKEND_ONLY_HINTS):
            result.add_reason("weekend_only",
                              "时间只写明「周末」而无具体日期，无法确定是哪一个周末，需补全日期")
        elif vague_hit:
            result.add_reason("missing_date",
                              f"时间文本含模糊表述「{vague_hit}」且缺少具体日期，需补全起止日期")
        else:
            result.add_reason("missing_date", "时间文本缺少可辨认的具体日期，需补全日期")

    # 遮罩日期片段后再提取时钟，避免日期数字被误判
    masked = raw
    if d_start >= 0 and d_end > d_start:
        masked = raw[:d_start] + " " * (d_end - d_start) + raw[d_end:]

    if _ALL_DAY_RE.search(raw) and has_absolute_date and zone is not None:
        result.all_day = True
        tz = zone.tzinfo()
        result.start_local = datetime(day.year, day.month, day.day, 0, 0, tzinfo=tz)  # type: ignore[union-attr]
        result.end_local = result.start_local + timedelta(days=1)
        result.crosses_midnight = True
        result.duration_minutes = 24 * 60
        if result.recognizable:
            return result
        # 场地缺失等原因仍记录，但时段不成立
        return result

    clocks = _extract_clocks(masked)
    result.clocks = clocks

    pair = _pick_range_pair(raw, clocks)
    explicit_cross = bool(_CROSS_MIDNIGHT_RE.search(raw))

    if pair is None:
        if clocks:
            start_tok = clocks[0]
            if has_absolute_date and zone is not None:
                tz = zone.tzinfo()
                start_dt = datetime(day.year, day.month, day.day, start_tok.hour, start_tok.minute,
                                     tzinfo=tz)  # type: ignore[union-attr]
                # 显式时长可推出结束时刻
                dur = _DURATION_RE.search(raw)
                if dur:
                    hours = int(dur.group("h"))
                    minutes = int(dur.group("m") or 0)
                    end_dt = start_dt + timedelta(hours=hours, minutes=minutes)
                    result.start_local = start_dt
                    result.end_local = end_dt
                    result.crosses_midnight = end_dt.date() > start_dt.date()
                    result.duration_minutes = hours * 60 + minutes
                    return result
                result.start_local = start_dt
                result.add_reason("missing_end",
                                  f"只辨认到开始时刻 {start_tok.raw}，缺少结束时刻，不能猜测时长")
            else:
                if has_absolute_date and zone is None:
                    result.add_reason("venue_unresolved", "日期可辨认但场地时区无法辨别")
        else:
            result.add_reason("missing_time", "时间文本缺少可辨认的起止时刻")
        return result

    start_tok, end_tok = pair
    if not has_absolute_date:
        # 日期缺失：即使有时刻也不能落点，保留原因
        if zone is not None:
            pass
        return result
    if zone is None:
        return result

    tz = zone.tzinfo()
    start_dt = datetime(day.year, day.month, day.day, start_tok.hour, start_tok.minute, tzinfo=tz)  # type: ignore[union-attr]
    end_day = day
    end_cross_by_clock = end_tok.minutes < start_tok.minutes
    if explicit_cross or end_cross_by_clock:
        end_day = day + timedelta(days=1)  # type: ignore[operator]
        result.crosses_midnight = True
    end_dt = datetime(end_day.year, end_day.month, end_day.day, end_tok.hour, end_tok.minute, tzinfo=tz)
    if end_dt <= start_dt and not result.crosses_midnight:
        # 形如 20:00-20:00 或结束不晚于开始且无跨午夜线索：不擅自顺延
        result.add_reason("bad_range", "结束时刻不晚于开始时刻且无跨午夜说明，需核对时段")
        return result

    result.start_local = start_dt
    result.end_local = end_dt
    result.duration_minutes = int((end_dt - start_dt).total_seconds() / 60)
    return result


# ---- 新格式时段（档期管理员经新版部署送出）的规范化 ----
def normalize_structured_slot(payload: dict[str, Any], venue_text: str | None = None) -> ParsedSchedule:
    """把新版部署提交的结构化时段规范化为 ParsedSchedule（复用同一输出格式）。"""
    raw = str(payload.get("raw_text") or payload.get("原文") or payload.get("时间安排") or "")
    venue = payload.get("venue") or payload.get("举办地点") or venue_text or ""
    zone = resolve_venue_zone(str(venue))
    tz_name = payload.get("venue_tz") or payload.get("tz") or payload.get("timezone") or (zone.iana if zone else None)
    offset_hours = payload.get("utc_offset") or payload.get("offset_hours")

    def _parse_iso(value: Any) -> datetime | None:
        if not value:
            return None
        s = str(value).strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            return None
        if dt.tzinfo is None:
            if tz_name:
                try:
                    dt = dt.replace(tzinfo=ZoneInfo(tz_name))
                except Exception:
                    if offset_hours is not None:
                        dt = dt.replace(tzinfo=timezone(timedelta(hours=float(offset_hours))))
                    elif zone is not None:
                        dt = dt.replace(tzinfo=zone.tzinfo())
            elif zone is not None:
                dt = dt.replace(tzinfo=zone.tzinfo())
        return dt

    start = _parse_iso(payload.get("start_local") or payload.get("start") or payload.get("start_iso"))
    end = _parse_iso(payload.get("end_local") or payload.get("end") or payload.get("end_iso"))
    if start is None:
        return parse_legacy_schedule(raw, venue)
    if zone is None and start.tzinfo is not None:
        # 结构化提交自带时区，仍登记为可核对的场地时区
        tz = start.tzinfo
        off = tz.utcoffset(start) or timedelta(0)
        zone = VenueZone((), str(tz.key) if hasattr(tz, "key") else "custom",
                         off.total_seconds() / 3600, f"提交时区 {tz}")
    parsed = ParsedSchedule(raw_text=raw or f"{start.isoformat()} ~ {end.isoformat() if end else ''}",
                             venue_text=str(venue or ""), venue_zone=zone,
                             start_local=start, end_local=end,
                             crosses_midnight=(end is not None and end.date() > start.date()))
    if end is None:
        parsed.add_reason("missing_end", "新格式时段缺少结束时刻")
    else:
        parsed.duration_minutes = int((end - start).total_seconds() / 60)
        parsed.day = start.date()
    return parsed


def cross_region_check(session: dict[str, Any], viewer_tz: str = "Asia/Shanghai") -> dict[str, Any]:
    """生成跨地日期核对表：场地本地日期 vs 核对侧（默认北京）日期 vs UTC。"""
    start_utc = datetime.strptime(session["start_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    end_utc = datetime.strptime(session["end_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    try:
        viewer = ZoneInfo(viewer_tz)
    except Exception:
        viewer = timezone(timedelta(hours=8))
    bs, be = start_utc.astimezone(viewer), end_utc.astimezone(viewer)

    def _dates(s: datetime, e: datetime) -> list[str]:
        out, cur = [], s.date()
        while cur <= e.date():
            out.append(cur.isoformat())
            cur += timedelta(days=1)
        return out

    venue_dates = list(session.get("occupied_dates") or _dates(
        datetime.fromisoformat(session["start_local"]), datetime.fromisoformat(session["end_local"])))
    viewer_dates = _dates(bs, be)
    return {
        "viewer_tz": viewer_tz,
        "venue_tz": session.get("venue_tz"),
        "utc_start": session["start_utc"],
        "utc_end": session["end_utc"],
        "venue_start_local": session.get("start_local"),
        "venue_end_local": session.get("end_local"),
        "venue_dates": venue_dates,
        "viewer_start_local": bs.isoformat(timespec="minutes"),
        "viewer_end_local": be.isoformat(timespec="minutes"),
        "viewer_dates": viewer_dates,
        "crosses_midnight_venue": bool(session.get("crosses_midnight")),
        "date_set_diff": {
            "only_venue": sorted(set(venue_dates) - set(viewer_dates)),
            "only_viewer": sorted(set(viewer_dates) - set(venue_dates)),
        },
        "note": (
            f"场地侧占用 {('、'.join(venue_dates))}；{viewer_tz} 侧占用 {('、'.join(viewer_dates))}。"
            + ("跨午夜，结束日为次日，核对跨地日期时须同时占用首尾两天。"
               if session.get("crosses_midnight") else "起止在同一场地日期内。")
        ),
    }


def interval_fingerprint(session: dict[str, Any]) -> tuple[str, str]:
    """以 UTC 起止作为同一时段的指纹（用于并行提交去重到一个生效时段）。"""
    return session.get("start_utc", ""), session.get("end_utc", "")


def intervals_overlap(a: dict[str, Any], b: dict[str, Any]) -> bool:
    try:
        as_ = datetime.strptime(a["start_utc"], "%Y-%m-%dT%H:%M:%SZ")
        ae = datetime.strptime(a["end_utc"], "%Y-%m-%dT%H:%M:%SZ")
        bs = datetime.strptime(b["start_utc"], "%Y-%m-%dT%H:%M:%SZ")
        be = datetime.strptime(b["end_utc"], "%Y-%m-%dT%H:%M:%SZ")
    except (KeyError, ValueError):
        return False
    return as_ < be and bs < ae
