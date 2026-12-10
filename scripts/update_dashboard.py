import argparse
import datetime
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

KST = datetime.timezone(datetime.timedelta(hours=9))
DATA_FILE = "data.json"
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
}

OWNED_GEAR_SUMMARY = (
    "텐트: 더스턴기어 엑스돔 1+ 솔리드, 빅아그네스 카퍼스퍼 HV UL2 롱, 니모 로시 3P, 백컨트리 280 쉘터 / "
    "배낭: 더스턴기어 카콰 55(L), 야마토미치 미니2, 엑스페드 100L / "
    "침구: 랩 뉴트리노 600 XL, 몽벨 다운허거 800 #5 롱, 니모 텐서 올시즌 롱와이드, 지라이트 솔 / "
    "의류: 아크테릭스 스쿼미시 L·감마 후디 L·감마 팬츠 34, 몽벨 스톰크루저·크리마그리드·다운팬츠 XL, "
    "제로그램 알파 90, 브린제, 시에라디자인 뮤어 경량자켓 / "
    "신발: 몽벨 마운틴크루저 600(290), 호카 챌린저 GTX(290), 살로몬 센스라이드 4(290) / "
    "기타: 소토 윈드마스터, 에버뉴 900/400FD, 헬리녹스 체어원·체어제로, 컴퍼델 카본 스틱"
)

EXCLUDE_KEYWORDS = [
    "산업안전", "안전보건", "중대재해", "산재", "인사노무", "노동법", "근로기준법",
    "채용", "면접", "조직관리", "리더십", "주식투자", "코인", "급등주", "재테크",
]


def now_kst():
    return datetime.datetime.now(KST)


def clean_html(text):
    if not text:
        return ""
    text = html.unescape(str(text))
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def http_get(url, timeout=20):
    req = urllib.request.Request(url, headers=HEADERS, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        charset = resp.headers.get_content_charset() or "utf-8"
        try:
            return raw.decode(charset, errors="replace")
        except LookupError:
            return raw.decode("utf-8", errors="replace")


def fetch_rss(url, source_name, limit=12):
    items = []
    try:
        xml_text = http_get(url, timeout=20)
        root = ET.fromstring(xml_text.encode("utf-8", errors="ignore"))
    except Exception as e:
        print(f"[WARN] RSS 수집 건너뜀 ({source_name}): {e}")
        return items

    # RSS 2.0 (<item>)
    for el in root.findall(".//item")[:limit]:
        title = clean_html(el.findtext("title"))
        link = (el.findtext("link") or "").strip()
        desc = clean_html(el.findtext("description"))[:240]
        pub = (el.findtext("pubDate") or "").strip()
        if title and link:
            items.append({
                "source": source_name,
                "title": title,
                "url": link,
                "summary": desc,
                "pub": pub[:25],
            })

    if items:
        return items

    # Atom (<entry>)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    for el in root.findall(".//a:entry", ns)[:limit]:
        title = clean_html(el.findtext("a:title", default="", namespaces=ns))
        link_el = el.find("a:link", ns)
        link = link_el.attrib.get("href", "").strip() if link_el is not None else ""
        desc = clean_html(
            el.findtext("a:summary", default="", namespaces=ns)
            or el.findtext("a:content", default="", namespaces=ns)
        )[:240]
        pub = (el.findtext("a:updated", default="", namespaces=ns) or "")[:10]
        if title and link:
            items.append({
                "source": source_name,
                "title": title,
                "url": link,
                "summary": desc,
                "pub": pub,
            })
    return items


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
        "generationConfig": {
            "temperature": 0.35,
            "responseMimeType": "application/json",
        },
    }

    last_err = None
    for attempt in range(3):
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            candidates = body.get("candidates") or []
            if not candidates:
                raise RuntimeError(f"Gemini 응답 후보 없음: {str(body)[:300]}")
            parts = (candidates[0].get("content") or {}).get("parts") or []
            full_text = "\n".join(p.get("text", "") for p in parts if isinstance(p, dict))
            return extract_json(full_text)
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="ignore")
            last_err = RuntimeError(f"Gemini API 오류 ({e.code}): {err_body[:400]}")
            if e.code in (429, 503) and attempt < 2:
                wait_sec = 20 * (attempt + 1)
                print(f"[WARN] HTTP {e.code} 발생 — {wait_sec}초 대기 후 재시도 ({attempt + 1}/2)")
                time.sleep(wait_sec)
                continue
            raise last_err
    raise last_err


