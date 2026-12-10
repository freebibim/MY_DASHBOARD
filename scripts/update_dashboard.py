import argparse
import datetime
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

KST = datetime.timezone(datetime.timedelta(hours=9))
DATA_FILE = "data.json"
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")

OWNED_GEAR_SUMMARY = (
    "텐트: 더스턴기어 엑스돔 1+ 솔리드, 빅아그네스 카퍼스퍼 HV UL2 롱, 니모 로시 3P, 백컨트리 280 쉘터 / "
    "배낭: 더스턴기어 카콰 55(L), 야마토미치 미니2, 엑스페드 100L / "
    "침구: 랩 뉴트리노 600 XL, 몽벨 다운허거 800 #5 롱, 니모 텐서 올시즌 롱와이드, 지라이트 솔 / "
    "의류: 아크테릭스 스쿼미시 L·감마 후디 L·감마 팬츠 34, 몽벨 스톰크루저·크리마그리드·다운팬츠 XL, 제로그램 알파 90, 브린제, 시에라디자인 뮤어 경량자켓 / "
    "신발: 몽벨 마운틴크루저 600(290), 호카 챌린저 GTX(290), 살로몬 센스라이드 4(290) / "
    "기타: 소토 윈드마스터, 에버뉴 900/400FD, 헬리녹스 체어원·체어제로, 컴퍼델 카본 스틱"
)


def now_kst():
    return datetime.datetime.now(KST)


def load_data():
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception as e:
            print(f"[WARN] 기존 {DATA_FILE} 읽기 실패, 새로 생성합니다: {e}")
    return {}


def save_data(data):
    clean = {}
    if isinstance(data.get("youtube"), list) and data["youtube"]:
        clean["youtube"] = data["youtube"][:14]
    if isinstance(data.get("deals"), dict) and data["deals"].get("items"):
        clean["deals"] = data["deals"]
    if isinstance(data.get("spots"), dict) and data["spots"].get("items"):
        clean["spots"] = data["spots"]
    if isinstance(data.get("news"), dict) and data["news"].get("items"):
        clean["news"] = data["news"]
    clean["updatedAt"] = now_kst().strftime("%Y-%m-%d %H:%M KST")

    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(clean, f, ensure_ascii=False, indent=2)
    print(f"[OK] {DATA_FILE} 저장 완료 (키: {list(clean.keys())})")


def extract_json(text):
    if not text:
        raise ValueError("빈 응답")
    cleaned = re.sub(r"^```(?:json)?\s*", "", text.strip(), flags=re.I)
    cleaned = re.sub(r"\s*```$", "", cleaned).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        return json.loads(cleaned[start : end + 1])
    raise ValueError("응답에서 유효한 JSON을 찾지 못했습니다.")


def call_gemini(prompt):
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY Secret이 설정되지 않았습니다.")

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{GEMINI_MODEL}:generateContent?key={urllib.parse.quote(api_key)}"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "tools": [{"google_search": {}}],
        "generationConfig": {"temperature": 0.4},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"Gemini API 오류 ({e.code}): {err_body[:400]}")

    candidates = body.get("candidates") or []
    if not candidates:
        raise RuntimeError(f"Gemini 응답 후보 없음: {str(body)[:300]}")
    parts = (candidates[0].get("content") or {}).get("parts") or []
    full_text = "\n".join(p.get("text", "") for p in parts if isinstance(p, dict))
    return extract_json(full_text)


def parse_iso_duration(iso_dur):
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso_dur or "")
    if not m:
        return "–", 0
    h = int(m.group(1) or 0)
    mi = int(m.group(2) or 0)
    s = int(m.group(3) or 0)
    total_sec = h * 3600 + mi * 60 + s
    dur_min = max(1, round(total_sec / 60)) if total_sec else 0
    if h:
        dur_str = f"{h}:{mi:02d}:{s:02d}"
    else:
        dur_str = f"{mi}:{s:02d}"
    return dur_str, dur_min


