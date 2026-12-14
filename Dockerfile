FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY data ./data
# data/drugs.db 由 CI 的 ingest 步驟在 build 前產生
ENV DRUG_DB_PATH=/srv/data/drugs.db
CMD exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080}