def parse_dur_text(dur_text):
    if not dur_text:
        return 0
    parts = [int(p) for p in re.findall(r"\d+", dur_text)]
    if len(parts) == 3:
        return parts[0] * 60 + parts[1] + (1 if parts[2] >= 30 else 0)
    if len(parts) == 2:
        return parts[0] + (1 if parts[1] >= 30 else 0)
    return 0


def walk_video_renderers(obj, out):
    if isinstance(obj, dict):
        if "videoRenderer" in obj and isinstance(obj["videoRenderer"], dict):
            out.append(obj["videoRenderer"])
            return
        for v in obj.values():
            walk_video_renderers(v, out)
    elif isinstance(obj, list):
        for v in obj:
            walk_video_renderers(v, out)


def search_youtube_free(query, cat, limit=6):
    q = urllib.parse.quote(query)
    url = f"https://www.youtube.com/results?search_query={q}&sp=EgIIBA%253D%253D"
    results = []
    try:
        page = http_get(url, timeout=20)
        m = re.search(r"var ytInitialData\s*=\s*(\{.*?\});</script>", page, re.S)
        if not m:
            m = re.search(r"ytInitialData\"\s*\]\s*=\s*(\{.*?\});", page, re.S)
        if not m:
            return results
        data = json.loads(m.group(1))
        renderers = []
        walk_video_renderers(data, renderers)
        for r in renderers:
            vid = r.get("videoId", "")
            if not re.match(r"^[A-Za-z0-9_-]{11}$", vid):
                continue
            title_runs = (r.get("title") or {}).get("runs") or []
            title = "".join(x.get("text", "") for x in title_runs).strip()
            ch_runs = (r.get("ownerText") or {}).get("runs") or []
            channel = "".join(x.get("text", "") for x in ch_runs).strip()
            dur = ((r.get("lengthText") or {}).get("simpleText") or "").strip()
            pub = ((r.get("publishedTimeText") or {}).get("simpleText") or "").strip()
            dur_min = parse_dur_text(dur)
            if not title or not dur or dur_min < 4:
                continue  # 쇼츠·라이브 제외
            if any(bad in title for bad in EXCLUDE_KEYWORDS):
                continue
            results.append({
                "vid": vid,
                "title": title,
                "channel": channel or "YouTube",
                "cat": cat,
                "dur": dur,
                "durMin": dur_min,
                "pub": pub,
            })
            if len(results) >= limit:
                break
    except Exception as e:
        print(f"[WARN] 유튜브 무료 검색 실패 ({query}): {e}")
    return results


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

    recent_vids = set()
    for b in data.get("youtube", [])[:14]:
        for it in b.get("items", []):
            if it.get("vid"):
                recent_vids.add(it["vid"])

    queries = [
        ("동계 백패킹 경량 장비 리뷰", "outdoor"),
        ("몽벨 아크테릭스 등산 장비 추천", "outdoor"),
        ("AI 최신 트렌드 테크 해설", "tech"),
        ("안될과학 우주 물리 과학 해설", "science"),
        ("역사 인문학 강의 해설", "human"),
        ("K리그 축구 전술 골프 드라이버 리뷰", "sports"),
        ("핑계고 침착맨 토크 팟캐스트", "talk"),
        ("KBS 특파원보고 세계 경제 시사 해설", "news"),
    ]

    candidates = []
    seen = set(recent_vids)
    for q, cat in queries:
        found = search_youtube_free(q, cat, limit=5)
        for v in found:
            if v["vid"] not in seen:
                seen.add(v["vid"])
                candidates.append(v)

    if not candidates:
        raise RuntimeError("유튜브 공개 검색 후보를 수집하지 못했습니다.")

    prompt = f"""아래는 오늘({today}, 한국시간) 유튜브에서 직접 수집한 실제 영상 후보 목록이다.
반드시 이 후보 목록 안에 있는 vid만 사용해 출근길 오디오 청취용 10편을 골라 JSON으로 정리해. (후보에 없는 vid 절대 생성 금지)

[선정 규칙]
- 총 10편(후보가 적으면 가능한 최대 개수), 7개 분야(outdoor, tech, science, human, sports, talk, news) 균형 배분
- 화면 없이 듣기 좋은 토크·해설·강의·뉴스 우선
- 산업안전, 중대재해처벌법, 인사·노무, HR·채용, 직장·자기계발, 주식·투자 강의, 편향 정치 토크 완전 제외
- 백패킹 브이로그·장비 실물 영상은 screenRec: true로 하고 why 끝에 '(주말에 화면으로 보기 좋아요)' 표기
- pub은 원래 문자열을 참고해 간결히 표기 (예: '3일 전' 또는 '{dt.month}/{dt.day}')

[수집된 실제 후보 목록]
{json.dumps(candidates[:40], ensure_ascii=False)}

[출력 JSON 스키마]
{{
  "date": "{today}",
  "label": "{label}",
  "intro": "오늘 출근길 추천 목록 한 문장 소개",
  "items": [
    {{
      "vid": "후보에있는11자리ID",
      "title": "제목",
      "channel": "채널명",
      "cat": "outdoor|tech|science|human|sports|talk|news",
      "dur": "15:20",
      "durMin": 15,
      "pub": "3일 전",
      "screenRec": false,
      "why": "고른 이유 한 줄"
    }}
  ]
}}"""

    res = call_gemini(prompt)
    cand_map = {c["vid"]: c for c in candidates}
    items = []
    used = set()
    for it in res.get("items", []):
        vid = str(it.get("vid", "")).strip()
        if vid not in cand_map or vid in used:
            continue
        used.add(vid)
        base = cand_map[vid]
        items.append({
            "vid": vid,
            "title": base["title"],
            "channel": base["channel"],
            "cat": it.get("cat") or base["cat"],
            "dur": base["dur"],
            "durMin": base["durMin"],
            "pub": it.get("pub") or base["pub"] or f"{dt.month}/{dt.day}",
            "screenRec": bool(it.get("screenRec", False)),
            "why": it.get("why") or "출근길 오디오 청취 추천 영상입니다.",
        })

    if not items:
        raise RuntimeError("유튜브 추천 선별 결과가 비어 있습니다.")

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
    print(f"[OK] 유튜브 브리핑 {len(items)}편 업데이트 완료 (후보 {len(candidates)}개 중 선별)")


