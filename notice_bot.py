import os, re, sys, json, time, hashlib, difflib, subprocess
import requests
from bs4 import BeautifulSoup, NavigableString
from urllib.parse import urljoin

# ===== 설정 =====
LIST_URL = "https://elsword.nexon.com/Community/Free/List"
KEYWORD = "정기점검"      # 제목에 이 단어가 들어간 글만 감시
AUTHOR = "운영팀"          # 작성자에 이 단어가 들어간 글만 (자유게시판 유저 글 제외)
WATCH_LATEST = 3           # 조건에 맞는 글 중 최신 N개만 감시 (본문 수정 확인용)
# ================

WEBHOOK = os.environ["DISCORD_WEBHOOK"]
# 한 번 실행하는 동안 반복해서 확인할 시간(초). 0 = 1회만, -1 = 끝없이 반복(내 PC/서버용)
RUN_SECONDS = int(os.environ.get("RUN_SECONDS") or 0)
# 몇 초마다 확인할지 (너무 짧으면 차단당할 수 있어서 최소 10초)
POLL_SECONDS = max(10, int(os.environ.get("POLL_SECONDS") or 30))

FMT = 2                                       # 기록 형식 번호 (본문 읽는 방식이 바뀌면 올림)
MAX_CHUNKS = 3                                # 링크 내용이 길 때 최대 몇 개 메시지로 나눠 보낼지
STATE_FILE = "sent.json"
HEADERS = {"User-Agent": "Mozilla/5.0"}
VOLATILE = ("조회수", "추천수", "리플", "댓글", "작성일")   # 계속 바뀌는 값(비교에서 제외)


# ---------- 가져오기 ----------
def clean_title(tag):
    """제목 글자만 꺼냅니다. 댓글 수/'새글' 같은 꼬리표가 따로 있으면 빼줍니다."""
    own = "".join(s for s in tag.find_all(string=True, recursive=False)
                  if type(s) is NavigableString).strip()
    return own or tag.get_text(strip=True)


def fetch_posts():
    """목록에서 조건에 맞는 최신 글을 [(글번호, 링크, 제목), ...] (오래된 순)으로 돌려줍니다."""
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

        title = clean_title(subject)
        author_name = author.get_text(strip=True) if author else ""
        url = urljoin(LIST_URL, a["href"]).replace("http://", "https://")

        m = re.search(r"n4ArticleSN=(\d+)", url)
        if not m:
            continue

        if KEYWORD in title and AUTHOR in author_name:
            posts.append((m.group(1), url, title))

    posts.sort(key=lambda p: int(p[0]))
    return posts[-WATCH_LATEST:]


BLOCK_TAGS = ["p", "div", "li", "ul", "ol", "dl", "dt", "dd", "tr", "table", "thead", "tbody",
              "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "header", "footer",
              "blockquote", "pre", "hr", "form", "nav"]


def read_page(url):
    """페이지를 읽어 (메타정보, 제목찾기용 줄, 본문용 줄)을 돌려줍니다."""
    res = requests.get(url, headers=HEADERS, timeout=15)
    res.raise_for_status()
    soup = BeautifulSoup(res.text, "html.parser")

    def meta(name):
        t = soup.find("meta", attrs={"property": name}) or soup.find("meta", attrs={"name": name})
        return (t.get("content") or "").strip() if t else ""

    info = {"title": meta("og:title") or (soup.title.get_text(strip=True) if soup.title else ""),
            "desc": meta("og:description"),
            "image": meta("og:image")}

    for t in soup(["script", "style", "noscript"]):
        t.decompose()
    for img in soup.find_all("img"):          # 이미지만 바뀐 경우도 잡히게 주소를 글자로 바꿔 넣기
        src = img.get("src")
        if src:
            img.replace_with(f"\n[이미지] {src}\n")

    # 제목 찾기용: 태그마다 줄을 나눈 잘게 쪼갠 줄
    fine = [l.strip() for l in soup.get_text("\n").splitlines()]
    fine = [l for l in fine if l]

    # 본문용: 줄바꿈은 문단(블록) 태그와 <br> 에서만. 굵은 글씨·색 글씨 같은 인라인 태그에서는 이어 붙임
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for cell in soup.find_all(["td", "th"]):  # 표는 칸 사이를 ' | ' 로 구분
        cell.insert_after(" | ")
    for tag in soup.find_all(BLOCK_TAGS):
        tag.insert_before("\n")
        tag.insert_after("\n")
    blocks = []
    for l in soup.get_text("").splitlines():
        l = re.sub(r"[ \t\u00a0]+", " ", l).strip().strip("|").strip()
        if l:
            blocks.append(l)
    return info, fine, blocks


