#!/usr/bin/env python3
"""주식 지표 모니터 (공부용). 실행: python3 stock_monitor.py  (종료: Ctrl+C)
주문 기능은 없습니다. 가격은 Yahoo Finance의 비공식 주소에서 일봉을 받아옵니다."""
import json
import math
import random
import re
import statistics as st
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 8766
COST = 0.0025          # 왕복 수수료+세금 가정 (0.25%)
LEADER = "^SOX"        # 9번: 필라델피아 반도체지수
cache = {}


def fetch(symbol, span="5y"):
    key = (symbol, span)
    if key in cache and time.time() - cache[key][0] < 600:
        return cache[key][1]
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
           + urllib.parse.quote(symbol) + f"?range={span}&interval=1d")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as res:
        r = json.load(res)["chart"]["result"][0]
    q, offset = r["indicators"]["quote"][0], r["meta"].get("gmtoffset", 0)
    rows = []
    for t, h, l, c, v in zip(r["timestamp"], q["high"], q["low"], q["close"], q["volume"]):
        if None not in (h, l, c, v):
            day = time.strftime("%Y-%m-%d", time.gmtime(t + offset))
            rows.append((day, h, l, c, v))
    cache[key] = (time.time(), rows)
    return rows


# 인기 순위를 매길 후보 (주요 대형주). 원하는 종목으로 바꿔도 됩니다.
UNIVERSE = {
    "kr": {"005930.KS": "삼성전자", "000660.KS": "SK하이닉스", "373220.KS": "LG에너지솔루션",
           "207940.KS": "삼성바이오로직스", "005380.KS": "현대차", "000270.KS": "기아",
           "068270.KS": "셀트리온", "035420.KS": "NAVER", "035720.KS": "카카오",
           "105560.KS": "KB금융", "055550.KS": "신한지주", "005490.KS": "POSCO홀딩스",
           "006400.KS": "삼성SDI", "051910.KS": "LG화학", "012450.KS": "한화에어로스페이스",
           "034020.KS": "두산에너빌리티", "329180.KS": "HD현대중공업", "042660.KS": "한화오션",
           "086520.KQ": "에코프로", "247540.KQ": "에코프로비엠"},
    "us": {s: s for s in ("NVDA AAPL MSFT AMZN GOOGL META TSLA AVGO AMD PLTR "
                          "MU INTC NFLX COIN ORCL SMCI MSTR TSM QCOM UBER").split()},
}


def top5(market):
    """후보 중 가장 최근 거래일의 거래대금(종가×거래량)이 큰 5개"""
    names = UNIVERSE[market]

    def one(symbol):
        try:
            rows = fetch(symbol, "1mo")
            day, _, _, close, vol = rows[-1]
            return {"symbol": symbol, "name": names[symbol], "day": day, "value": close * vol,
                    "change": close / rows[-2][3] - 1}
        except Exception:
            return None

    with ThreadPoolExecutor(8) as pool:
        found = [x for x in pool.map(one, names) if x]
    if not found:
        raise ValueError("시세를 하나도 받지 못했습니다")
    return {"items": sorted(found, key=lambda x: -x["value"])[:5],
            "got": len(found), "total": len(names)}


def returns(close):
    return [close[i] / close[i - 1] - 1 for i in range(1, len(close))]


def pct(x, n=1):
    return f"{x * 100:.{n}f}%"


def benford(vol):
    digits = [int(str(int(v))[0]) for v in vol if v >= 1]
    n = len(digits)
    chi = sum((digits.count(d) - n * math.log10(1 + 1 / d)) ** 2 / (n * math.log10(1 + 1 / d))
              for d in range(1, 10))
    return (f"χ² {chi:.1f}", [f"첫 자리 1의 비율 {pct(digits.count(1) / n)} (이론 30.1%)",
            "15.5를 " + ("넘음: 분포가 다름" if chi > 15.5 else "넘지 않음"),
            "일별 거래량 기준. 벗어나도 조작의 증거는 아닙니다."])


def signals(close, vol, i):
    """i일 종가까지의 정보만 써서 다음 날 상승(1)/하락(0)을 고르는 단순 규칙들"""
    up = close[i] > close[i - 1]
    spike = vol[i] > st.mean(vol[i - 20:i])
    return {"20일 추세": int(close[i] > close[i - 20]),
            "하루 되돌림": int(not up),
            "5/20일 평균": int(st.mean(close[i - 4:i + 1]) > st.mean(close[i - 19:i + 1])),
            "거래량 동반": int(up if spike else not up)}