def update_deals(data):
    dt = now_kst()
    run_at = dt.strftime("%Y-%m-%d %H:%M")
    prev_deals = (data.get("deals") or {}).get("items", [])
    prev_ids = {d.get("id") for d in prev_deals if d.get("id")}

    feeds = [
        ("https://www.ppomppu.co.kr/rss.php?id=ppomppu", "뽐뿌 국내"),
        ("https://www.ppomppu.co.kr/rss.php?id=ppomppu4", "뽐뿌 해외"),
        ("https://slickdeals.net/newsearch.php?mode=frontpage&searcharea=deals&searchin=first&rss=1&q=camping+OR+hiking+OR+patagonia+OR+arcteryx+OR+backpacking", "Slickdeals(해외)"),
        ("https://news.google.com/rss/search?q=" + urllib.parse.quote("등산 장비 할인 OR 백패킹 특가 OR 아크테릭스 세일 OR 몽벨 할인") + "&hl=ko&gl=KR&ceid=KR:ko", "구글뉴스 특가"),
    ]

    raw_posts = []
    for url, name in feeds:
        raw_posts.extend(fetch_rss(url, name, limit=15))

    if not raw_posts:
        print("[WARN] 공개 핫딜 RSS에서 새 항목을 가져오지 못했습니다.")
        return

    prompt = f"""아래는 현재({run_at}, 한국시간) 무료 공개 피드에서 수집한 최신 게시글 목록이다.
이 중에서 백패킹·등산·캠핑·아웃도어 장비(텐트, 침낭, 매트, 배낭, 자켓·플리스·다운, 등산화, 스틱, 랜턴, 스토브, 동계용품 등)와 관련된 딜·특가만 골라 최대 8건 JSON으로 정리해.
반드시 아래 목록에 있는 실제 url만 사용하고, 일반 생활용품·식품·무관한 글은 모두 버려. 관련 글이 하나도 없으면 items를 빈 배열([])로 응답해.

[사용자 스펙 및 보유 장비]
- 스펙: 188cm / 90kg, 상의 110(US L), 하의 34~35, 신발 290mm(US 11), 침낭·매트 Long/LW
- 보유 장비(동일 모델이면 점수 -30 감점): {OWNED_GEAR_SUMMARY}
- 해외 직구는 관부가세 제외 현지가(USD/JPY)로 표기하고 isOverseas: true

[수집된 원문 목록]
{json.dumps(raw_posts[:45], ensure_ascii=False)}

[출력 JSON 스키마]
{{
  "lastRunAt": "{run_at}",
  "items": [
    {{
      "id": "src-고유영문숫자id",
      "title": "한국어 상품명",
      "productKey": "brand-model",
      "cat": "의류|텐트·타프|배낭·수납|침낭·매트|신발|동계용품|랜턴|취사·식수|가구·스틱",
      "price": 49800,
      "origPrice": 65000,
      "prevLow": 48900,
      "currency": "KRW|USD|JPY",
      "isOverseas": false,
      "shop": "판매처",
      "source": "출처명",
      "url": "수집된실제URL",
      "postedAt": "{dt.month}/{dt.day} {dt.strftime('%H:%M')}",
      "verdict": "low|near|avg|high|new",
      "score": 78,
      "status": "live",
      "reasons": ["장점 1", "장점 2"],
      "cons": ["유의점 1"],
      "hist": [65000, 49800]
    }}
  ]
}}"""

    res = call_gemini(prompt)
    new_items = [it for it in res.get("items", []) if it.get("id") and it.get("title") and it.get("url")]
    if not new_items:
        print(f"[OK] 수집 글 {len(raw_posts)}건 중 아웃도어 핫딜 해당 없음")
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

    prompt = f"""국내 백패킹 인기 박지 중 기존 목록과 겹치지 않는 실제로 잘 알려진 5곳(경상권 3곳 + 전국 성지 2곳)을 JSON으로 정리해.
- 출발 기준: 울산 남구 기준 실제 차량 예상 소요시간(driveMin, 분)과 주행거리(driveKm, km)
- 사설 오토캠핑장보다는 지자체·국립 자연휴양림 백패킹 데크, 섬 백패킹, 산행·능선 박지 위주
- 국립·도립·군립공원 등 단속 구역은 legality를 '단속 주의'로 정확히 구분하고 caution에 명시
- 이미 등록된 이름 제외: {', '.join(exist_names[:60]) or '없음'}

[출력 JSON 스키마]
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

    feeds = [
        ("https://sectionhiker.com/feed/", "SectionHiker"),
        ("https://gearjunkie.com/feed", "GearJunkie"),
        ("https://backpackinglight.com/feed/", "BackpackingLight"),
        ("https://thetrek.co/feed/", "The Trek"),
        ("https://news.google.com/rss/search?q=" + urllib.parse.quote("백패킹 장비 OR 등산 장비 신제품 OR 헬리녹스 OR 아크테릭스 OR 몽벨") + "&hl=ko&gl=KR&ceid=KR:ko", "국내 아웃도어 뉴스"),
    ]

    raw_articles = []
    for url, name in feeds:
        raw_articles.extend(fetch_rss(url, name, limit=8))

    if not raw_articles:
        raise RuntimeError("장비 뉴스 RSS 피드 수집에 실패했습니다.")

    prompt = f"""아래는 무료 RSS에서 직접 수집한 최신 국내외 백패킹·등산 장비 기사 목록이다.