def verify_youtube_items(items):
    valid = []
    seen = set()
    for it in items:
        vid = str(it.get("vid", "")).strip()
        if "v=" in vid:
            vid = vid.split("v=")[-1].split("&")[0]
        elif "youtu.be/" in vid:
            vid = vid.split("youtu.be/")[-1].split("?")[0]
        if not re.match(r"^[A-Za-z0-9_-]{11}$", vid) or vid in seen:
            continue
        seen.add(vid)
        it["vid"] = vid
        valid.append(it)

    yt_key = os.environ.get("YOUTUBE_API_KEY", "").strip()
    if not yt_key or not valid:
        return valid

    ids = ",".join(it["vid"] for it in valid[:20])
    url = (
        f"https://www.googleapis.com/youtube/v3/videos"
        f"?part=snippet,contentDetails&id={ids}&key={urllib.parse.quote(yt_key)}"
    )
    try:
        with urllib.request.urlopen(url, timeout=30) as resp:
            info = json.loads(resp.read().decode("utf-8"))
        meta_map = {v["id"]: v for v in info.get("items", [])}
        enriched = []
        for it in valid:
            m = meta_map.get(it["vid"])
            if not m:
                continue
            sn = m.get("snippet", {})
            cd = m.get("contentDetails", {})
            dur_str, dur_min = parse_iso_duration(cd.get("duration", ""))
            if dur_min < 2:
                continue
            pub_raw = sn.get("publishedAt", "")[:10]
            pub_md = it.get("pub", "")
            if len(pub_raw) == 10:
                pub_md = f"{int(pub_raw[5:7])}/{int(pub_raw[8:10])}"
            it["title"] = sn.get("title") or it.get("title", "")
            it["channel"] = sn.get("channelTitle") or it.get("channel", "")
            it["dur"] = dur_str
            it["durMin"] = dur_min
            it["pub"] = pub_md
            enriched.append(it)
        return enriched if enriched else valid
    except Exception as e:
        print(f"[WARN] YouTube API 검증 건너뜀: {e}")
        return valid


def send_telegram(text):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id or not text:
        return
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": True,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20):
            print("[OK] 텔레그램 알림 발송 완료")
    except Exception as e:
        print(f"[WARN] 텔레그램 발송 실패: {e}")


def update_youtube(data):
    dt = now_kst()
    today = dt.strftime("%Y-%m-%d")
    weekdays = ["월", "화", "수", "목", "금", "토", "일"]
    label = f"{dt.month}/{dt.day} ({weekdays[dt.weekday()]})"

    recent_vids = []
    for b in data.get("youtube", [])[:14]:
        for it in b.get("items", []):
            if it.get("vid"):
                recent_vids.append(it["vid"])

    prompt = f"""오늘({today}, 한국시간) 출근길에 화면 없이 오디오 위주로 듣기 좋은 한국어 유튜브 영상 10편을 Google 검색으로 찾아 아래 JSON 형식만으로 응답해.
반드시 실제로 존재하는 YouTube 영상의 11자리 영상 ID(vid)만 사용해.

[카테고리 구성 - 총 10편, 각 분야 최소 1편]
- outdoor (2~3편): 솔로 경량·동계 백패킹, 몽벨·아크테릭스·파타고니아·니모·더스턴기어 장비 이야기, 국내 산행
- tech (2편): 최신 AI·테크·가전·EV 해설
- science (1~2편): 물리·우주·공학·생활 과학 해설
- human (1편): 인문학·역사 해설
- sports (1편): K리그(울산 HD)·축구 전술, 골프 장비·투어 토크, 러닝·수영
- talk (1편): 화면 없이 듣기 좋은 가벼운 토크·팟캐스트
- news (1편): 정치 편향 없는 사실 위주 글로벌 시사·경제 해설

[필수 제외 기준]
- 쇼츠(1분 이하), 라이브 대기, 음악, ASMR, 게임 플레이 제외
- 산업안전, 안전보건, 중대재해처벌법, 산재, 인사·노무, 노동법, HR·채용, 조직관리, 직장·자기계발, 투자 강의 관련 영상 완전 제외 (AI 영상이라도 해당 주제면 제외)
- 최근 14일 중복 제외 vid: {', '.join(recent_vids[:50]) or '없음'}
- 화면이 중요한 백패킹 브이로그는 screenRec을 true로 하고 why 끝에 '(주말에 화면으로 보기 좋아요)' 추가

[출력 JSON 형식 - 설명 없이 JSON만 출력]
{{
  "date": "{today}",
  "label": "{label}",
  "intro": "오늘 출근길 리스트 한 줄 요약",
  "items": [
    {{
      "vid": "11자리유튜브ID",
      "title": "영상 제목",
      "channel": "채널명",
      "cat": "outdoor|tech|science|human|sports|talk|news",
      "dur": "15:20",
      "durMin": 15,
      "pub": "{dt.month}/{dt.day}",
      "screenRec": false,
      "why": "선정 이유 한 줄"
    }}
  ]
}}"""

    res = call_gemini(prompt)
    items = verify_youtube_items(res.get("items", []))
    if not items:
        raise RuntimeError("유효한 유튜브 추천 항목을 찾지 못했습니다.")

    briefing = {
        "date": today,
        "label": res.get("label") or label,
        "intro": res.get("intro") or f"{label} 출근길 추천 영상 {len(items)}편입니다.",
        "items": items,
    }
    existing = [b for b in data.get("youtube", []) if b.get("date") != today]
    data["youtube"] = [briefing] + existing[:13]

    top = items[0]
    dash_url = os.environ.get("DASHBOARD_URL", "").strip()
    msg = f"🎧 오늘 출근길 리스트 {len(items)}편 준비됐어요\n추천 1순위: {top['title']}"
    if dash_url:
        msg += f"\n{dash_url}"
    send_telegram(msg)
    print(f"[OK] 유튜브 브리핑 {len(items)}편 업데이트 완료")


