# 우리집 돌봄 MCP 서버. 빌드: docker build -t ourhome .  실행: docker run -p 8000:8000 --env-file .env ourhome
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Seoul \
    OURHOME_HOST=0.0.0.0 \
    OURHOME_PORT=8000

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 코드·데이터·기준일 저장본(snapshots/)만 넣는다. 키(.env)는 넣지 않고 서버 환경변수로 준다
COPY ourhome ./ourhome
COPY data ./data
COPY snapshots ./snapshots
COPY agent ./agent

EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request,os;urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\") or os.environ[\"OURHOME_PORT\"]}/health')" || exit 1
CMD ["python", "-m", "ourhome.server"]