이 중에서 백패킹·등산 신제품, 경량(UL) 트렌드, 동계 장비, 실사용 이슈로 가치 있는 6건(해외 4건 + 국내 2건 우선)을 골라 한국어로 번역·요약해 JSON으로 응답해.
반드시 아래 목록에 있는 실제 url을 sourceUrl로 사용해.

[사용자 스펙 및 보유 장비]
- 188cm / 90kg, 보유 장비: {OWNED_GEAR_SUMMARY}
- specCheck에는 이 스펙과 보유 장비 기준으로 유용한지 1~2문장 코멘트 작성

[수집된 실제 기사 목록]
{json.dumps(raw_articles[:35], ensure_ascii=False)}

[출력 JSON 스키마]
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
      "whyHot": "백패킹 씬에서 주목받는 이유",
      "specCheck": "188cm/90kg 및 보유 장비 기준 코멘트",
      "specs": "무게·소재 등 핵심 제원",
      "sourceName": "출처 매체명",
      "sourceUrl": "수집된실제URL",
      "officialUrl": "브랜드공식URL또는원문URL",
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
    tasks = task_map[args.task]
    for idx, fn in enumerate(tasks):
        if idx > 0:
            time.sleep(8)
        try:
            fn(data)
        except Exception as e:
            print(f"[ERROR] {fn.__name__} 실패: {e}", file=sys.stderr)
            errors.append(f"{fn.__name__}: {e}")

    save_data(data)
    if errors and len(errors) == len(tasks):
        sys.exit(1)


if __name__ == "__main__":
    main()
