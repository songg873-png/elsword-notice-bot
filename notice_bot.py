import os, re, json, requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin

# ===== 설정 =====
LIST_URL = "https://elsword.nexon.com/Community/Free/List"
KEYWORD = "정기점검"      # 제목에 이 단어가 들어간 글만 전송
AUTHOR = "운영팀"          # 작성자에 이 단어가 들어간 글만 (자유게시판 유저 글 제외)
# ================

WEBHOOK = os.environ["DISCORD_WEBHOOK"]
STATE_FILE = "sent.json"
HEADERS = {"User-Agent": "Mozilla/5.0"}


def fetch_posts():
    """공지 목록을 읽어 [(글번호, 링크, 제목), ...] 로 돌려줍니다."""
    res = requests.get(LIST_URL, headers=HEADERS, timeout=15)
    res.raise_for_status()
    soup = BeautifulSoup(res.text, "html.parser")

    posts = []
    for li in soup.select("ul.board_list li"):
        a = li.select_one("a[href]")
        subject = li.select_one("span.subject")
        author = li.select_one("span.author")
        if not (a and subject):
            continue

        title = subject.get_text(strip=True)
        author_name = author.get_text(strip=True) if author else ""
        url = urljoin(LIST_URL, a["href"]).replace("http://", "https://")

        m = re.search(r"n4ArticleSN=(\d+)", url)
        if not m:
            continue

        if KEYWORD in title and AUTHOR in author_name:
            posts.append((m.group(1), url, title))
    return posts


def send(title, url):
    r = requests.post(WEBHOOK, json={
        "embeds": [{
            "title": title,
            "url": url,
            "description": "엘소드 정기점검 공지가 올라왔어요.",
            "color": 0xE74C3C,
        }]
    }, timeout=15)
    r.raise_for_status()


def main():
    # 테스트 모드: 디스코드로 시험 메시지만 보내고 종료
    if os.environ.get("TEST") == "1":
        send("✅ 테스트 메시지", LIST_URL)
        return

    first_run = not os.path.exists(STATE_FILE)
    sent = set(json.load(open(STATE_FILE, encoding="utf-8"))) if not first_run else set()

    posts = fetch_posts()
    print(f"조건에 맞는 글 {len(posts)}개 발견")

    for sn, url, title in reversed(posts):       # 오래된 글부터 처리
        key = f"{sn}|{title}"                    # 글 번호 + 제목 (제목이 수정되면 다시 알림)
        if key not in sent:
            if not first_run:                    # 첫 실행 때는 기록만 하고 보내지 않음
                send(title, url)
                print("전송:", title)
            sent.add(key)

    json.dump(sorted(sent), open(STATE_FILE, "w", encoding="utf-8"), ensure_ascii=False)


if __name__ == "__main__":
    main()
