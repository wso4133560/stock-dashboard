"""Regular cash-equity sessions at an ETF's recorded quote time.

Venue calendars describe scheduled hours. They do not track instrument halts
or distinguish individual auction phases and extended-hours sessions.
"""
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

try:
    from exchange_calendars import get_calendar
except ImportError:
    get_calendar = None


SHANGHAI = ZoneInfo('Asia/Shanghai')
VENUES = {
    '美国': 'XNYS', '香港': 'XHKG', '中国香港': 'XHKG', '日本': 'XTKS',
    '法国': 'XPAR', '德国': 'XETR', '巴西': 'BVMF',
}


def session_at(market: str | None, quote_time: str | None) -> str | None:
    """Classify a Shanghai (or explicitly offset) timestamp in the venue's local day."""
    venue = VENUES.get(market)
    if not venue or get_calendar is None or not isinstance(quote_time, str):
        return None
    if len(quote_time) < 16 or quote_time[10] not in (' ', 'T'):
        return None
    try:
        stamp = datetime.fromisoformat(quote_time)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=SHANGHAI)
        calendar = get_calendar(venue)
        local = stamp.astimezone(calendar.tz)
    except (ValueError, OverflowError):
        return None
    day = local.date()
    if not calendar.first_session.date() <= day <= calendar.last_session.date():
        return None
    try:
        hours = calendar.schedule.loc[day.isoformat()]
    except KeyError:
        return '休市日'
    if local < hours['open']:
        return '常规开盘前'
    if hours['break_start'] <= local < hours['break_end']:
        return '午间休市'
    close = hours['close']
    if venue == 'BVMF':
        # The packaged B3 calendar fixes the close at 18:00 year-round. B3
        # circulars 005/2026-PRE and 055/2026-VNC specify the seasonal close
        # including the closing call. Avoid extrapolating that timetable.
        # https://www.b3.com.br/en_us/solutions/platforms/puma-trading-system/for-members-and-traders/trading-hours/
        if day.year != 2026:
            return None
        if date(2026, 3, 9) <= day < date(2026, 11, 3):
            close = datetime.combine(day, time(17), tzinfo=calendar.tz)
    return '常规交易时段' if local < close else '常规收盘后'
