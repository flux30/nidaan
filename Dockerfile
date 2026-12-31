FROM python:3.12-slim

# Disable bytecode files and enable immediate console output.
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /code

# Cache dependencies separately from application code.
COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

# Run the application without root privileges.
RUN useradd --create-home appuser

COPY --chown=appuser:appuser . .

USER appuser

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]