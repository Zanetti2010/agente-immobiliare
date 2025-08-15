FROM python:3.11-slim
WORKDIR /app
COPY app ./app
RUN pip install --no-cache-dir fastapi==0.115.0 uvicorn[standard]==0.30.6 pydantic==2.8.2 apscheduler==3.10.4 httpx==0.27.0
WORKDIR /app/app
EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]