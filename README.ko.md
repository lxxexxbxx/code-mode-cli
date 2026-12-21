# code-mode-cli

[English](README.md)

**한 팀의 도입 사례: 이틀 만에 도구 호출당 결과 크기 −48%, 호출당 출력 토큰 −24%, 모델이 쓰는 명령 길이 −94%.**

```bash
git clone https://github.com/lxxexxbxx/code-mode-cli.git && ./code-mode-cli/install.sh
```

전: 에이전트가 세션마다 새로 쓰는 명령 (이 예시는 276자, 사례의 중앙값은 621자. 걸러 내지 않으면 JSON 전체가 돌아옴)

```bash
curl -s -H "PRIVATE-TOKEN: $TOKEN" "$GITLAB/api/v4/projects/11/merge_requests/774" \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); p=d.get("head_pipeline") or {}; print(d["iid"], d["state"], p.get("status"), d["source_branch"], "->", d["target_branch"], d["title"])'
```

후: 자기 사용 기록으로 만든 CLI 명령 하나 (약 35자, 결과 한 줄)

```text
$ mycli gl mr web 774
!774 opened pipeline=success work/fix/123 -> develop "fix: keep empty rows (#123)"
```

에이전트가 세션마다 다시 짜는 셸 명령을 작은 CLI로 묶고, 에이전트가 그 CLI를 쓰게 만들고,
실제 사용 기록에 맞춰 CLI를 계속 고쳐 나가게 하는 Claude Code 스킬입니다.

Cloudflare [Code Mode](https://blog.cloudflare.com/code-mode/)와 Anthropic
[code execution with MCP](https://www.anthropic.com/engineering/code-execution-with-mcp)는 모델이 코드로 도구를
부르고 중간 결과를 대화에 넣지 않아 토큰을 아낍니다. Claude Code·Codex 셸에서는 더 단순한 방법으로
상당 부분을 얻을 수 있습니다. 매번 새로 쓰던 `curl | python -c`, `ssh … docker …`,
`시크릿 관리자 run … mysql` 같은 긴 명령을, 필요한 필드만 한 줄씩 내는 CLI 명령 하나로 바꾸는 것입니다.

특정 도구에 묶여 있지 않습니다. 후보를 각자의 사용 기록에서 뽑기 때문에, REST API·DB 조회·로그 파일·`kubectl`·
클라우드 CLI·스크립트 등 실제로 반복하는 것을 CLI가 맡게 됩니다.

한 팀의 도입 사례([case study](skill/code-mode-cli/references/case-study.md))에서는 이틀 만에 다음과 같이 줄었습니다.
- 도구 호출당 결과 글자: 48% 감소
- 호출당 출력 토큰: 24% 감소
- 모델이 쓰는 명령 길이: 약 94% 감소

## 구성

| 경로 | 역할 |
| --- | --- |
| `skill/code-mode-cli/SKILL.md` | 절차: 발굴 → 접속 정보 고정 → 설계 → 구현 → 검증 → 배포 → 적응 |
| `scripts/mine.py` | Claude Code·Codex 기록을 분석합니다. `top`: 다시 쓴 글자 순 반복 명령. `seq`: 연달아 쓰는 명령 쌍. `adopt`: 규칙별 CLI 사용 비율. `review`: 다음에 고칠 것(없는 기능, 실패한 호출, 늘어나는 원시 명령, 안 쓰는 하위 명령) |
| `scripts/metrics.py` | 도입 전후 일별 지표: 호출당 출력 토큰, 결과 크기, CLI 비율 |
| `scripts/hook.py` | 선택 사항. CLI가 다루는 원시 명령을 막는 PreToolUse 훅. `# raw-ok: <이유>`를 붙이면 통과하고, 그 이유가 기록됩니다 |
| `templates/cli_skeleton.py` | 파일 하나·표준 라이브러리만 쓰는 CLI 골격: 한 건 한 줄 출력, 허용 목록 읽기, 미리보기 후 `--apply` 쓰기, 원격 인자 검증 |
| `templates/rules.example.json` | 훅과 `adopt`에 쓰는 규칙 예시 |

모두 Python 3 표준 라이브러리만 쓰고, 로컬 파일만 읽으며, 외부로 아무것도 보내지 않습니다.

## 설치

```bash
git clone https://github.com/lxxexxbxx/code-mode-cli.git
cd code-mode-cli
./install.sh            # ~/.claude/skills/code-mode-cli 로 복사
```

설치한 뒤 Claude Code에 "자주 다시 짜는 명령 찾아줘", "이번 주 CLI 사용 점검해줘"처럼 요청하면 됩니다.
스크립트를 직접 실행할 수도 있습니다.

```bash
S=~/.claude/skills/code-mode-cli/scripts
python3 -I $S/mine.py top --days 14
python3 -I $S/mine.py review --tool mycli --days 7
```

### 선택: 훅으로 CLI 사용 강제

```bash
mkdir -p ~/.config/code-mode-cli
cp skill/code-mode-cli/templates/rules.example.json ~/.config/code-mode-cli/rules.json   # 내용 수정
```

`~/.claude/settings.json`의 `hooks.PreToolUse`에 다음 항목을 추가합니다.

```json
{"matcher": "Bash", "hooks": [{"type": "command",
  "command": "python3 -I ~/.claude/skills/code-mode-cli/scripts/hook.py", "timeout": 10}]}
```

규칙 파일이 없거나 깨져 있으면 훅은 아무것도 막지 않습니다.

## CLI를 사용에 맞춰 고치기

명령은 계속 바뀝니다. 서버가 옮겨지고, API가 바뀌고, 새로운 종류의 일이 생기고, 에이전트는 CLI를
설계와 다른 방식으로 부릅니다. 매주 `mine.py review --tool mycli --days 7`을 실행하면 다음을 보여 줍니다.

1. **raw-ok 이유**: CLI에 없는 기능
2. **실패한 CLI 호출**
   - `ERROR …`: 서버나 API가 바뀐 것
   - argparse `error: …`: 에이전트가 설계와 다르게 부른 것. 그 형태를 받아 주거나 별칭을 추가합니다
3. **늘어나는 원시 명령**: CLI로 새로 묶을 반복 작업
4. **하위 명령 사용량**: 거의 안 쓰는 명령은 합치거나 뺍니다
5. **규칙별 정착도**: 아직 원시 명령을 쓰는 곳

## 참고

- Codex는 `CLAUDE.md`가 아니라 `AGENTS.md`를 읽습니다. 두 파일 모두에 CLI를 안내하세요.
- 분석 대상은 `~/.claude/projects`와 `~/.codex/sessions`입니다. 다음 명령은 안쪽까지 나눠서 셉니다.
  - `ssh`: 원격에서 실행한 명령
  - `curl`: 메서드와 API 경로(`$VAR/` 형태 URL 포함)
  - `bash -c`, heredoc 본문, Codex exec 도구 안의 셸
- 비슷한 도구
  - [claude-habits](https://github.com/iasonS/claude-habits): 명령 순위, 허용 목록, 정착 훅
  - [RTK](https://github.com/rtk-ai/rtk): 명령 출력 필터

## 라이선스

MIT
