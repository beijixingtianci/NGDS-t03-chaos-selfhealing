FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py reconciler.py ./
USER 10001
EXPOSE 8080
# 프로세스 1개 = 파드 1개. 확장은 replicas로만 한다 (워커 수가 실험 변수가 되지 않도록).
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
