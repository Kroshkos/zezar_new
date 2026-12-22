FROM node:24-bookworm-slim AS ui
WORKDIR /ui
COPY web/package*.json ./
RUN npm ci
COPY web/ .
RUN npm run build

FROM python:3.12-slim-bookworm
WORKDIR /srv
ENV DATA_DIR=/data PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 CAESAR_HARADA_ONLY=true
RUN apt-get update && apt-get install -y --no-install-recommends libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core tzdata && rm -rf /var/lib/apt/lists/* && mkdir -p /data
COPY lock.txt .
RUN pip install --no-cache-dir -r lock.txt
COPY app ./app
COPY migrations ./migrations
COPY alembic.ini .
COPY --from=ui /ui/dist ./web/dist
VOLUME ["/data"]
EXPOSE 8080
CMD ["sh","-ec","python -m app.start && exec uvicorn app.main:app --host 0.0.0.0 --port 8080 --proxy-headers --no-access-log"]
