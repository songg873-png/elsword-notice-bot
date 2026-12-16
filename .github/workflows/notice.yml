name: elsword-notice

on:
  schedule:
    - cron: "*/5 * * * *"      # 5분마다 시작 (GitHub 최소 간격)
  workflow_dispatch:           # 수동 실행 버튼
    inputs:
      test:
        description: "디스코드 테스트 메시지만 보내기 (1 입력)"
        required: false
        default: "0"
      link:
        description: "이 링크의 내용을 디스코드에 올리기 (주소 붙여넣기)"
        required: false
        default: ""

permissions:
  contents: write

# 자동 확인은 실행이 겹치지 않게 한 줄로 세움 (앞 실행이 끝나면 다음 실행이 바로 이어받음)
# 수동 실행(테스트/링크 올리기)은 기다리지 않고 바로 실행
concurrency:
  group: ${{ github.event_name == 'schedule' && 'elsword-notice' || format('manual-{0}', github.run_id) }}
  cancel-in-progress: false

jobs:
  run:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - run: pip install requests beautifulsoup4

      - name: Run bot
        run: python notice_bot.py
        env:
          DISCORD_WEBHOOK: ${{ secrets.DISCORD_WEBHOOK }}
          TEST: ${{ github.event.inputs.test }}
          LINK: ${{ github.event.inputs.link }}
          RUN_SECONDS: "285"     # 한 번 실행되는 동안 반복 확인할 시간(초). 0이면 1회만
          POLL_SECONDS: "30"     # 확인 간격(초)

      - name: Save state (안전장치)
        if: always() && github.event_name == 'schedule'
        run: |
          git config user.name "notice-bot"
          git config user.email "notice-bot@users.noreply.github.com"
          git add sent.json || true
          git commit -m "update sent list" || echo "no changes"
          git pull --rebase || true
          git push || true
