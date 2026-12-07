FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

ENV PORT=8080
EXPOSE 8080

# gthread workers: chat requests wait on Gemini (several seconds), so threads
# keep the other visitors' page loads flowing meanwhile.
CMD ["gunicorn", "--bind", "0.0.0.0:8080", "--workers", "2", "--threads", "8", "--worker-class", "gthread", \
     "--timeout", "120", "--limit-request-field_size", "0", "--limit-request-fields", "200", \
     "app:app"]
