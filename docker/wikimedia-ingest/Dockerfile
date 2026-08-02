FROM python:3.11-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Unbuffered so `docker logs` shows output live instead of waiting for Python's stdout
# buffer to fill (it isn't a TTY, so stdout is block-buffered by default).
ENV PYTHONUNBUFFERED=1

# wikimedia_producer.py itself is bind-mounted in from pipeline/ingestion/ (see docker-compose.yml)
# rather than baked in, matching how the PyFlink jobs under pipeline/processing/ are mounted too -
# one source of truth for the script, no rebuild needed after editing it.
CMD ["python", "wikimedia_producer.py"]
