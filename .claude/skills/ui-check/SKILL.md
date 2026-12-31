---
name: ui-check
description: MusicLyrics의 관리 창과 안내 창을 agent-desktop으로 실제로 눌러 보며 점검한다. 화면을 새로 만들거나 버튼·입력칸·창의 동작을 바꾼 뒤, 또는 "화면 확인해 줘", "실제로 눌러 봐", "접근성 확인"이라고 할 때 사용한다.
---

# 화면을 실제로 눌러 보기

agent-desktop(https://github.com/vercel-labs/agent-desktop)은 Windows의 접근성 정보를 읽어 버튼을 누르는 명령줄 도구다.
이름이 없는 버튼, 읽는 순서, 눌러도 저장되지 않는 설정처럼 `python -m unittest`와 화면 촬영으로 놓치는 문제를 찾는다.

설치되어 있는지 `agent-desktop version`으로 확인하고, 없으면 사용자에게 허락받은 뒤 설치한다.

```bash
npm install -g --ignore-scripts agent-desktop@1.4.1
```

## 지킬 것

- **시험용 앱만 조작한다.** 사용자가 켜 둔 앱도 `python.exe`이고 창 제목이 비슷하다. `--app` 대신 시험용 앱의 pid로 찾은 창 번호(`--window-id`)를 쓴다.
- 다른 창을 읽거나 찍지 않는다. 결과에는 화면의 글이 그대로 들어간다.
- `--headed`를 쓰지 않는다. 사용자의 마우스와 포커스를 빼앗는다.

## 순서

1. 시험용 앱을 띄운다. 설정·캐시는 임시 폴더를 쓰고, 재생 감지·검색·단축키·자동 실행 등록은 꺼져 있다. 첫 줄에 임시 폴더를 출력하고 정한 시간이 지나면 스스로 끝난다.

   ```bash
   python .claude/skills/ui-check/scripts/demo_app.py welcome --lang ko --theme green --seconds 60
   ```

   화면: `welcome`, `now_playing`, `library`, `settings`, `themes`, `help`

2. `agent-desktop list-windows`에서 그 pid의 창 번호를 찾고 화면을 읽는다.

   ```bash
   agent-desktop snapshot --window-id w-123 --max-depth 40
   ```

   **`--max-depth 40`을 빼지 말 것.** 기본값 10으로는 설정 줄까지 닿지 않는데 오류도 나지 않아 "문제없음"으로 잘못 판단하게 된다.

3. 나온 `ref_id`로 `click`, `check`, `uncheck`를 실행한다. 화면이 바뀌면 다시 읽어 새 번호를 쓴다.
4. 결과는 화면만 보지 말고 임시 폴더의 `config.json`(바꾼 뒤 약 0.5초 후 저장)과 `app.log`로 확인한다.
5. `agent-desktop screenshot --window-id w-123 <파일.png>`로 모양을 확인한다. 테마(`light`, `pink`)와 언어(`en`, `ja`)도 바꿔 본다.

## 알아 둘 것

- 오버레이는 창 목록에 나오지 않는다. 끌어서 옮기는 동작은 `tests/`에서 Qt 이벤트로 확인한다.
- `AMBIGUOUS_TARGET`은 같은 식별자를 가진 위젯이 여럿이라는 뜻이다. `SectionCard.add_row`를 쓰지 않은 위젯이면 `setAccessibleIdentifier`로 구별한다.
