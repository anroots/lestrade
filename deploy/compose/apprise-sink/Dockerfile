FROM python:3.15-slim
RUN pip install --no-cache-dir flask==3.1.3
COPY app.py /app/app.py
USER 65534:65534
ENV PYTHONUNBUFFERED=1
CMD ["python", "/app/app.py"]
