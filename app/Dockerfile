FROM public.ecr.aws/docker/library/python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir --root-user-action=ignore -r requirements.txt

COPY src/ src/

USER app
EXPOSE 8080

CMD ["uvicorn", "shortener.main:app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
