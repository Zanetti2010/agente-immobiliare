FROM python:3.11-slim

# cartella di lavoro generica
WORKDIR /srv

# copia TUTTO il repo dentro l'immagine
COPY . .

# dipendenze
RUN pip install --no-cache-dir \
  fastapi==0.115.0 \
  uvicorn[standard]==0.30.6 \
  pydantic==2.8.2 \
  apscheduler==3.10.4 \
  httpx==0.27.0

# entra nella directory dell'app (che nel pacchetto è /srv/app)
WORKDIR /srv/app

EXPOSE 8000
CMD ["uvicorn","main:app","--host","0.0.0.0","--port","8000"]
