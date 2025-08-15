FROM python:3.11-slim

# 1) Copio tutto il repo
WORKDIR /srv
COPY . .

# 2) Dipendenze
RUN pip install --no-cache-dir \
    fastapi==0.115.0 \
    uvicorn[standard]==0.30.6 \
    pydantic==2.8.2 \
    apscheduler==3.10.4 \
    httpx==0.27.0

# 3) Resto in /srv e avvio riferendomi al modulo app.main
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
