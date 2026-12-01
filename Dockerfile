FROM python:3.12-slim
WORKDIR /app
COPY agent ./agent
COPY app.py ./
ENV PORT=7860 PUBLIC_DEMO=1 DESK_DB=/tmp/desk.db LLM_DAILY_LIMIT=300 IP_HOURLY_LIMIT=30 \
    LLAMA_BASE_URL=https://api.meta.ai/v1 LLAMA_MODEL=muse-spark-1.3 PYTHONUNBUFFERED=1
EXPOSE 7860
CMD ["python", "app.py", "serve"]