def find_body(lines):
    """넥슨 글 페이지에서 본문 줄만 뽑습니다: '추천수' 줄 다음 ~ '추천하기' 버튼 앞. 못 찾으면 None."""
    start = next((i + 1 for i, l in enumerate(lines) if "추천수" in l), None)
    end = next((i for i in range(len(lines) - 1, -1, -1) if "추천하기" in lines[i]), None)
    if start is None or end is None or end <= start:
        return None
    if lines[start].isdigit():                # 추천수 숫자 줄
        start += 1
    if end > start and lines[end - 1].isdigit():   # 추천하기 버튼 옆 숫자
        end -= 1
    return lines[start:end]


def find_title(lines):
    """넥슨 글 페이지의 제목: '작성일' 줄 바로 앞에서 댓글 수/새글 표시를 건너뛴 줄."""
    idx = next((i for i, l in enumerate(lines) if l.startswith("작성일")), None)
    if idx is None:
        return None
    for i in range(idx - 1, -1, -1):
        if lines[i].isdigit() or lines[i] in ("새글", "모바일 작성"):
            continue
        return lines[i]
    return None


def fetch_body(url):
    """글 본문을 글자로 뽑아냅니다. (조회수·추천수·댓글처럼 계속 바뀌는 부분은 뺍니다)"""
    _, _, lines = read_page(url)
    body = find_body(lines)
    if body is None:
        print("  (본문 구간을 못 찾아 페이지 전체 글자로 비교합니다)")
        body = [l for l in lines if not l.isdigit() and not any(w in l for w in VOLATILE)]

    text = "\n".join(body)
    if len(text) < 30:
        raise ValueError("본문이 너무 짧음 (페이지를 제대로 못 읽은 듯)")
    return text


def digest(text):
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def make_diff(old, new, limit=900):
    """바뀐 줄만 +/- 로 보여줍니다."""
    lines = list(difflib.unified_diff(old.splitlines(), new.splitlines(),
                                      lineterm="", n=0))[2:]
    out = [l[:120] for l in lines if not l.startswith("@@")]
    text = "\n".join(out)
    return text[:limit] + ("\n…(이하 생략)" if len(text) > limit else "")


# ---------- 디스코드 ----------
def send(title, url, kind, note="", diff=""):
    if kind == "new":
        desc, color = "엘소드 정기점검 공지가 올라왔어요.", 0xE74C3C
    elif kind == "edit":
        desc, color = f"엘소드 정기점검 공지가 수정됐어요. ({note})", 0xF39C12
        if diff:
            desc += f"\n\n```diff\n{diff}\n```"
    else:
        desc, color = "테스트 메시지입니다.", 0x2ECC71
    r = requests.post(WEBHOOK, json={
        "embeds": [{"title": title, "url": url, "description": desc, "color": color}]
    }, timeout=15)
    r.raise_for_status()


def split_text(text, limit):
    """디스코드 글자 수 제한에 맞게 줄 단위로 나눕니다."""
    chunks, cur = [], ""
    for line in text.splitlines():
        line = line[:limit - 1]
        if cur and len(cur) + len(line) + 1 > limit:
            chunks.append(cur)
            cur = ""
        cur += line + "\n"
    if cur.strip():
        chunks.append(cur)
    return chunks


def post_link(url):
    """링크 하나를 읽어서 그 내용을 디스코드에 올립니다."""
    info, fine, lines = read_page(url)
    body = find_body(lines) if "nexon.com" in url else None

    if body:                                  # 넥슨 글: 제목 + 본문 전체(길면 앞부분)
        title = find_title(fine) or info["title"] or url
        text = "\n".join(body)
        image = ""
    else:                                     # 그 밖의 링크: 제목 + 요약 + 대표 이미지
        title = info["title"] or url
        text = info["desc"] or "(미리 보여줄 내용이 없어요)"
        image = info["image"]

    chunks = split_text(text, 3900)
    cut = len(chunks) > MAX_CHUNKS
    chunks = chunks[:MAX_CHUNKS]
    for i, chunk in enumerate(chunks):
        embed = {"description": chunk, "color": 0x3498DB}
        if i == 0:
            embed["title"] = title[:256]
            embed["url"] = url
            if image:
                embed["image"] = {"url": image}
        if cut and i == len(chunks) - 1:
            embed["footer"] = {"text": "내용이 길어서 여기까지만 보여줘요. 전체는 제목의 링크에서 확인하세요."}
        r = requests.post(WEBHOOK, json={"embeds": [embed]}, timeout=15)
        r.raise_for_status()
    print("링크 전송:", title)


# ---------- 기록(sent.json) ----------
def load_state():
    """(기록, 첫 실행 여부)"""
    if not os.path.exists(STATE_FILE):
        return {}, True
    with open(STATE_FILE, encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):                # 예전 형식("글번호|제목")을 새 형식으로 변환
        state = {}
        for key in data:
            sn, _, title = key.partition("|")
            state[sn] = {"title": title, "hash": None, "text": None, "legacy": True}
        return state, False
    return data, False


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    git_push()