def update_deals(data):
    dt = now_kst()
    run_at = dt.strftime("%Y-%m-%d %H:%M")
    prev_deals = (data.get("deals") or {}).get("items", [])
    prev_ids = {d.get("id") for d in prev_deals if d.get("id")}

    prompt = f"""현재({run_at}, 한국시간) 기준 최근 올라온 백패킹·등산·아웃도어 장비 핫딜 6~8건을 Google 검색으로 찾아 아래 JSON 형식만으로 응답해.

[탐색 소스]
- 국내: 펨코 핫딜, 어미새(쇼핑/패션), 디시인사이드(UL백패킹갤·유루캠갤), 뽐뿌 등산·캠핑
- 해외 직구: REI, Backcountry, 몽벨 재팬 (해외 직구는 관부가세·배송비 제외하고 현지가 USD/JPY 숫자로 표기, isOverseas: true)

[사용자 스펙 및 보유 장비]
- 스펙: 188cm / 90kg, 상의 110(US L), 하의 34~35, 신발 290mm(US 11), 침낭·매트 Long/LW
- 보유 장비(동일 모델이면 점수 -30 감점, 확실한 경량·상위 업그레이드면 이유 명시): {OWNED_GEAR_SUMMARY}
- 선호 브랜드: 몽벨, 아크테릭스, 파타고니아, 니모, 더스턴기어, 랩, 나이트코어, 소토, 호카, 브린제, 제로그램
- 일반 생활용품·식품 제외, 아웃도어·백패킹·등산 장비만 선별

[출력 JSON 형식 - 설명 없이 JSON만 출력]
{{
  "lastRunAt": "{run_at}",
  "items": [
    {{
      "id": "src-고유영문숫자id",
      "title": "상품명 (옵션·사이즈 포함)",
      "productKey": "brand-model-option",
      "cat": "의류|텐트·타프|배낭·수납|침낭·매트|신발|동계용품|랜턴|취사·식수|가구·스틱",
      "price": 49800,
      "origPrice": 65000,
      "prevLow": 48900,
      "currency": "KRW|USD|JPY",
      "isOverseas": false,
      "shop": "판매처",
      "source": "출처 커뮤니티/사이트",
      "url": "https://실제링크",
      "postedAt": "{dt.month}/{dt.day} {dt.strftime('%H:%M')}",
      "verdict": "low|near|avg|high|new",
      "score": 82,
      "status": "live",
      "reasons": ["장점 1", "장점 2"],
      "cons": ["유의점 1"],
      "hist": [65000, 54000, 49800]
    }}
  ]
}}"""

    res = call_gemini(prompt)
    new_items = [it for it in res.get("items", []) if it.get("id") and it.get("title")]
    if not new_items:
        print("[WARN] 새 핫딜 항목 없음")
        return

    merged = list(new_items)
    new_id_set = {it["id"] for it in new_items}
    for old in prev_deals:
        if old.get("id") not in new_id_set:
            merged.append(old)
    data["deals"] = {"lastRunAt": run_at, "items": merged[:35]}

    hot_alerts = [
        it for it in new_items
        if it["id"] not in prev_ids and (int(it.get("score", 0)) >= 70 or it.get("verdict") == "low")
    ]
    if hot_alerts:
        lines = ["🔥 백패킹 핫딜 레이더 알림"]
        for it in hot_alerts[:5]:
            cur = it.get("currency", "KRW")
            p = f"${it['price']}" if cur == "USD" else (f"¥{it['price']}" if cur == "JPY" else f"{int(it['price']):,}원")
            lines.append(f"• [{it.get('score', 0)}점] {it['title']} ({p})")
        dash_url = os.environ.get("DASHBOARD_URL", "").strip()
        if dash_url:
            lines.append(dash_url)
        send_telegram("\n".join(lines))
    print(f"[OK] 핫딜 {len(new_items)}건 병합 완료 (알림 대상 {len(hot_alerts)}건)")


