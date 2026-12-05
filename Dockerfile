# 빌더 "Git 소스 빌드"용 MCP 서버 이미지 (B-2). 컨테이너 하나 = MCP 서버 하나.
# 대기 작업 스케줄러는 같은 프로세스의 백그라운드 스레드로 돈다 (mcp_server/server.py serve()).
FROM python:3.11-slim

ENV TZ=Asia/Seoul \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    DB_PATH=/app/var/data.db \
    BE_STORE_MODE=team

RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && ln -sf /usr/share/zoneinfo/Asia/Seoul /etc/localtime \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .
# 빌더가 어떤 사용자(UID)로 띄워도 DB·업로드 폴더에 쓸 수 있게 열어 둔다 (R1 반려 대응).
# 파일 시스템이 읽기 전용이면 서버가 임시 폴더로 DB 를 옮긴다 (mcp_server/server.py resolve_db_path).
RUN mkdir -p /app/var /app/uploads \
    && chmod -R a+rwX /app/var /app/uploads \
    && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
USER 10001

# 포트는 고정 8000 (빌더 등록 창 "컨테이너 포트"). 플랫폼이 넣는 PORT 는 따르지 않는다.
EXPOSE 8000

# GET /health 가 200 이면 정상. 빌더가 HEALTHCHECK 를 쓰지 않아도 해는 없다.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"MCP_PORT\", \"8000\")}/health', timeout=4)"

CMD ["python", "-m", "mcp_server.server"]
