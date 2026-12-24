"""
예약 실행이 빠졌는지 살피고, 빠진 작업만 다시 돌리는 '지킴이'.

GitHub 예약 실행은 바쁠 때 늦거나 통째로 건너뛰어요(12/7 저녁처럼 예비 시각까지 전부).
이 스크립트는 마지막 거래일(코스피가 열린 날)을 pykrx 로 확인하고, 작업마다 결과 파일의 날짜가
그 거래일보다 오래됐으면 그 작업만 workflow_dispatch 로 다시 실행해요.

  연기금 데이터 업데이트      → data.json 의 date
  기간 누적·방향 전환 업데이트 → themes.json 의 date
  대차잔고 업데이트          → futures.json 의 date
  외국인 매크로 역풍 업데이트  → plan.json 마지막 답의 base_date (위 작업 결과를 쓰므로 맨 나중에)

이미 돌고 있거나 대기 중인 작업은 건드리지 않아요. 다시 돌린 게 있으면 텔레그램으로 한 줄 알려요.
필요한 것: KRX_ID / KRX_PW, GH_TOKEN(=GITHUB_TOKEN, actions: write), 선택 TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID
DRY_RUN=1 이면 무엇을 다시 돌릴지 출력만 해요.
"""
import json
import os
import subprocess
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
READY = (19, 30)          # 거래일 이 시각(한국시간) 이후에야 그날 결과가 있어야 해요
WAIT_UPSTREAM = 25 * 60   # 매크로 앞 작업들이 끝나기를 기다리는 최대 시간(초)

JOBS = [  # (워크플로 파일, 이름, 결과 날짜를 읽는 함수)
    ("daily_update.yml", "연기금", lambda: load("data.json").get("date")),
    ("history_update.yml", "테마·시장", lambda: full_day(load("themes.json"))),
    ("lending_update.yml", "대차·선물", lambda: load("futures.json").get("date")),
]
MACRO = ("macro_update.yml", "다음 거래일 답·저녁 요약",
         lambda: ((load("plan.json").get("plans") or [{}])[-1]).get("base_date"))


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def full_day(d):
    """장중(16시 전)에 만든 파일이면 그날 자료로 치지 않아요 → 전 거래일로 보고 다시 돌리게 해요."""
    date, upd = d.get("date"), d.get("updated") or ""
    if date and upd[:10].replace("-", "") == date and upd[11:16] < "16:00":
        return str(int(date) - 1)
    return date


def last_trading_day(now):
    """코스피가 열린 마지막 날(YYYYMMDD). KRX 로그인이 막히면 결과 파일 날짜로 대신 판단해요.
    (12/24 11:57 처럼 KRX 가 이상한 응답을 주면 pykrx 를 불러오는 순간 멈춰서, 지킴이 전체가 실패했어요.)"""
    try:
        return krx_last_trading_day(now)
    except Exception as e:                       # 로그인·조회 실패는 지킴이를 멈추지 않게
        print("KRX 확인 실패, 결과 파일 중 가장 최근 날짜로 대신 판단해요:", repr(e)[:200])
        dates = [d for d in (got() for _, _, got in JOBS) if d]
        return max(dates) if dates else None


def krx_last_trading_day(now):
    """코스피가 열린 마지막 날(YYYYMMDD). 오늘이 거래일이어도 READY 전이면 그 전 거래일."""
    from pykrx import stock
    end = now.strftime("%Y%m%d")
    start = (now - timedelta(days=14)).strftime("%Y%m%d")
    days = [d.strftime("%Y%m%d") for d in stock.get_index_ohlcv_by_date(start, end, "1001").index]
    if days and days[-1] == end and (now.hour, now.minute) < READY:
        days = days[:-1]
    return days[-1] if days else None


def gh(*args):
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=False)


def busy(wf):
    """그 워크플로가 지금 돌고 있거나 대기 중이면 True."""
    r = gh("run", "list", "-w", wf, "-L", "5", "--json", "status")
    try:
        return any(x["status"] in ("queued", "in_progress", "waiting", "pending") for x in json.loads(r.stdout or "[]"))
    except ValueError:
        return False


def dispatch(wf):
    if os.environ.get("DRY_RUN"):
        print("  (DRY_RUN) 다시 실행:", wf)
        return True
    r = gh("workflow", "run", wf, "--ref", "main")
    print("  다시 실행:", wf, "→", "성공" if r.returncode == 0 else r.stderr.strip())
    return r.returncode == 0


def notify(text):
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat or os.environ.get("DRY_RUN"):
        print("알림(보내지 않음):", text)
        return
    data = urllib.parse.urlencode({"chat_id": chat, "text": text}).encode()
    try:
        urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data=data, timeout=30)
    except Exception as e:                       # 알림 실패는 지킴이 결과에 영향 없음
        print("알림 실패:", e)


def main():
    now = datetime.now(KST)
    day = last_trading_day(now)
    print("마지막 거래일:", day, "| 지금", now.strftime("%m/%d %H:%M"))
    if not day:
        return
    rerun = []
    for wf, name, got in JOBS:
        d = got()
        stale = not d or d < day
        print(f"  {name}: {d} {'→ 빠짐' if stale else 'OK'}")
        if stale and not busy(wf) and dispatch(wf):
            rerun.append((wf, name))
    wf, name, got = MACRO
    d = got()
    stale = not d or d < day
    print(f"  {name}: {d} {'→ 빠짐' if stale else 'OK'}")
    if stale and not busy(wf):
        if rerun and not os.environ.get("DRY_RUN"):     # 앞 작업 결과가 있어야 하니 끝나길 기다려요
            time.sleep(30)
            t0 = time.time()
            while time.time() - t0 < WAIT_UPSTREAM and any(busy(w) for w, _ in rerun):
                time.sleep(60)
        if dispatch(wf):
            rerun.append((wf, name))
    if rerun:
        notify(f"🔧 예약 실행이 빠져서 자동으로 다시 돌렸어요 ({day[4:6]}/{day[6:]} 자료): " + ", ".join(n for _, n in rerun))
    else:
        print("빠진 작업 없음")


if __name__ == "__main__":
    main()