def update_spots(data):
    dt = now_kst()
    today = dt.strftime("%Y-%m-%d")
    existing = (data.get("spots") or {}).get("items", [])
    exist_names = [s.get("name", "") for s in existing]

    prompt = f"""국내 백패킹 인기 박지 중 아래 기존 목록과 겹치지 않는 새로운 곳 5곳(경상권 3곳 + 전국 성지 2곳)을 Google 검색으로 확인해 JSON으로 응답해.
- 출발 기준: 울산 남구 기준 실제 차량 예상 소요시간(driveMin, 분)과 주행거리(driveKm, km)
- 사설 오토캠핑장보다는 지자체·국립 자연휴양림 백패킹 데크, 섬 백패킹, 산행·능선 박지 위주
- 이미 등록된 이름 제외: {', '.join(exist_names[:60]) or '없음'}

[출력 JSON 형식 - 설명 없이 JSON만 출력]
{{
  "items": [
    {{
      "id": "s-영문고유id",
      "name": "박지명",
      "region": "경상권|전국 성지",
      "area": "시/도 시/군/구",
      "driveMin": 70,
      "driveKm": 68,
      "hikeMin": 30,
      "hikeText": "편도 30분",
      "ground": "데크|흙·풀|모래|암반",
      "cap": "10동 내외",
      "legality": "예약·합법|관행적|단속 주의",
      "pop": 4,
      "windRisk": true,
      "trailhead": "최단 들머리 및 주차 위치",
      "facility": "화장실·식수 여부",
      "season": "추천 시기",
      "addedAt": "{today}",
      "lat": 35.55,
      "lng": 129.10,
      "reserveUrl": "",
      "desc": "박지 특징 1~2문장",
      "caution": "단속·통제·풍속 등 주의사항"
    }}
  ]
}}"""

    res = call_gemini(prompt)
    new_items = [s for s in res.get("items", []) if s.get("id") and s.get("name")]
    if not new_items:
        print("[WARN] 신규 박지 없음")
        return

    merged = list(existing)
    seen_ids = {s.get("id") for s in merged}
    seen_names = {s.get("name") for s in merged}
    added = 0
    for sp in new_items:
        if sp["id"] not in seen_ids and sp["name"] not in seen_names:
            merged.append(sp)
            seen_ids.add(sp["id"])
            seen_names.add(sp["name"])
            added += 1
    if merged:
        data["spots"] = {"items": merged}
    print(f"[OK] 신규 박지 {added}곳 추가 완료")


