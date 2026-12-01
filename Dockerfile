# FitDhaba: FastAPI + LangGraph agent + ChromaDB RAG, serving the single-page frontend.
FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 ANONYMIZED_TELEMETRY=False \
    FOOD_DATA_DIR=/app/data DB_PATH=/app/var/fitdhaba.db APP_TIMEZONE=Asia/Kolkata
RUN useradd -m -u 1000 user
WORKDIR /app
COPY fitdhaba/backend/requirements.txt ./requirements.txt
RUN pip install -r requirements.txt
COPY data ./data
COPY pipeline ./pipeline
# Rebuild the cleaned Indian food dataset from the raw CSVs at build time
RUN python pipeline/build_dataset.py > /dev/null
COPY fitdhaba/backend ./fitdhaba/backend
COPY fitdhaba/frontend ./fitdhaba/frontend
RUN mkdir -p /app/var && chown -R user /app/var
USER user
WORKDIR /app/fitdhaba/backend
EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