def experts(close, vol):
    last = len(close) - 1
    hits = {}
    for i in range(last - 60, last):
        for k, s in signals(close, vol, i).items():
            hits[k] = hits.get(k, 0) + (s == int(close[i + 1] > close[i]))
    top = sorted(hits, key=hits.get, reverse=True)[:2]
    w = [math.exp(10 * hits[k] / 60) for k in top]
    now = signals(close, vol, last)
    blend = sum(wi * now[k] for wi, k in zip(w, top)) / sum(w)
    lines = [f"{k}: 비중 {pct(wi / sum(w), 0)}, 최근 60일 적중 {pct(hits[k] / 60, 0)}, "
             f"지금 {'상승' if now[k] else '하락'}" for wi, k in zip(w, top)]
    verdict = "상승" if blend > 0.999 else "하락" if blend < 0.001 else "의견 엇갈림"
    return f"지금: {verdict}", lines + ["간이 버전. 적중률이 50% 근처면 동전 던지기와 비슷합니다."]


def barrier(high, low, close):
    r = returns(close)
    up = down = out = 0
    results = []
    for i in range(20, len(close) - 5):
        s = st.pstdev(r[i - 20:i])
        top, bottom = close[i] * (1 + 1.5 * s), close[i] * (1 - s)
        for j in range(i + 1, i + 6):
            if low[j] <= bottom:      # 같은 날 둘 다 닿으면 손절로 봅니다
                down += 1
                results.append(-s - COST)
                break
            if high[j] >= top:
                up += 1
                results.append(1.5 * s - COST)
                break
        else:
            out += 1
            results.append(close[i + 5] / close[i] - 1 - COST)
    n = len(results)
    return (f"평균 {pct(st.mean(results), 2)}", [
        f"목표 {pct(up / n)} · 손절 {pct(down / n)} · 만료 {pct(out / n)}",
        "+1.5σ / −1σ / 5일, 만료 손익과 비용 0.25% 포함",
        "과거에 매일 샀다고 가정한 값입니다. 갭 하락은 반영이 부족합니다."])


def curves(close, vol):
    data = [(close[i] / close[i - 5] - 1, close[i + 1] / close[i] - 1)
            for i in range(20, len(close) - 1)]
    data.sort()
    k = len(data) // 5
    lines = []
    for b in range(5):
        part = data[b * k:(b + 1) * k if b < 4 else len(data)]
        lines.append(f"최근 5일 {pct(part[0][0])} ~ {pct(part[-1][0])} → 다음 날 평균 "
                     f"{pct(st.mean(p[1] for p in part), 2)}")
    return "반응 곡선", lines + ["KAN이 아니라 구간 평균으로 대신한 것입니다."]


def thompson(close):
    rules = {"추세 추종": lambda i: close[i] > close[i - 20],
             "역추세": lambda i: close[i] < close[i - 1],
             "항상 보유": lambda i: True}
    post = {}
    for name, rule in rules.items():
        res = [close[i + 1] > close[i] for i in range(len(close) - 251, len(close) - 1) if rule(i)]
        post[name] = (1 + sum(res), 1 + len(res) - sum(res))
    rng = random.Random(0)
    best = dict.fromkeys(rules, 0)
    for _ in range(5000):
        draw = {k: rng.betavariate(*v) for k, v in post.items()}
        best[max(draw, key=draw.get)] += 1
    lead = max(best, key=best.get)
    lines = [f"{k}: 승률 {pct(a / (a + b))}, 1등일 확률 {pct(best[k] / 5000, 0)}"
             for k, (a, b) in post.items()]
    return lead, lines + ["최근 250일. 승률만 보며 손익 크기는 보지 않습니다."]