def update_news(data):
    dt = now_kst()
    today = dt.strftime("%Y-%m-%d")
    iso_year, iso_week, _ = dt.isocalendar()
    week_id = f"{iso_year}-W{iso_week:02d}"
    week_of_month = (dt.day - 1) // 7 + 1
    week_label = f"{dt.year}년 {dt.month}월 {week_of_month}주차"

    prompt = f"""최근 1~2주({today} 기준) 국내외 백패킹·등산 장비 신제품 및 핫이슈 6건(해외 4건, 국내 2건)을 Google 검색으로 찾아 한국어로 번역·요약해 JSON으로 응답해.
- 해외 소스: Reddit(r/Ultralight, r/backpacking), Field Mag, GearJunkie, SectionHiker, BackpackingLight, Durston·Zpacks·Montbell·Arc'teryx·Nitecore 등
- 국내 소스: 디시인사이드 UL백패킹갤·유루캠갤, 헬리녹스·제로그램·백컨트리 신제품 및 동계·경량 트렌드
- specCheck에는 사용자 스펙(188cm/90kg)과 보유 장비({OWNED_GEAR_SUMMARY}) 기준 비교 코멘트를 1~2문장으로 작성

[출력 JSON 형식 - 설명 없이 JSON만 출력]
{{
  "week": {{
    "id": "{week_id}",
    "label": "{week_label}",
    "updatedAt": "{today}",
    "summary": "이번 주 국내외 백패킹 장비 트렌드 2문장 요약"
  }},
  "items": [
    {{
      "id": "n-고유영문id",
      "weekId": "{week_id}",
      "origin": "해외|국내",
      "cat": "신제품|경량 트렌드|동계|이슈·리콜",
      "brand": "브랜드명",
      "title": "한국어 기사 제목",
      "date": "{today}",
      "summary": "핵심 내용 한국어 번역·요약 2~3문장",
      "whyHot": "커뮤니티에서 화제인 이유",
      "specCheck": "188cm/90kg 및 보유 장비 기준 코멘트",
      "specs": "무게·소재 등 핵심 제원",
      "sourceName": "출처 매체명",
      "sourceUrl": "https://실제원문URL",
      "officialUrl": "https://공식홈페이지URL",
      "wishName": "핫딜 레이더 등록용 장비명",
      "wishCat": "텐트·타프|배낭·수납|침낭·매트|의류|신발|동계용품|랜턴|취사·식수|가구·스틱",
      "wishPrice": 150,
      "wishCurrency": "USD|KRW|JPY"
    }}
  ]
}}"""

    res = call_gemini(prompt)
    new_items = [n for n in res.get("items", []) if n.get("id") and n.get("title")]
    if not new_items:
        print("[WARN] 새 장비 소식 없음")
        return

    week_obj = res.get("week") or {
        "id": week_id,
        "label": week_label,
        "updatedAt": today,
        "summary": f"{week_label} 국내외 백패킹·등산 장비 최신 소식입니다.",
    }
    prev_items = (data.get("news") or {}).get("items", [])
    new_id_set = {n["id"] for n in new_items}
    merged = list(new_items) + [old for old in prev_items if old.get("id") not in new_id_set]
    data["news"] = {"week": week_obj, "items": merged[:40]}
    print(f"[OK] 장비·이슈 {len(new_items)}건 업데이트 완료 ({week_label})")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--task",
        default="all",
        choices=["all", "youtube", "deals", "spots", "news", "weekly"],
    )
    args = parser.parse_args()

    data = load_data()
    task_map = {
        "youtube": [update_youtube],
        "deals": [update_deals],
        "spots": [update_spots],
        "news": [update_news],
        "weekly": [update_spots, update_news],
        "all": [update_youtube, update_deals, update_spots, update_news],
    }

    errors = []
    for fn in task_map[args.task]:
        try:
            fn(data)
        except Exception as e:
            print(f"[ERROR] {fn.__name__} 실패: {e}", file=sys.stderr)
            errors.append(f"{fn.__name__}: {e}")

    save_data(data)
    if errors and len(errors) == len(task_map[args.task]):
        sys.exit(1)


if __name__ == "__main__":
    main()