def git_push():
    """GitHub Actions 안에서만: 변경이 생길 때마다 바로 저장소에 올려둡니다."""
    if not os.environ.get("GITHUB_ACTIONS"):
        return

    def run(*args):
        return subprocess.run(args, capture_output=True, text=True)

    run("git", "config", "user.name", "notice-bot")
    run("git", "config", "user.email", "notice-bot@users.noreply.github.com")
    run("git", "add", STATE_FILE)
    if run("git", "commit", "-m", "update sent list").returncode != 0:
        return                                # 바뀐 게 없음
    if run("git", "push").returncode != 0:
        run("git", "pull", "--rebase")
        run("git", "push")


# ---------- 확인 로직 ----------
def handle_post(state, sn, url, title, first_run):
    """글 하나를 확인하고 기록이 바뀌었으면 True."""
    old = state.get(sn)
    try:
        body = fetch_body(url)
    except Exception as e:
        print(f"  [{sn}] 본문 확인 실패: {e}")
        body = None
    h = digest(body) if body else None

    # 1) 처음 보는 글
    if old is None:
        if not first_run:                     # 첫 실행 때는 기록만 하고 보내지 않음
            send(title, url, "new")
            print("새 글 전송:", title)
        state[sn] = {"title": title, "hash": h, "text": body, "fmt": FMT}
        return True

    # 2) 예전 형식 기록: 알림 없이 새 형식으로만 채워 넣기
    if old.get("legacy") or old.get("fmt") != FMT:
        if h:
            state[sn] = {"title": title, "hash": h, "text": body, "fmt": FMT}
            return True
        return False

    # 3) 제목/본문이 바뀌었는지
    reasons = []
    if title != old.get("title"):
        reasons.append("제목 수정")
    if h and old.get("hash") and h != old["hash"]:
        reasons.append("본문 수정")
    if reasons:
        diff = ""
        if "본문 수정" in reasons and old.get("text") and body:
            diff = make_diff(old["text"], body)
        send(title, url, "edit", " · ".join(reasons), diff)
        print("수정 전송:", title, reasons)

    new = {"title": title,
           "hash": h or old.get("hash"),
           "text": body if h else old.get("text"),
           "fmt": FMT}
    if new != old:
        state[sn] = new
        return True
    return False


def check_once(state, first_run):
    changed = False
    posts = fetch_posts()
    for sn, url, title in posts:              # 오래된 글부터 처리
        try:
            changed |= handle_post(state, sn, url, title, first_run)
        except Exception as e:                # 전송 실패 등: 기록을 안 바꿨으니 다음 확인 때 재시도
            print(f"[{sn}] 처리 실패: {e}")

    # 감시 대상에서 빠진 옛 글은 본문 글자만 지워서 파일이 커지지 않게 함
    watched = {sn for sn, _, _ in posts}
    for sn, entry in state.items():
        if sn not in watched and entry.get("text"):
            entry["text"] = None
            changed = True
    return changed


def main():
    # 테스트 모드: 디스코드로 시험 메시지만 보내고 종료
    if os.environ.get("TEST") == "1":
        send("✅ 테스트 메시지", LIST_URL, "test")
        return

    # 링크 모드: 수동 실행 때 입력한 링크의 내용을 디스코드에 올리고 종료
    link = (os.environ.get("LINK") or "").strip()
    if link:
        if not link.startswith(("http://", "https://")):
            sys.exit("링크는 http:// 또는 https:// 로 시작해야 해요.")
        post_link(link)
        return

    # 수동 실행인데 테스트/링크 입력이 없으면 아무것도 안 함 (자동 확인과 겹쳐서 중복 알림 나는 것 방지)
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        print("수동 실행은 test 또는 link 입력이 있을 때만 동작해요.")
        return

    state, first_run = load_state()
    deadline = time.time() + RUN_SECONDS if RUN_SECONDS >= 0 else float("inf")
    ok = 0

    while True:
        try:
            changed = check_once(state, first_run)
            ok += 1
            if first_run:                     # 첫 성공 때 기록 파일을 만들어 둠
                changed, first_run = True, False
        except Exception as e:                # 일시적인 오류는 다음 확인 때 다시 시도
            changed = False
            print("확인 실패:", e)

        if changed:
            save_state(state)

        if time.time() >= deadline:
            break
        time.sleep(min(POLL_SECONDS, deadline - time.time()))

    if ok == 0:                               # 한 번도 성공 못 했으면 실패로 표시(메일 알림)
        sys.exit(1)


if __name__ == "__main__":
    main()
