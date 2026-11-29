# be-xx-agent — 기존 서류로 새 신청 준비 에이전트

2026 Be My Agent 공모전 출품작. 새 모집요강과 지난 제출 서류를 대조해
재사용 가능 여부를 판정하고, 사진·파일명을 새 규격에 맞춰 준다.

## 폴더 구조

```
docprep/            에이전트가 쓸 도구(기능) 모음
  photo.py          증명사진 크기·용량·형식 변환
  filename.py       공고 규칙대로 파일명 만들기
tests/              기능별 자동 테스트 (같은 입력 → 같은 결과 확인)
requirements.txt    필요한 라이브러리 목록
```

## 처음 실행하기 (Windows PowerShell)

```powershell
cd "프로젝트 폴더 경로"
python -m venv .venv              # 이 프로젝트 전용 파이썬 환경 만들기 (처음 한 번)
.\.venv\Scripts\Activate.ps1      # 전용 환경 켜기 (작업할 때마다)
pip install -r requirements.txt   # 라이브러리 설치 (처음 한 번)
python -m pytest -v               # 테스트 실행 → 모두 PASSED면 성공
```

`Activate.ps1` 실행이 막히면 먼저 아래를 한 번 실행:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

## 진행 상황

- [x] 사진 규격 변환 (`photo.py`)
- [x] 파일명 규칙 적용 (`filename.py`)
- [ ] 모집요강 PDF 글자 추출
- [ ] 발급일 판정 (테스트 시나리오 공유 후 규칙 확정)
- [ ] 공고 조건 추출 (언어모델)
- [ ] MCP 도구로 묶기 → 카카오 빌더 연결