def boosting(close, vol):
    X, y = [], []
    r = returns(close)
    for i in range(20, len(close) - 1):
        X.append([r[i - 1], close[i] / close[i - 5] - 1, close[i] / close[i - 20] - 1,
                  vol[i] / (st.mean(vol[i - 20:i]) or 1), st.pstdev(r[i - 20:i])])
        y.append(close[i + 1] / close[i] - 1)
    cut = int(len(y) * 0.7)
    base = st.mean(y[:cut])
    pred = [base] * len(y)
    cuts = [sorted(row[f] for row in X[:cut])[cut * q // 10] for f in range(5) for q in range(1, 10)]
    for _ in range(40):
        res = [y[i] - pred[i] for i in range(cut)]
        best = None
        for n, t in enumerate(cuts):
            f = n // 9
            left = [res[i] for i in range(cut) if X[i][f] <= t]
            right = [res[i] for i in range(cut) if X[i][f] > t]
            if len(left) < 20 or len(right) < 20:
                continue
            gain = sum(left) ** 2 / len(left) + sum(right) ** 2 / len(right)
            if best is None or gain > best[0]:
                best = (gain, f, t, st.mean(left), st.mean(right))
        if best is None:
            break
        _, f, t, a, b = best
        pred = [p + 0.05 * (a if row[f] <= t else b) for p, row in zip(pred, X)]
    test = range(cut, len(y))
    r2 = 1 - sum((y[i] - pred[i]) ** 2 for i in test) / sum((y[i] - base) ** 2 for i in test)
    hit = sum((pred[i] > 0) == (y[i] > 0) for i in test) / len(test)
    return (f"시험 R² {r2:.3f}", [f"처음 보는 기간의 방향 적중 {pct(hit)}",
            f"그 기간에 실제 오른 날 {pct(sum(y[i] > 0 for i in test) / len(test))}",
            "R²가 0 이하면 평균으로 찍는 것보다 낫지 않습니다."])


def markov(close):
    r = returns(close)
    s = st.pstdev(r)
    states = [0 if x > 0.5 * s else 2 if x < -0.5 * s else 1 for x in r]
    counts = [[1] * 3 for _ in range(3)]
    for a, b in zip(states, states[1:]):
        counts[a][b] += 1
    P = [[c / sum(row) for c in row] for row in counts]
    # 고유값 하나는 1이므로, 나머지 둘은 2차식으로 구합니다.
    (a, b, c), (d, e, f), (g, h, i) = P
    det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
    tr = a + e + i - 1
    disc = tr * tr - 4 * det
    lam = max(abs(tr + math.sqrt(disc)), abs(tr - math.sqrt(disc))) / 2 if disc >= 0 else math.sqrt(det)
    half = math.log(0.5) / math.log(lam) if 0 < lam < 1 else 0
    now = P[states[-1]]
    names = ["상승", "횡보", "하락"]
    return (f"지금: {names[states[-1]]}", [
        "다음 날 확률 " + " · ".join(f"{n} {pct(p, 0)}" for n, p in zip(names, now)),
        f"λ₂ {lam:.2f}, 정보 반감기 {half:.1f}일"])


def spillover(rows, lead):
    lr = [(lead[i][0], abs(lead[i][3] / lead[i - 1][3] - 1)) for i in range(1, len(lead))]
    pairs, j = [], 0
    for i in range(1, len(rows)):
        while j + 1 < len(lr) and lr[j + 1][0] < rows[i][0]:
            j += 1
        if lr[j][0] < rows[i][0]:
            pairs.append((lr[j][1], abs(rows[i][3] / rows[i - 1][3] - 1)))
    pairs = pairs[-250:]
    corr = st.correlation([p[0] for p in pairs], [p[1] for p in pairs])
    return (f"상관 {corr:.2f}", [f"전날 필라델피아 반도체지수 변동폭 {pct(lr[-1][1], 2)} ({lr[-1][0]})",
            "그 변동폭과 이 종목의 다음 거래일 변동폭의 관계 (최근 250일)",
            "간이 버전이며, 원인이라는 뜻은 아닙니다."])


def analyze(symbol):
    rows = fetch(symbol)
    if len(rows) < 400:
        raise ValueError("데이터가 부족합니다")
    _, high, low, close, vol = map(list, zip(*rows))
    none = lambda why: ("계산 안 함", [why])
    jobs = [("1. 벤포드", lambda: benford(vol[-500:])),
            ("2. 전문가 혼합", lambda: experts(close, vol)),
            ("3. 삼중 장벽", lambda: barrier(high, low, close)),
            ("4. 지표 반응 (KAN 대용)", lambda: curves(close, vol)),
            ("5. 내시 균형", lambda: none("다른 참가자들의 전략과 손익표가 필요해 가격만으로는 알 수 없습니다.")),
            ("6. 톰슨 샘플링", lambda: thompson(close)),
            ("7. 그래디언트 부스팅", lambda: boosting(close, vol)),
            ("8. 마르코프 연쇄", lambda: markov(close)),
            ("9. 변동성 전이", lambda: spillover(rows, fetch(LEADER))),
            ("10. 이징 모델", lambda: none("투자자끼리 주고받는 영향과 뉴스 자료가 필요해 가격만으로는 알 수 없습니다."))]
    cards = []
    for title, job in jobs:
        try:
            value, lines = job()
        except Exception as e:
            value, lines = "오류", [type(e).__name__]
        cards.append({"title": title, "value": value, "lines": lines})
    return {"symbol": symbol, "date": rows[-1][0], "close": close[-1],
            "change": close[-1] / close[-2] - 1, "cards": cards}


PAGE = """<!doctype html><html lang="ko"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>주식 지표 모니터</title>
<style>
body{margin:0;padding:24px;background:#0b0d10;color:#e8eaed;font:14px -apple-system,sans-serif}
header,main{max-width:900px;margin:0 auto 14px}
main{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(280px,1fr))}
section{background:#161a20;border-radius:12px;padding:16px}b{font-size:22px}
small,p{color:#9aa0a6}p{margin:6px 0 0}
button{cursor:pointer}#top button{margin:0 6px 6px 0}.on{border-color:#5b9dff!important}
input,button{font:inherit;padding:8px 12px;border-radius:8px;border:1px solid #333;background:#161a20;color:#fff}
</style>
<header><h2>주식 지표 모니터</h2>
<div><button data-m="kr">🇰🇷 한국 TOP 5</button> <button data-m="us">🇺🇸 미국 TOP 5</button></div>
<p id="note"></p><div id="top"></div><br>
<form id="f"><input id="s" value="005930.KS" size="14"> <button>보기</button></form>
<p>삼성전자 005930.KS · SK하이닉스 000660.KS · 코스닥은 .KQ · 미국은 NVDA처럼<br>
공부용 과거 통계이며 매매 신호가 아닙니다. 10분마다 새로 받습니다.<br>장중에는 오늘 값이 아직 확정되지 않은 상태로 계산됩니다.</p><h3 id="h"></h3></header><main id="m"></main>
<script>
const esc=x=>String(x).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
let n=0,timer;
async function load(){
 clearTimeout(timer);const my=++n;h.textContent='계산 중...';
 try{
  const d=await (await fetch('/data?s='+encodeURIComponent(s.value.trim().toUpperCase()))).json();
  if(my!==n)return;
  if(d.error){h.textContent=d.error;m.innerHTML=''}else{
   h.textContent=`${d.symbol}  ${d.close.toLocaleString()} (${(d.change*100).toFixed(2)}%)  ${d.date} 기준`;
   m.innerHTML=d.cards.map(c=>`<section><small>${esc(c.title)}</small><br><b>${esc(c.value)}</b>${c.lines.map(l=>`<p>${esc(l)}</p>`).join('')}</section>`).join('');
  }
 }catch(e){h.textContent='연결 끊김'}
 timer=setTimeout(load,600000);
}
f.onsubmit=e=>{e.preventDefault();mark();load()};
function mark(){for(const b of top5el.children)b.classList.toggle('on',b.dataset.s===s.value.trim().toUpperCase())}
const top5el=document.getElementById('top');let market='kr',rank=0;
async function ranking(first){
 const my=++rank;note.textContent='순위 확인 중...';
 try{
  const d=await (await fetch('/top?m='+market)).json();
  if(my!==rank)return;
  if(d.error){note.textContent=d.error;top5el.innerHTML='';return}
  note.textContent=`주요 ${d.total}개 종목 중 거래대금 상위 (${d.got}개 확인)`;
  top5el.innerHTML=d.items.map((x,i)=>`<button data-s="${esc(x.symbol)}">${i+1}. ${esc(x.name)} ${x.change>0?'+':''}${(x.change*100).toFixed(1)}%</button>`).join('');
  if(first){s.value=d.items[0].symbol;load()}
  mark();
 }catch(e){note.textContent='연결 끊김'}
}
top5el.onclick=e=>{const b=e.target.closest('button');if(b){s.value=b.dataset.s;mark();load()}};
for(const b of document.querySelectorAll('[data-m]'))b.onclick=()=>{market=b.dataset.m;ranking(true)};
load();ranking(false);setInterval(()=>ranking(false),600000);
</script></html>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.headers.get("Host") not in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
            return self.send_error(403)
        url = urllib.parse.urlparse(self.path)
        if url.path == "/":
            body, kind = PAGE.encode(), "text/html"
        elif url.path == "/top":
            market = urllib.parse.parse_qs(url.query).get("m", [""])[0]
            try:
                data = top5(market)
            except Exception as e:
                data = {"error": f"순위 가져오기 실패: {e}"}
            body, kind = json.dumps(data).encode(), "application/json"
        elif url.path == "/data":
            symbol = urllib.parse.parse_qs(url.query).get("s", [""])[0]
            try:
                if not re.fullmatch(r"[A-Z0-9.^-]{1,15}", symbol):
                    raise ValueError("종목 코드를 확인해 주세요")
                data = analyze(symbol)
            except Exception as e:
                data = {"error": f"가져오기 실패: {e}"}
            body, kind = json.dumps(data).encode(), "application/json"
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def main():
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    url = f"http://127.0.0.1:{PORT}"
    print("실행 중:", url, "(종료: Ctrl+C)")
    threading.Timer(0.5, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n종료합니다.")


if __name__ == "__main__":
    main()
